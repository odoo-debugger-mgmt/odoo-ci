"""Human output of the CLI: a TTY-aware console, formatters, and one render function per view.

Views take the JSON shapes of docs/cli-json.md (plain dicts) and write to a console; nothing here
talks to the daemon. Text is built with rich.text.Text, never console markup, so test names and
messages that contain [brackets] print as they are.
"""
from __future__ import annotations

import os
import sys

from rich.console import Console
from rich.text import Text

OK, FAIL, WARN, DOT = "✓", "✗", "!", "·"
SYMBOL = {"passed": OK, "failed": FAIL, "error": FAIL, "cancelled": WARN, "aborted": WARN,
          "queued": DOT, "running": DOT}
STYLE = {"passed": "green", "failed": "red", "error": "red", "cancelled": "yellow",
         "aborted": "yellow", "queued": "cyan", "running": "cyan"}
RESULT_STYLE = {"pass": "green", "fail": "red", "error": "red", "skip": "yellow"}
COUNT_WORDS = (("pass", "passed"), ("fail", "failed"), ("error", "error"), ("skip", "skipped"))
ON_BASE = ("baseline", "basecheck")  # runs of the base branch: their failures are never labelled


def interactive() -> bool:
    """Whether stdout is a terminal someone is watching: then `run` follows the run live."""
    return sys.stdout.isatty()


def make_console(file=None, *, plain: bool | None = None, width: int | None = None) -> Console:
    """Rich output in a terminal; plain text (no colour, no live updates) when piped or NO_COLOR."""
    if plain is None:
        plain = not (file or sys.stdout).isatty() or "NO_COLOR" in os.environ
    return Console(file=file, width=width, no_color=plain, force_terminal=False if plain else None,
                   highlight=False, emoji=False, soft_wrap=True)


def ago(ts: float | None, now: float) -> str:
    if not ts:
        return "-"
    seconds = max(0.0, now - ts)
    if seconds < 45:
        return "just now"
    if seconds < 3600:
        return f"{round(seconds / 60) or 1} min ago"
    if seconds < 86400:
        return f"{round(seconds / 3600)} h ago"
    return f"{round(seconds / 86400)} d ago"


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, secs = divmod(int(round(seconds)), 60)
    if minutes < 60:
        return f"{minutes}m{secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m"


def clock(seconds: float) -> str:
    minutes, secs = divmod(int(max(0.0, seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def short(sha: str | None) -> str:
    return sha[:7] if sha else "-"


def first_line(text: str | None) -> str:
    return text.splitlines()[0] if text else ""


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def counts_text(counts: dict) -> str:
    parts = [f"{counts[key]} {word}" for key, word in COUNT_WORDS if counts.get(key)]
    return f" {DOT} ".join(parts) or "no results yet"


def test_name(r: dict) -> str:
    if r["test_id"] == "install":
        return f"install of {r['module']}" if r.get("module") else "install"
    if r["test_id"].startswith("log:"):
        during = f" (during {r['klass']}.{r['method']})" if r.get("klass") else ""
        return f"{r['test_id']}{during}"
    if r.get("klass"):
        return f"{r['module']}:{r['klass']}.{r['method']}"
    return r["test_id"]


def kind_text(r: dict) -> str:
    """What a result that is not a test means."""
    if r["test_id"] == "install":
        return "install/update failed: no test ran"
    if r["test_id"].startswith("log:"):
        return "error logged outside an assertion"
    return ""


def failure_line(r: dict, *, indent: int = 2, with_duration: bool = False) -> Text:
    """`✗ <result id>  <test>  [<duration>]  <first message line>`: enough to pick one to open."""
    detail = first_line(r.get("message")) or kind_text(r)
    took = f"  {duration(r['duration'])}" if with_duration and r.get("duration") is not None else ""
    return Text.assemble(" " * indent, (FAIL, "red"), f" {r['id']:>6}  ", (test_name(r), "bold"),
                         took, f"  {detail}" if detail else "")
