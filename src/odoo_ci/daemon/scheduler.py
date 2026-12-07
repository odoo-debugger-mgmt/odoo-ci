"""After each run: label its failures against the base branch, and queue the baseline work
(a quick `basecheck` of just the failures, a background full `baseline`) when it is missing."""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from ..config import Config
from ..fingerprint import same_failure
from ..invalidation import affected
from ..store import Store
from ..testspec import spec_modules

_logger = logging.getLogger(__name__)
FINISHED = ("passed", "failed", "error")
BASELINE_RETRY_HOURS = 6  # a baseline in error on the same key, or one the user cancelled, waits this long
USER_CANCELLED = "cancelled by the user"  # the run's `error` when `odoo-ci cancel` stopped it


def label_against(store: Store, run_id: int, base_run_id: int, *, rerun_only: bool = False) -> None:
    """Label `run_id`'s unlabelled failures against the failures of `base_run_id` (a baseline or a
    basecheck): `baseline` when the base run has the same failure (same test, same fingerprint),
    `changed` when the same test fails there with another error and that error is gone here (its
    message is kept as `base_message`), `new` otherwise. Two failures of the same named test whose
    messages differ only in record ids in URLs are the same (fingerprint.same_failure). Results that name no test (`stderr`,
    errors logged outside a test, `install`) are never `changed`: their identity is shared by
    unrelated errors. A key or a result without a fingerprint (stored before fingerprints existed)
    matches on test identity alone. With `rerun_only` (a basecheck), results it could not rerun
    (no module) are labelled `baseline` when the check printed or logged the same error anyway, and
    otherwise stay unlabelled.
    """
    base_keys = store.failing_keys(base_run_id)
    base_messages = store.failing_messages(base_run_id)
    labels, changed, kept = {}, {}, set()
    pending = []
    for r in store.results(run_id, ["fail", "error"], label="unlabelled"):
        identity = (r["test_id"], r["klass"], r["method"])
        if ((*identity, r["fingerprint"]) in base_keys or (*identity, None) in base_keys
                or (r["fingerprint"] is None and identity in base_messages)
                or (identity[1] is not None and identity in base_messages
                    and same_failure(r["message"], base_messages[identity]))):
            labels[r["id"]] = "baseline"
            kept.add(identity)
        elif not (rerun_only and r["module"] is None):
            pending.append((r["id"], identity))
    for result_id, identity in pending:
        if identity[1] is not None and identity in base_messages and identity not in kept:
            labels[result_id], changed[result_id] = "changed", base_messages[identity]
        else:
            labels[result_id] = "new"
    store.set_labels(labels, changed)


def describe_update(old: dict, new: dict) -> str:
    """`odoo 36ae520f → 840e84e9`: the sources that differ between two snapshots."""
    return ", ".join(f"{name} {(old.get(name) or '-')[:8]} → {(new.get(name) or '-')[:8]}"
                     for name in sorted(set(old) | set(new)) if old.get(name) != new.get(name))


def mark_odoo_breaks(store: Store, run_id: int, base_run: dict, cfg: Config | None = None) -> None:
    """Spec §10, "base branch red on current Odoo": `run_id`'s `baseline` failures that the base
    branch did not have before the last Odoo update (the previous baseline of the same base commit,
    on other sources, passed the test; for an error that names no test, did not have it and installed
    fine) get `odoo_update`: a standard change broke client code, or a standard bug. Nothing when the
    base commit has no earlier baseline: the client may have changed."""
    if not base_run.get("snapshot") or not base_run.get("base_sha"):
        return
    previous = store.previous_baseline(base_run["project_id"], base_run["base_sha"], base_run["id"],
                                       base_run["snapshot"])
    if previous is None:
        return
    scope_spec = previous.get("tags_spec")  # the previous baseline's: every installed module (a basecheck
    if cfg is not None and scope_spec and base_run.get("version"):  # names only the failures)
        try:  # an update that touched nothing the baseline ran cannot have broken it (flaky, or the venv)
            if not affected(cfg, base_run["version"], previous["snapshot"], base_run["snapshot"],
                            spec_modules(scope_spec.split(","))):
                return
        except Exception:  # noqa: BLE001 - the sources cannot be compared: keep the claim
            _logger.debug("could not compare %s with %s", previous["snapshot"], base_run["snapshot"], exc_info=True)
    before = store.failing_keys(previous["id"])
    passed = store.passed_tests(previous["id"])
    installed = not any(key[0] == "install" for key in before)
    update = describe_update(previous["snapshot"], base_run["snapshot"])

    def new_since(r: dict) -> bool:
        if r["klass"] and r["method"]:  # the test ran and passed before (not: failed with another message)
            return (r["module"], r["klass"], r["method"]) in passed
        return installed and (r["test_id"], r["klass"], r["method"], r["fingerprint"]) not in before

    store.set_odoo_updates({r["id"]: update for r in store.results(run_id, ["fail", "error"], label="baseline")
                            if new_since(r)})


def find_reference(cfg: Config, store: Store, project_id: int, version: str, snapshot: dict,
                   base_sha: str) -> dict | None:
    """The baseline that labels runs on (snapshot, base commit): the one recorded on exactly these
    sources, else the latest one on other sources when the Odoo update between them touches
    neither the framework nor a module it ran (spec §9). A carried one has `carried_from_snapshot`."""
    exact = store.find_baseline(project_id, snapshot, base_sha)
    if exact is not None:
        return exact
    for baseline in store.baselines_for_base(project_id, base_sha):
        if not baseline["snapshot"] or not baseline["tags_spec"]:
            continue
        scope = spec_modules(baseline["tags_spec"].split(","))
        if not affected(cfg, version, baseline["snapshot"], snapshot, scope):
            return {**baseline, "carried_from_snapshot": baseline["snapshot"]}
    return None


def label_warnings(store: Store, run_id: int, base_keys: set[tuple[str, str]]) -> None:
    """Label `run_id`'s unlabelled warnings: `baseline` when the base branch logged the same one
    (same logger and cleaned message, in any test: which test logs it first depends on
    sharding), `new` otherwise."""
    store.set_labels({r["id"]: "baseline" if (r["test_id"], r["fingerprint"]) in base_keys else "new"
                      for r in store.results(run_id, ["warn"], label="unlabelled")})


class Scheduler:
    def __init__(self, cfg: Config, store: Store, sources, wake: Callable[[], None] = lambda: None):
        self.cfg = cfg
        self.store = store
        self.sources = sources
        self.wake = wake
        self._baseline_lock = threading.Lock()  # the executor and the fetcher both ensure baselines
        self._after_lock = threading.Lock()  # both lanes finish runs

    def after_run(self, run_id: int) -> None:
        with self._after_lock:
            self._after_run(run_id)

    def _after_run(self, run_id: int) -> None:
        run = self.store.get_run(run_id)
        if run is None or run["status"] not in FINISHED:
            return
        if run["mode"] == "baseline":
            self._label_waiting(run)
        elif run["mode"] == "basecheck":
            self._label_from_check(run)
        elif run["snapshot"] and run["base_sha"]:
            baseline = find_reference(self.cfg, self.store, run["project_id"], run["version"], run["snapshot"],
                                      run["base_sha"])
            if baseline is not None:
                label_against(self.store, run_id, baseline["id"])
                mark_odoo_breaks(self.store, run_id, baseline, self.cfg)
                label_warnings(self.store, run_id, self.store.warning_keys(baseline["id"]))
                self.store.set_base_queries(run_id, baseline["id"])  # only a baseline ran every passing test
            elif self.store.failing_keys(run_id) and not self._label_from_source_check(run):
                self._queue(run["project_id"], "basecheck", run["project_root"], from_run=run_id)
            self.ensure_baseline(run["project_id"], run["project_root"], run["snapshot"], run["base_sha"],
                                 run["version"])

    def ensure_baseline(self, project_id: int, root: str, snapshot: dict, base_sha: str,
                        version: str) -> int | None:
        if not self.cfg.background_baselines:
            return None
        with self._baseline_lock:
            return self._ensure_baseline(project_id, root, snapshot, base_sha, version)

    def _ensure_baseline(self, project_id: int, root: str, snapshot: dict, base_sha: str,
                         version: str) -> int | None:
        if (find_reference(self.cfg, self.store, project_id, version, snapshot, base_sha)
                or self.store.pending_baseline(project_id)):
            return None
        last = self.store.latest_baseline(project_id)
        if last is not None and time.time() - (last["finished_at"] or last["created_at"]) < BASELINE_RETRY_HOURS * 3600:
            if last["status"] == "error" and (last["snapshot"], last["base_sha"]) == (snapshot, base_sha):
                return None  # it just failed on these sources: no queue loop after every run and fetch
            if last["status"] == "cancelled" and last["error"] == USER_CANCELLED:
                return None  # the user stopped it (a daemon stop or the memory floor is not the user's choice)
        return self._queue(project_id, "baseline", root)

    def _label_waiting(self, baseline: dict) -> None:
        if baseline["status"] == "error" or not baseline["snapshot"]:
            return  # an errored baseline is not a reference: runs keep waiting or use their basecheck
        warning_keys = self.store.warning_keys(baseline["id"])
        for run_id in self.store.runs_awaiting_labels(baseline["project_id"], baseline["snapshot"],
                                                      baseline["base_sha"]):
            label_against(self.store, run_id, baseline["id"])
            mark_odoo_breaks(self.store, run_id, baseline, self.cfg)
            label_warnings(self.store, run_id, warning_keys)
            self.store.set_base_queries(run_id, baseline["id"])
        for run_id in self.store.runs_awaiting_comparison(baseline["project_id"], baseline["snapshot"],
                                                          baseline["base_sha"]):
            self.store.set_base_queries(run_id, baseline["id"])

    def _label_from_source_check(self, run: dict) -> bool:
        """A reused run (same inputs as `reused_from`): its source's basecheck labels it as well, on the
        same sources and base commit. False when there is none."""
        if not run.get("reused_from"):
            return False
        if self.store.finished_basecheck(run["reused_from"], ("queued", "running")):
            return True  # it labels this run too when it finishes (_label_from_check)
        check = self.store.finished_basecheck(run["reused_from"])
        if check is None or (check["snapshot"], check["base_sha"]) != (run["snapshot"], run["base_sha"]):
            return False
        label_against(self.store, run["id"], check["id"], rerun_only=True)
        mark_odoo_breaks(self.store, run["id"], check, self.cfg)
        return True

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
        label_against(self.store, source, check["id"], rerun_only=True)
        mark_odoo_breaks(self.store, source, check, self.cfg)
        for reused in self.store.reused_runs(source):  # same inputs: same labels
            other = self.store.get_run(reused)
            if other and (other["snapshot"], other["base_sha"]) == (check["snapshot"], check["base_sha"]):
                label_against(self.store, reused, check["id"], rerun_only=True)
                mark_odoo_breaks(self.store, reused, check, self.cfg)
        left = len(self.store.results(source, ["fail", "error"], label="unlabelled"))
        if left:
            how = "" if self.cfg.background_baselines else " (odoo-ci baseline run: background baselines are off)"
            self.store.add_warning(source, f"{left} failure{'' if left == 1 else 's'} could not be rerun "
                                           "on the base branch (no module, e.g. `install` or `stderr`); "
                                           f"the next baseline for this run's sources labels them{how}")

    def _queue(self, project_id: int, mode: str, root: str, from_run: int | None = None) -> int:
        args = {"repo": root, "mode": mode, "modules": [], "tags": None, "from_run": from_run}
        if mode == "baseline":
            args["background"] = True  # waits for background hours (an explicit `baseline run` does not)
        run_id = self.store.create_run(project_id, mode, args)
        _logger.info("queued %s run %s for project %s", mode, run_id, project_id)
        self.wake()
        return run_id
