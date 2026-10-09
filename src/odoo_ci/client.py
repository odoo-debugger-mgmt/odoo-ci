"""HTTP client for the daemon; starts the daemon on first use."""
from __future__ import annotations

import subprocess
import sys
import time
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

    def ensure_running(self) -> None:
        if self._external or self.healthy():
            return
        self.cfg.data_dir.mkdir(parents=True, exist_ok=True)
        log = self.cfg.data_dir / "daemon.log"
        with log.open("ab") as out:
            subprocess.Popen([sys.executable, "-m", "odoo_ci.daemon"], stdout=out,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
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
