"""Follow a run until it ends: a progress line, failures as they arrive, then the labels.

Used by `odoo-ci run` (in a terminal) and `odoo-ci watch`. Talks to the daemon only through
`client.call`; prints through a rich console (live, redrawn line in a terminal; one line per
change otherwise).
"""
from __future__ import annotations

import time

from rich.live import Live
from rich.spinner import Spinner
from rich.text import Text

from . import ui

TERMINAL = ("passed", "failed", "error", "cancelled", "aborted")
LABEL_WAIT = 900.0  # seconds to keep following for labels after the run ends (Ctrl-C skips)
IDLE_POLLS = 3  # polls without a checking run before giving up (the daemon queues it just after the run)


class Detached(Exception):
    """Ctrl-C while the run is still going: the run continues without us."""

    def __init__(self, run_id: int):
        super().__init__(f"detached from run {run_id}")
        self.run_id = run_id


class _Line:
    """The progress line: redrawn in place in a terminal, printed when it changes otherwise."""

    def __init__(self, con, live: Live | None):
        self.con, self.live, self.last = con, live, None

    def show(self, text: str, elapsed: float | None) -> None:
        if self.live is not None:
            tail = f"  {ui.clock(elapsed)}" if elapsed is not None else ""
            self.live.update(Spinner("dots", text=Text(f"{text}{tail}")), refresh=True)
        elif text != self.last:
            self.con.print(f"{ui.DOT} {text}")
        self.last = text


def _runs(client, run: dict) -> list[dict]:
    if not run.get("project_root"):
        return []
    return client.call("GET", "/runs", params={"repo": run["project_root"], "limit": 20})["runs"]


def _last_duration_hint(client, run: dict) -> str | None:
    for other in _runs(client, run):
        if (other["id"] != run["id"] and other["mode"] == run["mode"]
                and other["status"] in ("passed", "failed")
                and other.get("started_at") and other.get("finished_at")):
            took = ui.duration(other["finished_at"] - other["started_at"])
            return f"last {run['mode']} run here took {took}"
    return None


def _checking_run(client, run: dict) -> dict | None:
    """The base-branch run that will label this run's failures, if one is queued or running: its
    own basecheck first (minutes), else a full baseline."""
    pending = [r for r in _runs(client, run) if r["status"] in ("queued", "running")]
    own = [r for r in pending if r["mode"] == "basecheck" and (r.get("args") or {}).get("from_run") == run["id"]]
    return next(iter(own + [r for r in pending if r["mode"] == "baseline"]), None)


def _new_failures(client, run_id: int, seen: set[int]) -> list[dict]:
    results = client.call("GET", f"/runs/{run_id}/results", params={"status": "fail,error"})["results"]
    fresh = [r for r in results if r["id"] not in seen]
    seen.update(r["id"] for r in fresh)
    return fresh


def follow(client, run_id: int, con, *, poll: float = 2.0, clock=time.time, sleep=time.sleep,
           label_wait: float = LABEL_WAIT) -> dict:
    """Follow `run_id` until it ends and its failures are labelled (or `label_wait` passes).
    Returns the last run state. Raises Detached on Ctrl-C while the run is still going."""
    live = Live(console=con, transient=True, refresh_per_second=8) if con.is_terminal else None
    line = _Line(con, live)
    run: dict | None = None
    seen: set[int] = set()
    try:
        if live is not None:
            live.start()
        run = client.call("GET", f"/runs/{run_id}")
        con.print(Text(ui.run_header(run), style="bold"))
        hint = _last_duration_hint(client, run)
        base_shown, selection_shown = bool(ui.base_text(run)), False
        while True:
            if not base_shown and ui.base_text(run):
                con.print(ui.base_text(run))  # the header was printed before the run resolved it
                base_shown = True
            if not selection_shown and run.get("selection"):
                con.print(ui.selection_line(run))
                selection_shown = True
            for result in _new_failures(client, run_id, seen):
                con.print(ui.failure_line(result))
            if run["status"] in TERMINAL:
                break
            started = run.get("started_at") or run.get("created_at") or clock()
            line.show(ui.progress_text(run, hint=hint), clock() - started)
            sleep(poll)
            run = client.call("GET", f"/runs/{run_id}")
        deadline, idle = clock() + label_wait, 0
        while ui.labels_pending(run) and clock() < deadline:
            check = _checking_run(client, run)
            idle = 0 if check else idle + 1
            if idle >= IDLE_POLLS:
                break  # no base-branch run is queued or running: the labels will not come while we wait
            line.show(ui.labelling_text(run, check), None)
            sleep(poll)
            run = client.call("GET", f"/runs/{run_id}")
        return run
    except KeyboardInterrupt:
        if run is not None and run["status"] in TERMINAL:
            return run  # Ctrl-C while waiting for labels: stop waiting, show what we have
        raise Detached(run_id) from None
    finally:
        if live is not None:
            live.stop()
