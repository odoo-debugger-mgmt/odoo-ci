"""After each run: label its failures against the base branch, and queue the baseline work
(a quick `basecheck` of just the failures, a background full `baseline`) when it is missing."""
from __future__ import annotations

import logging
from collections.abc import Callable

from ..config import Config
from ..store import Store

_logger = logging.getLogger(__name__)
FINISHED = ("passed", "failed", "error")


def label_against(store: Store, run_id: int, base_keys: set[tuple]) -> None:
    store.set_labels({
        r["id"]: "baseline" if (r["test_id"], r["klass"], r["method"]) in base_keys else "new"
        for r in store.results(run_id, ["fail", "error"], label="unlabelled")})


class Scheduler:
    def __init__(self, cfg: Config, store: Store, sources, wake: Callable[[], None] = lambda: None):
        self.cfg = cfg
        self.store = store
        self.sources = sources
        self.wake = wake

    def after_run(self, run_id: int) -> None:
        run = self.store.get_run(run_id)
        if run is None or run["status"] not in FINISHED:
            return
        if run["mode"] == "baseline":
            self._label_waiting(run)
        elif run["mode"] == "basecheck":
            self._label_from_check(run)
        elif run["snapshot"] and run["base_sha"]:
            baseline = self.store.find_baseline(run["project_id"], run["snapshot"], run["base_sha"])
            if baseline is not None:
                label_against(self.store, run_id, self.store.failing_keys(baseline["id"]))
            elif self.store.failing_keys(run_id):
                self._queue(run["project_id"], "basecheck", run["project_root"], from_run=run_id)
            self.ensure_baseline(run["project_id"], run["project_root"], run["snapshot"], run["base_sha"])

    def ensure_baseline(self, project_id: int, root: str, snapshot: dict, base_sha: str) -> int | None:
        if not self.cfg.background_baselines:
            return None
        if self.store.find_baseline(project_id, snapshot, base_sha) or self.store.pending_baseline(project_id):
            return None
        return self._queue(project_id, "baseline", root)

    def _label_waiting(self, baseline: dict) -> None:
        if baseline["status"] == "error" or not baseline["snapshot"]:
            return  # an errored baseline is not a reference: runs keep waiting or use their basecheck
        keys = self.store.failing_keys(baseline["id"])
        for run_id in self.store.runs_awaiting_labels(baseline["project_id"], baseline["snapshot"],
                                                      baseline["base_sha"]):
            label_against(self.store, run_id, keys)

    def _label_from_check(self, check: dict) -> None:
        source = check["args"].get("from_run")
        if source is None:
            return
        if check["status"] == "error":
            self.store.add_warning(source, f"could not check the failures on the base branch (run "
                                           f"{check['id']} ended in error); they stay unlabelled")
            return
        run = self.store.get_run(source)
        if run is None or (run["snapshot"], run["base_sha"]) != (check["snapshot"], check["base_sha"]):
            self.store.add_warning(source, f"the base-branch check (run {check['id']}) ran on another base "
                                           "commit or sources; the failures stay unlabelled until a baseline "
                                           "for this run's key exists")
            return
        label_against(self.store, source, self.store.failing_keys(check["id"]))

    def _queue(self, project_id: int, mode: str, root: str, from_run: int | None = None) -> int:
        run_id = self.store.create_run(project_id, mode, {"repo": root, "mode": mode, "modules": [],
                                                          "tags": None, "from_run": from_run})
        _logger.info("queued %s run %s for project %s", mode, run_id, project_id)
        self.wake()
        return run_id
