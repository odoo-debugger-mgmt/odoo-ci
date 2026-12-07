"""Starts one Odoo process through bootstrap.py and streams its NDJSON events."""
from __future__ import annotations

import contextlib
import json
import os
import shlex
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .odoo_cmd import OdooEnv
from .priority import OOM_SCORE_ADJ, low_priority_prefix

BOOTSTRAP = Path(__file__).with_name("bootstrap.py")


@dataclass
class WorkerResult:
    returncode: int | None
    timed_out: bool = False
    cancelled: bool = False
    unfinished: list[str] = field(default_factory=list)


def _kill(proc: subprocess.Popen) -> None:
    """Terminate the whole process group (Odoo + Chrome), escalating to SIGKILL."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)


def run_odoo(env: OdooEnv, args: list[str], events: Path, *, on_event: Callable[[dict], None],
             cancel: threading.Event, timeout: float, stdout: Path,
             bootstrap: Path = BOOTSTRAP, extra_env: dict[str, str] | None = None,
             low_priority: bool = False) -> WorkerResult:
    """`low_priority`: the background lane's (low_priority_prefix, and bootstrap raises its oom_score_adj)."""
    cmd = [*(low_priority_prefix() if low_priority else []), str(env.python), str(bootstrap),
           "--odoo-src", str(env.odoo_src), "--events", str(events), "--", *args]
    events.parent.mkdir(parents=True, exist_ok=True)
    events.write_text("")
    with stdout.open("wb") as out:
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                cwd=env.odoo_src, start_new_session=True,
                                env={**os.environ, "ODOO_RUNBOT": "1",  # set in every runbot container
                                     **({"ODOOCI_OOM_SCORE_ADJ": OOM_SCORE_ADJ} if low_priority else {}),
                                     **(extra_env or {})})
    started: dict[str, None] = {}
    result = WorkerResult(returncode=None)
    deadline = time.monotonic() + timeout

    def handle(line: str) -> None:
        try:
            event = json.loads(line)
        except ValueError:  # torn last line of a crashed process
            return
        if event.get("event") == "start":
            started[event["test"]] = None
        elif event.get("event") == "result":
            started.pop(event["test"], None)
        on_event(event)

    with events.open(encoding="utf-8") as fh:
        while True:
            pos = fh.tell()
            line = fh.readline()
            if line.endswith("\n"):
                handle(line)
                continue
            fh.seek(pos)  # partial line: wait for the rest
            if proc.poll() is not None:
                for rest in fh.read().splitlines():
                    if rest.strip():
                        handle(rest)
                break
            if cancel.is_set():
                _kill(proc)
                result.cancelled = True
                break
            if time.monotonic() > deadline:
                _kill(proc)
                result.timed_out = True
                break
            time.sleep(0.2)
    result.returncode = proc.wait()
    result.unfinished = list(started)
    return result


def tail_lines(path: Path, n: int) -> str:
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 65536))
            data = fh.read().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""
    return "\n".join(data.splitlines()[-n:])


TRACEBACK = "Traceback (most recent call last):"
HEADERS = ("Exception in thread ", "Exception ignored in")  # what Python prints before a traceback
CHAINED = ("During handling of the above exception, another exception occurred:",
           "The above exception was the direct cause of the following exception:")


def stray_tracebacks(path: Path) -> list[str]:
    """Traceback blocks in an Odoo process's stdout/stderr file. Odoo logs to --logfile, so these
    were printed without logging (a dying thread, an exception in __del__); runbot fails a build
    on any traceback in its output. A block runs from `Traceback (most recent call last):` over
    the indented lines to the exception line. It starts with the line before when that line is
    not blank and not part of an earlier block ("Exception in thread …", "Exception ignored in:
    …": where it came from). Chained tracebacks stay in one block, also when an exception
    message spans lines (psycopg2's `DETAIL:`). The lines right after a block's exception line
    continue its message, unless one is Python's header of the next block."""
    try:
        lines = path.read_text(errors="replace").splitlines()
    except FileNotFoundError:
        return []
    blocks: list[str] = []
    i = taken = 0  # lines before `taken` belong to an earlier block
    while i < len(lines):
        if lines[i].strip() != TRACEBACK:
            i += 1
            continue
        start = i - 1 if i > taken and lines[i - 1].strip() else i
        while True:
            i += 1
            while i < len(lines) and lines[i].startswith((" ", "\t")):
                i += 1
            end = min(i + 1, len(lines))  # include the exception line
            j = end
            while j < len(lines) and lines[j].strip() and lines[j].strip() not in (TRACEBACK, *CHAINED):
                j += 1  # the rest of a message that spans lines
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].strip() in CHAINED:
                k = j + 1
                while k < len(lines) and not lines[k].strip():
                    k += 1
                if k < len(lines) and lines[k].strip() == TRACEBACK:
                    i = k
                    continue
            break
        blocks.append("\n".join(lines[start:end]))
        taken = end
        while (taken < len(lines) and lines[taken].strip() and lines[taken].strip() != TRACEBACK
               and not lines[taken].startswith(HEADERS)):
            taken += 1  # the rest of the exception's message: never the next block's header
        i = end
    return blocks


def stray_blocks(out: Path) -> list[tuple[str, str | None]]:
    """What a process printed without logging, as (traceback block, test id): the blocks found in
    `out`, which name no test, then the `stray` events bootstrap reported in the `.events` file next
    to it (thread and unraisable exceptions, with the test that was running)."""
    blocks: list[tuple[str, str | None]] = [(block, None) for block in stray_tracebacks(out)]
    try:
        lines = out.with_suffix(".events").read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return blocks
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:  # torn last line of a crashed process
            continue
        if event.get("event") == "stray":
            blocks.append((event["traceback"], event.get("test")))
    return blocks


def install_command(python: Path, packages: list[str]) -> str:
    """How to install `packages` into this venv: pip when it has pip, else uv (uv venvs have none)."""
    names = " ".join(shlex.quote(p) for p in packages)
    if (python.parent / "pip").exists():
        return f"{python} -m pip install {names}"
    return f"uv pip install --python {python} {names}"
