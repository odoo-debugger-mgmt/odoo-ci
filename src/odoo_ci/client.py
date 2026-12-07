"""HTTP client for the daemon; starts the daemon on first use."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from .config import Config
from .errors import OdooCiError
from .store import TERMINAL


class DaemonError(OdooCiError):
    pass


class WaitTimeout(Exception):
    def __init__(self, run: dict):
        super().__init__(f"run {run['id']} still {run['status']}")
        self.run = run


def code_mtime() -> float:
    """When odoo-ci's own code last changed (installed or edited)."""
    return max(p.stat().st_mtime for p in Path(__file__).parent.rglob("*.py"))


# `git rev-parse --local-env-vars`: what git sets for a hook (GIT_DIR in a linked worktree). A
# daemon inheriting them would point every git call at that one repository until it restarts.
LOCAL_GIT_VARS = frozenset({
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
    "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE",
    "GIT_INDEX_FILE", "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_PREFIX", "GIT_SHALLOW_FILE",
    "GIT_COMMON_DIR", "GIT_INTERNAL_SUPER_PREFIX"})


def daemon_env(environ) -> dict[str, str]:
    """The daemon's environment: this one without git's repository variables."""
    return {k: v for k, v in environ.items()
            if k not in LOCAL_GIT_VARS and not k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def spawn_daemon(data_dir: Path) -> None:
    """Start `python -m odoo_ci.daemon` in its own session, its output appended to daemon.log."""
    data_dir.mkdir(parents=True, exist_ok=True)
    with (data_dir / "daemon.log").open("ab") as out:
        subprocess.Popen([sys.executable, "-m", "odoo_ci.daemon"], stdout=out, env=daemon_env(os.environ),
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)


class DaemonClient:
    def __init__(self, cfg: Config, http: httpx.Client | None = None):
        self.cfg = cfg
        self._external = http is not None
        self.http = http or httpx.Client(base_url=f"http://127.0.0.1:{cfg.daemon_port}", timeout=30)

    def healthy(self) -> bool:
        try:
            return self.http.get("/health").status_code == 200
        except httpx.HTTPError:
            return False

    def health(self) -> dict | None:
        """The daemon's `/health` JSON, or None when it is unreachable, answers non-200 or not JSON."""
        try:
            response = self.http.get("/health")
            body = response.json() if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None
        return body if isinstance(body, dict) else None

    def wait_gone(self, pid: int | None, timeout: float = 60, interval: float = 0.2) -> bool:
        """After /shutdown: wait until the port is closed and process `pid` exited (it stops its executor
        and removes daemon.json after closing the port: a daemon started earlier would race it).
        False at `timeout`."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.healthy() and (pid is None or not pid_alive(pid)):
                return True
            time.sleep(interval)
        return False

    def wait_started(self, old_pid: int | None, timeout: float = 30, interval: float = 0.3) -> int | None:
        """After a restart: the pid of the daemon that answers instead of `old_pid`, None at `timeout`."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            pid = (self.health() or {}).get("pid")
            if pid is not None and pid != old_pid:
                return pid
            time.sleep(interval)
        return None

    def ensure_running(self) -> None:
        if self._external or self.healthy():
            return
        log = self.cfg.data_dir / "daemon.log"
        spawn_daemon(self.cfg.data_dir)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.healthy():
                return
            time.sleep(0.3)
        raise DaemonError("the odoo-ci daemon did not start", hint=f"read its log: {log}; `odoo-ci doctor` checks the setup")

    def call(self, method: str, path: str, **kwargs) -> dict:
        self.ensure_running()
        try:
            response = self.http.request(method, path, **kwargs)
        except httpx.TimeoutException as e:
            raise self._timeout_error(method, path) from e
        except httpx.HTTPError as e:
            raise DaemonError(f"cannot reach the odoo-ci daemon: {e}",
                              hint=f"check it with `odoo-ci daemon status`; its log: "
                                   f"{self.cfg.data_dir / 'daemon.log'}") from e
        if response.status_code >= 400:
            try:
                body = response.json()
                detail, hint = body.get("detail"), body.get("hint")
            except ValueError:
                detail, hint = response.text, None
            raise DaemonError(str(detail), hint=hint)
        return response.json()

    def _timeout_error(self, method: str, path: str) -> DaemonError:
        """A request timed out: the daemon is either busy (it still answers /health) or hung."""
        try:
            alive = self.http.get("/health", timeout=3).status_code == 200
        except httpx.HTTPError:
            alive = False
        if alive:
            return DaemonError(f"the daemon is busy: {method} {path} took over 30 s",
                               hint="try again; `odoo-ci daemon status` shows it is up")
        try:
            pid = json.loads((self.cfg.data_dir / "daemon.json").read_text())["pid"]
        except (OSError, ValueError, KeyError, TypeError):
            pid = "?"
        # `odoo-ci daemon stop` cannot help: its health check times out too and it says "daemon not running".
        # SIGTERM runs the daemon's own cleanup (daemon/__main__.py), as /shutdown does.
        kill = f"kill {pid}" if pid != "?" else "pkill -f odoo_ci.daemon"
        return DaemonError(f"the daemon (pid {pid} from daemon.json) is not responding",
                           hint=f"its log: {self.cfg.data_dir / 'daemon.log'}; stop it with `{kill}`, which "
                                "cancels a running run like `odoo-ci daemon stop` (the next odoo-ci command "
                                "starts a new one)")

    def stale_daemon(self) -> bool:
        """Whether a running daemon started before odoo-ci's code last changed (it runs old code)."""
        try:
            started = self.http.get("/health").json().get("started_at")
        except (httpx.HTTPError, ValueError):
            return False
        return started is not None and code_mtime() > started

    def wait(self, run_id: int, timeout: float, on_change=None) -> dict:
        deadline = time.monotonic() + timeout
        last = None
        while True:
            run = self.call("GET", f"/runs/{run_id}")
            state = (run["status"], run.get("phase"))
            if on_change and state != last:
                on_change(run)
                last = state
            if run["status"] in TERMINAL:
                return run
            if time.monotonic() > deadline:
                raise WaitTimeout(run)
            time.sleep(min(2.0, max(0.05, deadline - time.monotonic())))

    def wait_fetch(self, job_id: int, on_change: Callable[[dict], None] | None = None, interval: float = 1.0) -> dict:
        """Follow fetch job `job_id` until it ends; `on_change(job)` runs when a source's state changed.

        When the daemon no longer has that job (a restart, or a newer one), return the last job seen, interrupted.
        """
        last_states = None
        last = {"id": job_id, "state": "running", "sources": {}, "results": {}}
        while True:
            job = self.call("GET", "/sources/fetch")["fetch"]
            if job is None or job["id"] != job_id:
                return {**last, "state": "interrupted"}
            last = job
            states = {key: s["state"] for key, s in job["sources"].items()}
            if on_change and states != last_states:
                on_change(job)
                last_states = states
            if job["state"] != "running":
                return job
            time.sleep(interval)
