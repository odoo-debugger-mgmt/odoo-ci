"""Fingerprints of error messages: the same error on the base branch has the same fingerprint.

Like runbot's build errors (runbot/models/build_error.py `_parse_logs`): a hash of the message
after removing what differs between two runs of the same code (line numbers, addresses, the
directories of filesystem paths, timestamps and dates, odoo-ci database names, worker HTTP ports,
URL tokens, asset bundle ids and positions in JS bundles, process ids). Record ids, URL routes and relative paths are kept: merging two
different errors would hide a regression.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from pathlib import Path

FILESYSTEM_ROOTS = {"home", "tmp", "usr", "opt", "srv", "var", "data", "mnt", "root", "run", "nix",
                    "Users", "private"}


FILESYSTEM_PREFIXES: set[str] = set()  # configured directories (data dir, venvs, sources, repos)


def add_filesystem_roots(paths: Iterable[Path]) -> None:
    """Paths under these directories lose their directories too: sources, venvs and repos outside the
    usual roots (`/workspaces`, `/app`, `/odoo`), whose exports move per commit. The whole directory
    counts, not its first part: `/odoo/action-12` stays a route when the sources are in `/odoo/src`."""
    for path in paths:
        if Path(path).is_absolute() and len(Path(path).parts) > 1:
            FILESYSTEM_PREFIXES.add(str(Path(path)).rstrip("/"))
SEGMENT = r"[^/\s\"':,()\[\]<>]+"
# a path that starts a token: at the start, or after whitespace, a quote, a bracket or `=`
TOKEN_PATH = re.compile(rf"(?<![^\s\"'(\[<=])((?:/{SEGMENT})+)/({SEGMENT})")


def _strip_directories(match: re.Match) -> str:
    """`/home/u/x.py` -> `x.py`; routes (`/my/orders/5`) are not under a filesystem root."""
    directories, name = match.groups()
    if directories.split("/")[1] in FILESYSTEM_ROOTS or any(
            directories == prefix or directories.startswith(prefix + "/") for prefix in FILESYSTEM_PREFIXES):
        return name
    return match.group(0)


CLEANERS = (
    (TOKEN_PATH, _strip_directories),
    (re.compile(r"(/web/assets/)[^/\s\"']+/"), r"\1?/"),  # bundle ids change with any JS change
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?"), "<ts>"),  # create_date in a query
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), "<date>"),  # today's date differs from the baseline's
    (re.compile(r"\bline \d+"), "line N"),
    (re.compile(r"(\.py):\d+:"), r"\1:N:"),  # `a.py:12: DeprecationWarning` (py.warnings)
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "0x?"),
    (re.compile(r"\bodooci_\w+"), "odooci_?"),
    (re.compile(r"\b(127\.0\.0\.1|localhost):\d+"), r"\1:P"),  # each worker has its own HTTP port
    (re.compile(r"(\b\w*token=)[^&\s\"'<>]+"), r"\1?"),  # signup and access tokens are random
    (re.compile(r"(\.js):\d+(?::\d+)?"), r"\1:N"),  # positions in a JS bundle move with any JS change
    # process ids, start times and counts (Odoo's chrome and child-process warnings)
    (re.compile(r"\bpid=\d+"), "pid=?"),
    (re.compile(r"\bpid is \d+"), "pid is ?"),
    (re.compile(r"\bstarted='[^']*'"), "started=?"),
    (re.compile(r"(descendants-or-self of )\d+: \d+ remaining"), r"\1?: N remaining"),
)


def clean(text: str) -> str:
    for pattern, replacement in CLEANERS:
        text = pattern.sub(replacement, text)
    return text.strip()


URL = re.compile(r"https?://[^\s\"'<>]+")
URL_RECORD_ID = re.compile(r"(\w(?:=|%3[Dd]))\d+\b")  # `res_id=29`, `res_id%3D29` (in an encoded redirect)


def same_failure(message: str | None, base_message: str | None) -> bool:
    """Whether two failures of the same test are the same error: equal once cleaned and once record ids
    in URLs are ignored. Those depend on which tests ran before in the database (a basecheck runs fewer
    than a full run). Not for a fingerprint: record ids elsewhere keep two errors apart."""
    if message is None or base_message is None:
        return message is base_message

    def loose(text: str) -> str:
        return URL.sub(lambda m: URL_RECORD_ID.sub(r"\1N", m.group(0)), clean(text))

    return loose(message) == loose(base_message)


def last_line(text: str | None) -> str:
    """The last non-blank line: for a traceback, the exception (`ValueError: boom`)."""
    lines = [line for line in (text or "").splitlines() if line.strip()]
    return lines[-1].strip() if lines else ""


def fingerprint(message: str | None, traceback: str | None = None) -> str:
    """16 hex digits of sha256 over the cleaned message and the cleaned exception line."""
    key = clean(message or "") + "\n" + clean(last_line(traceback))
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def result_fingerprint(test_id: str, message: str | None, traceback: str | None) -> str:
    """The fingerprint of a `log:` or `stderr` result. A `stderr` message carries a repeat count
    ("(printed 2 times)"), so its fingerprint comes from the traceback's exception line. A
    `py.warnings` message is the warning followed by the stack that triggered it (Odoo's
    showwarning_with_traceback): which test reached it first depends on sharding, so only its
    first line counts."""
    if test_id == "stderr":
        return fingerprint(last_line(traceback), traceback)
    if test_id == "log:py.warnings":
        return fingerprint((message or "").split("\n", 1)[0], traceback)
    return fingerprint(message, traceback)
