"""Runs queued runs one at a time in a background thread."""
from __future__ import annotations

import logging
import threading
import time

from ..store import Store

_logger = logging.getLogger(__name__)


class Executor:
    def __init__(self, store: Store, runner):
        self.store = store
        self.runner = runner
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._current: tuple[int, threading.Event] | None = None
        self._thread = threading.Thread(target=self._loop, name="odoo-ci-executor", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def cancel(self, run_id: int) -> bool:
        with self._lock:
            if self._current and self._current[0] == run_id:
                self._current[1].set()
                return True
        run = self.store.get_run(run_id)
        if run and run["status"] == "queued":
            self.store.update_run(run_id, status="cancelled", finished_at=time.time())
            return True
        return False

    def stop(self, timeout: float = 30) -> None:
        self._stopping.set()
        with self._lock:
            if self._current:
                self._current[1].set()
        self._wake.set()
        self._thread.join(timeout)

    def _loop(self) -> None:
        while not self._stopping.is_set():
            run_id = self.store.next_queued()
            if run_id is None:
                self._wake.wait(5)
                self._wake.clear()
                continue
            cancel = threading.Event()
            with self._lock:
                self._current = (run_id, cancel)
            try:
                self.runner.execute(run_id, cancel)
            except Exception:
                _logger.exception("run %s crashed the executor", run_id)
            finally:
                with self._lock:
                    self._current = None


def startup_cleanup(store: Store, pg) -> dict:
    """After a crash/restart: mark interrupted runs aborted and drop their databases."""
    aborted = store.abort_unfinished()
    dropped = [db for db in pg.list() if db.startswith(("odooci_run_", "odooci_tmp_"))]
    for db in dropped:
        pg.drop(db)
    return {"aborted": aborted, "dropped": dropped}
