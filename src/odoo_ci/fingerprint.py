"""Fingerprints of error messages: the same error on the base branch has the same fingerprint.

Like runbot's build errors (runbot/models/build_error.py `_parse_logs`): a hash of the message
after removing what differs between two runs of the same code (line numbers, addresses, paths,
odoo-ci database names, worker HTTP ports, positions in JS bundles). Record ids and other numbers
are kept: merging two different errors would hide a regression.
"""
from __future__ import annotations

import hashlib
import re

CLEANERS = (
    (re.compile(r"(?:/[^/\s\"':,()]+)+/(?=[^/\s\"':,()]+)"), ""),  # directories of absolute paths
    (re.compile(r"\bline \d+"), "line N"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "0x?"),
    (re.compile(r"\bodooci_\w+"), "odooci_?"),
    (re.compile(r"\b(127\.0\.0\.1|localhost):\d+"), r"\1:P"),  # each worker has its own HTTP port
    (re.compile(r"(\.js):\d+(?::\d+)?"), r"\1:N"),  # positions in a JS bundle move with any JS change
)


def clean(text: str) -> str:
    for pattern, replacement in CLEANERS:
        text = pattern.sub(replacement, text)
    return text.strip()


def last_line(text: str | None) -> str:
    """The last non-blank line: for a traceback, the exception (`ValueError: boom`)."""
    lines = [line for line in (text or "").splitlines() if line.strip()]
    return lines[-1].strip() if lines else ""


def fingerprint(message: str | None, traceback: str | None = None) -> str:
    """16 hex digits of sha256 over the cleaned message and the cleaned exception line."""
    key = clean(message or "") + "\n" + clean(last_line(traceback))
    return hashlib.sha256(key.encode()).hexdigest()[:16]
