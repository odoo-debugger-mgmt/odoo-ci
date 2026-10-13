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
             bootstrap: Path = BOOTSTRAP) -> WorkerResult:
    cmd = [str(env.python), str(bootstrap), "--odoo-src", str(env.odoo_src),
           "--events", str(events), "--", *args]
    events.parent.mkdir(parents=True, exist_ok=True)
    events.write_text("")
    with stdout.open("wb") as out:
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                cwd=env.odoo_src, start_new_session=True,
                                env={**os.environ, "ODOO_RUNBOT": "1"})  # set in every runbot container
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


# Test-only packages runbot's image has but Odoo's requirements.txt does not list (Step 0).
# Without websocket-client Odoo *skips* every browser test (tours and JS suites).
RUNBOT_TEST_DEPS = {
    "websocket": "websocket-client",
    "phonenumbers": "phonenumbers",
    "pdfminer": "pdfminer.six",
}


def missing_test_deps(python: Path, deps: dict[str, str] = RUNBOT_TEST_DEPS) -> list[str]:
    """Packages from `deps` (import name -> package) that `python` cannot import."""
    missing = []
    for module, package in deps.items():
        proc = subprocess.run([str(python), "-c", f"import {module}"], capture_output=True)
        if proc.returncode != 0:
            missing.append(package)
    return missing


def install_command(python: Path, packages: list[str]) -> str:
    """How to install `packages` into this venv: pip when it has pip, else uv (uv venvs have none)."""
    names = " ".join(shlex.quote(p) for p in packages)
    if (python.parent / "pip").exists():
        return f"{python} -m pip install {names}"
    return f"uv pip install --python {python} {names}"
