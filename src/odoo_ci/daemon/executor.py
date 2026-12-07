"""Runs queued runs in two lanes (spec 2026-11-11-two-lanes): one thread and one run per lane.

The foreground lane runs the user's runs (basechecks first); the background lane runs the scheduler's
baselines, niced, with fewer workers, and starts one only when its gates are open (`background_hours`,
`background_idle_minutes`, memory). Nothing preempts: a background run that has started ends early only
through the memory floor, a manual baseline that replaces it, a cancel, or a daemon stop.
"""
from __future__ import annotations

import dataclasses
import logging
import re
import threading
import time
from collections.abc import Callable

from ..lanes import Lane
from ..memory import MemoryGuard
from ..store import BACKGROUND, FOREGROUND, Store
from .scheduler import USER_CANCELLED

_logger = logging.getLogger(__name__)

IDLE_POLL = 5.0  # seconds between two looks at an empty queue (a wake() comes sooner)
HOLD_POLL = 1.0  # seconds between two looks at the foreground lane while a retry waits for it
STOPPED_WAITING_FOR_MEMORY = "stopped: the daemon stopped while this run waited for memory"


@dataclasses.dataclass
class _LaneState:
    lane: Lane
    wake: threading.Event = dataclasses.field(default_factory=threading.Event)
    current: tuple[int, threading.Event] | None = None  # run id, its cancel
    held: str | None = None  # why the lane's next run (or a step of its current one) waits
    contended: bool = False  # background: the current run ran beside a foreground run
    thread: threading.Thread | None = None


def default_lanes() -> dict[str, Lane]:
    """Lanes for an executor built without a config (tests): one worker each."""
    return {FOREGROUND: Lane(FOREGROUND, 1, 0), BACKGROUND: Lane(BACKGROUND, 1, 0, niced=True)}


class Executor:
    def __init__(self, store: Store, runner, on_finished: Callable[[int], None] | None = None, *,
                 lanes: dict[str, Lane] | None = None, background_gate: Callable[[], str | None] = lambda: None,
                 memory: MemoryGuard | None = None, retry_wait: float = 1800, memory_wait: float = 1800):
        self.store = store
        self.runner = runner
        self.on_finished = on_finished
        self.background_gate = background_gate  # config.background_gate: hours / idle time, or None
        self.memory = memory
        self.retry_wait = retry_wait  # a background browser retry waits this long for an idle foreground
        self.memory_wait = memory_wait  # a started background run waits this long for memory, then is stopped
        lanes = lanes or default_lanes()
        self._lanes = {
            FOREGROUND: _LaneState(lanes[FOREGROUND]),
            BACKGROUND: _LaneState(dataclasses.replace(lanes[BACKGROUND], hold=self._hold,
                                                       contended=self._contended)),
        }
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._when_idle: tuple[Callable[[], bool], Callable[[], None]] | None = None
        self._held = False  # stop_when_idle: no run starts any more, in either lane
        self._holders = 0  # steps of the background run waiting in _hold (its `held` is cleared by the last one)
        self._stop_reasons: dict[int, str] = {}  # the run's error when the executor's cancel took effect
        for name, state in self._lanes.items():
            state.thread = threading.Thread(target=self._loop, args=(name,), name=f"odoo-ci-{name}", daemon=True)

    def start(self) -> None:
        for state in self._lanes.values():
            state.thread.start()

    def wake(self) -> None:
        """New work is queued (or a gate may have opened): both lanes look again."""
        for state in self._lanes.values():
            state.wake.set()

    def stop_when_idle(self, ready: Callable[[], bool], then: Callable[[], None]) -> int | None:
        """Start no other run in either lane; once neither runs one and `ready()` (no fetch running), call
        `then()` once (the daemon exits). Queued runs stay queued for the next daemon. The running run's
        id (foreground, else background), or None."""
        with self._lock:
            self._held = True
            self._when_idle = (ready, then)
            state = self._lanes[BACKGROUND]
            if state.current and state.held == "memory":  # it could wait for memory for half an hour
                self._stop(state.current[0], state.current[1], STOPPED_WAITING_FOR_MEMORY)
        self.wake()
        return self.running()

    def running(self) -> int | None:
        """The foreground lane's run, else the background lane's."""
        running = self.running_all()
        return running[0] if running else None

    def running_all(self) -> list[int]:
        """The runs in progress: foreground first."""
        with self._lock:
            return [s.current[0] for s in (self._lanes[FOREGROUND], self._lanes[BACKGROUND]) if s.current]

    def lanes_status(self) -> dict:
        """Per lane: workers, the running run, how many runs are queued; the background lane's `held`."""
        counts = self.store.lane_counts()
        with self._lock:
            out = {name: {"workers": s.lane.workers, "running": s.current[0] if s.current else None,
                          "queued": counts[name]["queued"]} for name, s in self._lanes.items()}
            for name, s in self._lanes.items():  # taken by its lane, its runner has not marked it running yet
                run = self.store.get_run(s.current[0]) if s.current else None
                if run is not None and run["status"] == "queued" and out[name]["queued"]:
                    out[name]["queued"] -= 1
            out[BACKGROUND]["held"] = self._lanes[BACKGROUND].held
        return out

    def cancel(self, run_id: int) -> bool:
        """The user's cancel (`odoo-ci cancel`), in either lane or the queue: marked in the run's `error`,
        so that a cancelled baseline is not queued again at once (scheduler.USER_CANCELLED)."""
        with self._lock:
            for state in self._lanes.values():
                if state.current and state.current[0] == run_id:
                    self.store.update_run(run_id, error=USER_CANCELLED)
                    state.current[1].set()
                    return True
        run = self.store.get_run(run_id)
        if run and run["status"] == "queued":
            self.store.update_run(run_id, status="cancelled", error=USER_CANCELLED, finished_at=time.time())
            return True
        return False

    def replace(self, run_id: int, by_run: int) -> bool:
        """`odoo-ci baseline run --replace`: cancel the running background baseline `run_id`; `by_run`
        does the same work in the foreground lane. It is not queued again."""
        with self._lock:
            return self._replace(run_id, by_run)

    def _replace(self, run_id: int, by_run: int) -> bool:
        state = self._lanes[BACKGROUND]
        if not state.current or state.current[0] != run_id:
            return False
        self.store.add_warning(run_id, f"replaced by run {by_run} (odoo-ci baseline run)")
        state.current[1].set()
        return True

    def ask_baseline(self, project_id: int, on_running: str | None, create: Callable[[], int]) -> dict:
        """A baseline the user asks for (POST /runs): in one step, which the background lane cannot start
        a run in the middle of, the project's background baseline in progress (taken by its lane, even
        if its runner has not marked it running yet) is kept (no `create()`; the default) or replaced
        (`on_running` "replace"), and the project's queued background baselines are cancelled."""
        with self._lock:
            state = self._lanes[BACKGROUND]
            running = None
            if state.current is not None:
                run = self.store.get_run(state.current[0])
                running = run["id"] if run and run["project_id"] == project_id else None
            if running is not None and on_running != "replace":
                return {"run_id": running, "kept": running}
            run_id = create()
            self.store.replace_background_baselines(project_id, run_id, started=running)
            reply = {"run_id": run_id, "kept": None}
            if running is not None:
                reply["replaced"] = [running] if self._replace(running, run_id) else []
        self.wake()
        return reply

    def stop(self, timeout: float = 30) -> None:
        """Cancel both lanes' runs and join both threads, within one shared deadline."""
        self._stopping.set()
        with self._lock:
            for state in self._lanes.values():
                if state.current:
                    state.current[1].set()
        self.wake()
        deadline = time.monotonic() + timeout
        for state in self._lanes.values():
            if state.thread.is_alive():
                state.thread.join(max(0.0, deadline - time.monotonic()))

    # --- the lanes ---------------------------------------------------------------------------------------

    def _loop(self, name: str) -> None:
        state = self._lanes[name]
        while not self._stopping.is_set():
            if self._held:
                self._maybe_idle()
                self._sleep(state, 1)
                continue
            run_id = self.store.next_queued(name)
            if run_id is None:
                self._set_held(state, None)
                self._sleep(state, IDLE_POLL)
                continue
            if name == BACKGROUND:
                reason = self._gate()
                self._set_held(state, reason)
                self.store.set_held_queued(BACKGROUND, reason)
                if reason is not None:
                    self._sleep(state, self.memory.check_every if self.memory else IDLE_POLL)
                    continue
            cancel = threading.Event()
            with self._lock:
                if self._held or self._stopping.is_set():
                    continue
                run = self.store.get_run(run_id)
                if run is None or run["status"] != "queued":  # cancelled or replaced since it was picked
                    continue
                state.current = (run_id, cancel)
                if name == BACKGROUND:
                    state.contended = self._lanes[FOREGROUND].current is not None
                elif self._lanes[BACKGROUND].current is not None:
                    self._lanes[BACKGROUND].contended = True
            watchdog = self._watch(run_id, cancel) if name == BACKGROUND and self.memory else None
            try:
                self.runner.execute(run_id, cancel, state.lane)
            except Exception:
                _logger.exception("run %s crashed the %s lane", run_id, name)
            finally:
                if watchdog is not None:
                    watchdog.set()
                with self._lock:
                    state.current = None
                    state.held = None
                    reason = self._stop_reasons.pop(run_id, None)
                if reason is not None:
                    self._stopped_because(run_id, reason)
            if self.on_finished is not None:
                try:
                    self.on_finished(run_id)
                except Exception:
                    _logger.exception("after-run hook failed for run %s", run_id)
            self._lanes[BACKGROUND].wake.set()  # the idle gate and a waiting retry look again

    def _stop(self, run_id: int, cancel: threading.Event, reason: str) -> None:
        """Cancel the run; `reason` becomes its error once it ended cancelled (call under the lock)."""
        self._stop_reasons.setdefault(run_id, reason)
        cancel.set()

    def _stopped_because(self, run_id: int, reason: str) -> None:
        """The executor's reason, written only when its cancel took effect: a run that ended passed or failed
        meanwhile keeps its result clean, and a user's cancel keeps its own error."""
        run = self.store.get_run(run_id)
        if run is not None and run["status"] == "cancelled" and not run["error"]:
            self.store.update_run(run_id, error=reason)

    def _sleep(self, state: _LaneState, seconds: float) -> None:
        state.wake.wait(seconds)
        state.wake.clear()

    def _maybe_idle(self) -> None:
        with self._lock:
            when_idle = self._when_idle
            if when_idle is None or any(s.current for s in self._lanes.values()) or not when_idle[0]():
                return
            self._when_idle = None
        when_idle[1]()

    def _gate(self) -> str | None:
        """Why the background lane may not start a run now, or None."""
        reason = self.background_gate()
        if reason is None and self.memory is not None and not self.memory.ok_to_start():
            reason = "memory"
        return reason

    def _set_held(self, state: _LaneState, reason: str | None) -> None:
        with self._lock:
            state.held = reason

    # --- what the background lane's runs ask (lanes.Lane.hold / contended) --------------------------------

    def _contended(self, run_id: int) -> bool:
        with self._lock:
            state = self._lanes[BACKGROUND]
            return bool(state.current and state.current[0] == run_id and state.contended)

    def _foreground_idle(self) -> bool:
        """Nothing runs in the foreground lane and nothing will start there: none queued, or the daemon
        stops when idle (its queued runs wait for the next daemon)."""
        with self._lock:
            busy = self._lanes[FOREGROUND].current is not None
            held = self._held
        return not busy and (held or self.store.next_queued(FOREGROUND) is None)

    def _hold(self, run_id: int, cancel: threading.Event, step: str) -> None:
        """Before a step of a background run: "retry" waits up to `retry_wait` for an idle foreground lane,
        then (as "process") for the memory start gate. Returns at once when `cancel` is set. The run holds
        its prepared database meanwhile: after `memory_wait`, or once the daemon stops when idle, a run
        still waiting for memory is stopped (not queued again at once: the scheduler's next trigger does)."""
        state = self._lanes[BACKGROUND]
        with self._lock:
            self._holders += 1
        try:
            if step == "retry":
                deadline = time.monotonic() + self.retry_wait
                while not cancel.is_set() and not self._foreground_idle() and time.monotonic() < deadline:
                    self._hold_as(state, run_id, "foreground_busy")
                    cancel.wait(min(HOLD_POLL, max(0.0, deadline - time.monotonic())))
            started = time.monotonic()
            while self.memory is not None and not cancel.is_set() and not self.memory.ok_to_start():
                with self._lock:
                    if self._held:
                        self._stop(run_id, cancel, STOPPED_WAITING_FOR_MEMORY)
                        break
                    if time.monotonic() - started >= self.memory_wait:
                        reading = self.memory.read()
                        self._stop(run_id, cancel, (
                            f"stopped: memory low for {int(self.memory_wait // 60)} min "
                            f"({'?' if reading is None else f'{reading:.1f}'} GB available; "
                            f"needs {self.memory.min_gb:g} GB to start an Odoo process)"))
                        break
                self._hold_as(state, run_id, "memory")
                cancel.wait(self.memory.check_every)
        finally:
            with self._lock:
                self._holders -= 1
                last = self._holders == 0
            if last and state.held is not None:
                self._hold_as(state, run_id, None)

    def _hold_as(self, state: _LaneState, run_id: int, reason: str | None) -> None:
        if state.held != reason:
            self._set_held(state, reason)
            self.store.update_run(run_id, held=reason)

    def _watch(self, run_id: int, cancel: threading.Event) -> threading.Event:
        """The memory floor: sampled while the background run runs; below `stop_gb` for `grace` seconds,
        the run is cancelled (not queued again at once: the scheduler's next trigger queues it)."""
        done = threading.Event()
        memory = self.memory

        def watch() -> None:
            low_since = None
            while not done.wait(memory.sample_every) and not cancel.is_set():
                reading = memory.low()
                if reading is None:
                    low_since = None
                    continue
                low_since = low_since if low_since is not None else time.monotonic()
                if time.monotonic() - low_since >= memory.grace:
                    with self._lock:
                        self._stop(run_id, cancel, f"stopped: memory low ({reading:.1f} GB available; "
                                                   f"needs {memory.stop_gb:g} GB)")
                    return

        threading.Thread(target=watch, name=f"odoo-ci-memory-{run_id}", daemon=True).start()
        return done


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

