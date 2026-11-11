"""Runs queued runs one at a time in a background thread."""
from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable

from ..store import Store, is_background
from .scheduler import USER_CANCELLED

_logger = logging.getLogger(__name__)


class Executor:
    def __init__(self, store: Store, runner, on_finished: Callable[[int], None] | None = None,
                 may_run_background: Callable[[], bool] = lambda: True):
        self.store = store
        self.runner = runner
        self.on_finished = on_finished
        self.may_run_background = may_run_background  # configured hours / idle time (spec §9)
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._current: tuple[int, threading.Event, bool] | None = None  # run id, cancel, background
        self._preempted: set[int] = set()
        self._when_idle: tuple[Callable[[], bool], Callable[[], None]] | None = None
        self._held = False  # stop_when_idle: no run starts any more
        self._thread = threading.Thread(target=self._loop, name="odoo-ci-executor", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wake(self) -> None:
        """New work is queued. An interactive run never waits behind a background run."""
        with self._lock:
            current = self._current
            if current is not None and current[2] and self.store.has_queued_interactive():
                self._preempted.add(current[0])
                current[1].set()
        self._wake.set()

    def stop_when_idle(self, ready: Callable[[], bool], then: Callable[[], None]) -> int | None:
        """Start no other run; once none is running and `ready()` (no fetch running), call `then()`
        once (the daemon exits). Queued runs stay queued for the next daemon. The running run's id,
        or None."""
        with self._lock:
            self._held = True
            self._when_idle = (ready, then)
            running = self._current[0] if self._current else None
        self._wake.set()
        return running

    def running(self) -> int | None:
        with self._lock:
            return self._current[0] if self._current else None

    def cancel(self, run_id: int) -> bool:
        """The user's cancel (`odoo-ci cancel`): marked in the run's `error`, so that a cancelled
        baseline is not queued again at once (scheduler.USER_CANCELLED)."""
        with self._lock:
            if self._current and self._current[0] == run_id:
                self.store.update_run(run_id, error=USER_CANCELLED)
                self._current[1].set()
                return True
        run = self.store.get_run(run_id)
        if run and run["status"] == "queued":
            self.store.update_run(run_id, status="cancelled", error=USER_CANCELLED, finished_at=time.time())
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
            if self._held:
                when_idle = self._when_idle
                if when_idle is not None and when_idle[0]():
                    self._when_idle = None
                    when_idle[1]()
                self._wake.wait(1)
                self._wake.clear()
                continue
            run_id = self.store.next_queued(background=self.may_run_background())
            if run_id is None:  # also a baseline waiting for its hours: checked again within a minute
                self._wake.wait(5)
                self._wake.clear()
                continue
            run = self.store.get_run(run_id)
            cancel = threading.Event()
            with self._lock:
                if is_background(run) and self.store.has_queued_interactive():
                    continue  # an interactive run was queued since the pick: it goes first
                self._current = (run_id, cancel, is_background(run))
            try:
                self.runner.execute(run_id, cancel)
            except Exception:
                _logger.exception("run %s crashed the executor", run_id)
            finally:
                with self._lock:
                    self._current = None
                    preempted = run_id in self._preempted
                    self._preempted.discard(run_id)
            final = self.store.get_run(run_id)
            if preempted and (final["status"] != "cancelled" or final["error"] == USER_CANCELLED):
                preempted = False  # it finished before the cancel took effect, or the user cancelled it
            if preempted and self.store.pending_baseline(run["project_id"]):
                self.store.add_warning(run_id, "preempted by an interactive run; another baseline is already queued")
                preempted = False  # not requeued: two baselines would run
            elif preempted and not self._stopping.is_set():
                new_id = self.store.create_run(run["project_id"], run["mode"], run["args"])
                self.store.add_warning(run_id, f"preempted by an interactive run; requeued as run {new_id}")
            elif self.on_finished is not None:
                try:
                    self.on_finished(run_id)
                except Exception:
                    _logger.exception("after-run hook failed for run %s", run_id)


LEGACY_DB = re.compile(r"odooci_run_\d+(_w\d+|_ati|_retry)?|odooci_tmp_[0-9a-f]{16}")  # before 2026-11-03


def startup_cleanup(store: Store, pg, tag: str) -> dict:
    """After a crash/restart: mark interrupted runs aborted and drop the run and build databases
    of this data dir (`tag`, see pgdb.namespace), and the untagged ones older odoo-ci left."""
    aborted = store.abort_unfinished()
    dropped = [db for db in pg.list() if db.startswith((f"odooci_run_{tag}_", f"odooci_tmp_{tag}_"))
               or LEGACY_DB.fullmatch(db)]
    for db in dropped:
        pg.drop(db)
    return {"aborted": aborted, "dropped": dropped}
