import time

import pytest

from odoo_ci.daemon.scheduler import Scheduler
from odoo_ci.fingerprint import result_fingerprint
from odoo_ci.store import Store
from tests.helpers import make_config

SNAP = {"odoo": "o1", "enterprise": "e1"}


@pytest.fixture
def env(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    woken = []
    scheduler = Scheduler(make_config(tmp_path / "data"), store, sources=None, wake=lambda: woken.append(1))
    return store, pid, scheduler, woken


def finished(store, pid, mode, fails=(), status="failed", snapshot=SNAP, base="b1", from_run=None,
             messages=None, passes=(), queries=None):
    """`messages`: method -> the failure's message (its fingerprint is computed when it is stored);
    `queries`: method -> the query count of a passing test."""
    run_id = store.create_run(pid, mode, {"repo": "/repo", "mode": mode, "modules": [], "tags": None,
                                          "from_run": from_run})
    for name in passes:
        store.add_result(run_id, {"test_id": f"odoo.addons.m.tests.t.C.{name}", "module": "m",
                                  "klass": "C", "method": name, "status": "pass",
                                  "queries": (queries or {}).get(name)})
    for name in fails:
        store.add_result(run_id, {"test_id": f"odoo.addons.m.tests.t.C.{name}", "module": "m",
                                  "klass": "C", "method": name, "status": "fail",
                                  "message": (messages or {}).get(name)})
    store.update_run(run_id, status=status, snapshot=snapshot, base_sha=base, finished_at=time.time())
    return run_id


def labels(store, run_id):
    return {r["method"]: r["label"] for r in store.results(run_id, ["fail", "error"])}


def queued(store, pid):
    return [(r["mode"], r["args"]["from_run"]) for r in reversed(store.list_runs())
            if r["status"] == "queued" and r["project_id"] == pid]


def test_failures_are_labelled_against_the_matching_baseline(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", fails=["test_a", "test_b"])
    run = finished(store, pid, "fast", fails=["test_b", "test_c"])

    scheduler.after_run(run)

    assert labels(store, run) == {"test_b": "baseline", "test_c": "new"}
    assert queued(store, pid) == []


def log_error(store, run_id, message, fingerprint):
    store.add_result(run_id, {"test_id": "log:odoo.addons.m.models", "module": "m", "klass": "C",
                              "method": "test_a", "status": "error", "message": message,
                              "fingerprint": fingerprint})


def test_log_errors_match_the_baseline_only_with_the_same_fingerprint(env):
    store, pid, scheduler, _ = env
    baseline = finished(store, pid, "baseline")
    log_error(store, baseline, "known", "f1")
    run = finished(store, pid, "fast")
    log_error(store, run, "known", "f1")
    log_error(store, run, "other", "f2")  # same logger, same test, another error

    scheduler.after_run(run)

    assert {r["message"]: r["label"] for r in store.results(run, ["fail", "error"])} == \
        {"known": "baseline", "other": "new"}


def base_messages(store, run_id):
    return {r["method"]: r["base_message"] for r in store.results(run_id, ["fail", "error"])}


def test_a_test_failing_on_base_with_another_error_is_changed(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", fails=["test_a", "test_b"],
             messages={"test_a": "NameError: name 'date' is not defined", "test_b": "AssertionError: 1 != 2"})
    run = finished(store, pid, "fast", fails=["test_a", "test_b", "test_c"],
                   messages={"test_a": "AssertionError: -21.0 != 3", "test_b": "AssertionError: 1 != 2"})

    scheduler.after_run(run)

    assert labels(store, run) == {"test_a": "changed", "test_b": "baseline", "test_c": "new"}
    assert base_messages(store, run) == {"test_a": "NameError: name 'date' is not defined",
                                         "test_b": None, "test_c": None}


def test_the_same_failure_with_other_record_ids_in_a_url_is_baseline(env):
    """Feedback 2026-11-11: a signup link that differs only in the worker port, the database, the
    token and the record id (a basecheck runs fewer tests in its database than a full run)."""
    link = ("AssertionError: 'href=\"http://localhost:{}/web/signup' not found in '<a href=\"http://localhost:8069"
            "/web/signup?db=odooci_run_x_{}_w1&amp;token={}&amp;redirect=%2Fmail%2Fview%3Fres_id%3D{}\">'")
    finished(store := env[0], pid := env[1], "baseline", fails=["test_a"],
             messages={"test_a": link.format(18070, 185, "AfVP_GoAAAAAPj0TGMD", 10)})
    run = finished(store, pid, "fast", fails=["test_a"],
                   messages={"test_a": link.format(18073, 183, "Ad1M_GoAAAAArWWLlNr", 29)})

    env[2].after_run(run)

    assert labels(store, run) == {"test_a": "baseline"}


def test_any_matching_base_failure_of_a_test_makes_it_baseline(env):
    store, pid, scheduler, _ = env
    baseline = finished(store, pid, "baseline", fails=["test_a"], messages={"test_a": "e1"})
    store.add_result(baseline, {"test_id": "odoo.addons.m.tests.t.C.test_a", "module": "m", "klass": "C",
                                "method": "test_a", "status": "fail", "message": "e2"})  # another subtest
    run = finished(store, pid, "fast", fails=["test_a"], messages={"test_a": "e2"})

    scheduler.after_run(run)

    assert labels(store, run) == {"test_a": "baseline"}


def test_the_same_error_from_other_paths_and_lines_is_baseline(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", fails=["test_a"],
             messages={"test_a": 'File "/home/odoo/a/x.py", line 3: boom'})
    run = finished(store, pid, "fast", fails=["test_a"], messages={"test_a": 'File "/tmp/b/x.py", line 9: boom'})

    scheduler.after_run(run)

    assert labels(store, run) == {"test_a": "baseline"}


def test_a_base_failure_without_fingerprint_still_matches_on_identity(env):
    store, pid, scheduler, _ = env
    baseline = finished(store, pid, "baseline")
    store.add_result(baseline, {"test_id": "odoo.addons.m.tests.t.C.test_a", "module": "m", "klass": "C",
                                "method": "test_a", "status": "fail", "message": "old", "fingerprint": None})
    run = finished(store, pid, "fast", fails=["test_a"], messages={"test_a": "anything"})

    scheduler.after_run(run)

    assert labels(store, run) == {"test_a": "baseline"}


def test_a_basecheck_labels_changed_too(env):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_a"], messages={"test_a": "new error"})
    check = finished(store, pid, "basecheck", fails=["test_a"], from_run=source, messages={"test_a": "old error"})

    scheduler.after_run(check)

    assert labels(store, source) == {"test_a": "changed"}
    assert base_messages(store, source) == {"test_a": "old error"}


def test_a_baseline_stored_before_fingerprints_matches_log_errors_like_before(env):
    store, pid, scheduler, _ = env
    baseline = finished(store, pid, "baseline")
    log_error(store, baseline, "known", None)
    run = finished(store, pid, "fast")
    log_error(store, run, "anything", "f2")

    scheduler.after_run(run)

    assert [r["label"] for r in store.results(run, ["fail", "error"])] == ["baseline"]


def test_without_a_baseline_a_basecheck_and_one_background_baseline_are_queued(env):
    store, pid, scheduler, woken = env
    run = finished(store, pid, "fast", fails=["test_a"])
    scheduler.after_run(run)
    other = finished(store, pid, "full", fails=["test_b"])
    scheduler.after_run(other)

    assert queued(store, pid) == [("basecheck", run), ("baseline", None), ("basecheck", other)]
    assert woken


def test_a_passing_run_queues_no_basecheck(env):
    store, pid, scheduler, _ = env
    scheduler.after_run(finished(store, pid, "fast", status="passed"))
    assert queued(store, pid) == [("baseline", None)]


def test_basecheck_labels_its_source_run(env):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_a", "test_b"])
    check = finished(store, pid, "basecheck", fails=["test_a"], from_run=source)

    scheduler.after_run(check)

    assert labels(store, source) == {"test_a": "baseline", "test_b": "new"}


def test_basecheck_leaves_failures_it_cannot_rerun_for_the_baseline(env):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_a"])
    store.add_result(source, {"test_id": "stderr", "module": None, "klass": None, "method": None,
                              "status": "error", "message": "RuntimeError: boom", "fingerprint": "f1"})
    check = finished(store, pid, "basecheck", fails=["test_a"], from_run=source)

    scheduler.after_run(check)

    assert {r["test_id"]: r["label"] for r in store.results(source, ["fail", "error"])} == \
        {"odoo.addons.m.tests.t.C.test_a": "baseline", "stderr": None}
    warning = store.get_run(source)["warnings"][0]
    assert "could not be rerun on the base branch" in warning and "stay unlabelled" not in warning
    assert store.runs_awaiting_labels(pid, SNAP, "b1") == [source]


def test_errored_basecheck_leaves_labels_empty_with_a_warning(env):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_a"])
    check = finished(store, pid, "basecheck", status="error", from_run=source)

    scheduler.after_run(check)

    assert labels(store, source) == {"test_a": None}
    assert "could not check the failures on the base branch" in store.get_run(source)["warnings"][0]


def test_a_finished_baseline_labels_the_runs_waiting_for_it(env):
    store, pid, scheduler, _ = env
    waiting = finished(store, pid, "fast", fails=["test_a", "test_b"])
    baseline = finished(store, pid, "baseline", fails=["test_a"])

    scheduler.after_run(baseline)

    assert labels(store, waiting) == {"test_a": "baseline", "test_b": "new"}


def test_a_baseline_for_other_sources_never_labels(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", fails=["test_a"], snapshot={"odoo": "o2", "enterprise": "e1"})
    run = finished(store, pid, "fast", fails=["test_a"])

    scheduler.after_run(run)

    assert labels(store, run) == {"test_a": None}
    assert ("basecheck", run) in queued(store, pid)


def test_background_baselines_can_be_turned_off(env, tmp_path):
    store, pid, _, _ = env
    scheduler = Scheduler(make_config(tmp_path / "data", background_baselines=False), store, sources=None)
    scheduler.after_run(finished(store, pid, "fast", status="passed"))
    assert queued(store, pid) == []


@pytest.mark.parametrize("key", [{"base": "b2"}, {"snapshot": {"odoo": "o2", "enterprise": "e1"}}])
def test_a_basecheck_on_another_base_or_sources_never_labels(env, key):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_a"])
    check = finished(store, pid, "basecheck", fails=[], from_run=source, **key)

    scheduler.after_run(check)

    assert labels(store, source) == {"test_a": None}
    assert "other base commit or sources" in store.get_run(source)["warnings"][0]


def warning(store, run_id, message, fingerprint, method=None):
    return store.add_result(run_id, {"test_id": "log:odoo.fields", "module": None,
                                     "klass": "C" if method else None, "method": method,
                                     "status": "warn", "message": message, "fingerprint": fingerprint,
                                     "level": "WARNING", "occurrences": 1})


def warning_labels(store, run_id):
    return {r["message"]: r["label"] for r in store.results(run_id, ["warn"])}


def test_warnings_match_the_baseline_by_fingerprint_wherever_they_were_logged(env):
    store, pid, scheduler, _ = env
    baseline = finished(store, pid, "baseline", status="passed")
    warning(store, baseline, "known", "f1", method="test_a")
    run = finished(store, pid, "fast", status="passed")
    warning(store, run, "known", "f1", method="test_b")  # another test logged it first here
    warning(store, run, "mine", "f2")

    scheduler.after_run(run)

    assert warning_labels(store, run) == {"known": "baseline", "mine": "new"}
    assert queued(store, pid) == []


def test_warnings_alone_queue_a_baseline_but_no_basecheck(env):
    store, pid, scheduler, _ = env
    run = finished(store, pid, "fast", status="passed")
    warning(store, run, "mine", "f2")

    scheduler.after_run(run)

    assert queued(store, pid) == [("baseline", None)]  # a basecheck cannot reproduce warnings
    assert warning_labels(store, run) == {"mine": None}


def test_a_finished_baseline_labels_runs_waiting_with_warnings_only(env):
    store, pid, scheduler, _ = env
    waiting = finished(store, pid, "fast", status="passed")
    warning(store, waiting, "known", "f1")
    warning(store, waiting, "mine", "f2")
    baseline = finished(store, pid, "baseline", status="passed")
    warning(store, baseline, "known", "f1")

    scheduler.after_run(baseline)

    assert warning_labels(store, waiting) == {"known": "baseline", "mine": "new"}


def stray(store, run_id, message):
    store.add_result(run_id, {"test_id": "stderr", "module": None, "klass": None, "method": None,
                              "status": "error", "message": message, "traceback": message})


def test_errors_that_name_no_test_are_never_changed(env):
    # a stray traceback or an error logged outside any test shares its "identity" with every other one
    store, pid, scheduler, _ = env
    baseline = finished(store, pid, "baseline")
    stray(store, baseline, "KeyError: 'x'")
    store.add_result(baseline, {"test_id": "log:odoo.modules.loading", "module": None, "klass": None,
                                "method": None, "status": "error", "message": "Module stock: 3 failures"})
    run = finished(store, pid, "fast")
    stray(store, run, "KeyError: 'x'")
    stray(store, run, "ValueError: brand new")
    store.add_result(run, {"test_id": "log:odoo.modules.loading", "module": None, "klass": None,
                           "method": None, "status": "error", "message": "Module base: 1 errors"})

    scheduler.after_run(run)

    assert {r["message"]: (r["label"], r["base_message"]) for r in store.results(run, ["fail", "error"])} == {
        "KeyError: 'x'": ("baseline", None), "ValueError: brand new": ("new", None),
        "Module base: 1 errors": ("new", None)}


def test_another_error_next_to_the_base_one_in_the_same_test_is_new(env):
    store, pid, scheduler, _ = env
    baseline = finished(store, pid, "baseline")
    log_error(store, baseline, "known", result_fingerprint("log:odoo.addons.m.models", "known", None))
    run = finished(store, pid, "fast")
    for message in ("known", "other"):  # the base's error is still there: "other" comes on top of it
        store.add_result(run, {"test_id": "log:odoo.addons.m.models", "module": "m", "klass": "C",
                               "method": "test_a", "status": "error", "message": message})

    scheduler.after_run(run)

    assert {r["message"]: r["label"] for r in store.results(run, ["fail", "error"])} == \
        {"known": "baseline", "other": "new"}


def test_a_log_error_in_a_test_whose_base_error_is_gone_is_changed(env):
    store, pid, scheduler, _ = env
    baseline = finished(store, pid, "baseline")
    log_error(store, baseline, "known", result_fingerprint("log:odoo.addons.m.models", "known", None))
    run = finished(store, pid, "fast")
    store.add_result(run, {"test_id": "log:odoo.addons.m.models", "module": "m", "klass": "C",
                           "method": "test_a", "status": "error", "message": "other"})

    scheduler.after_run(run)

    assert [(r["label"], r["base_message"]) for r in store.results(run, ["fail", "error"])] == \
        [("changed", "known")]


SNAP2 = {"odoo": "o2", "enterprise": "e1"}


def test_a_baseline_carries_over_an_update_that_misses_its_scope(env, monkeypatch):
    from odoo_ci.daemon import scheduler as scheduler_mod

    store, pid, scheduler, _ = env
    seen = []
    monkeypatch.setattr(scheduler_mod, "affected",
                        lambda cfg, version, old, new, scope: seen.append((old, new, scope)) or [])
    baseline = finished(store, pid, "baseline", fails=["test_a"])
    store.update_run(baseline, tags_spec="/m,/base")
    run = finished(store, pid, "fast", fails=["test_a", "test_b"], snapshot=SNAP2)

    scheduler.after_run(run)

    assert labels(store, run) == {"test_a": "baseline", "test_b": "new"}
    assert seen and all(call == (SNAP, SNAP2, {"m", "base"}) for call in seen)
    assert queued(store, pid) == []  # no basecheck, no new baseline
    reference = scheduler_mod.find_reference(scheduler.cfg, store, pid, "18.0", SNAP2, "b1")
    assert reference["id"] == baseline and reference["carried_from_snapshot"] == SNAP


def test_a_baseline_does_not_carry_over_an_update_in_its_scope(env, monkeypatch):
    from odoo_ci.daemon import scheduler as scheduler_mod

    store, pid, scheduler, _ = env
    monkeypatch.setattr(scheduler_mod, "affected", lambda cfg, version, old, new, scope: ["odoo: m (x.py)"])
    baseline = finished(store, pid, "baseline", fails=["test_a"])
    store.update_run(baseline, tags_spec="/m")
    run = finished(store, pid, "fast", fails=["test_a"], snapshot=SNAP2)

    scheduler.after_run(run)

    assert labels(store, run) == {"test_a": None}
    assert ("basecheck", run) in queued(store, pid) and ("baseline", None) in queued(store, pid)
    assert scheduler_mod.find_reference(scheduler.cfg, store, pid, "18.0", SNAP2, "b1") is None


def test_an_errored_or_cancelled_baseline_is_not_queued_again_at_once(env):
    store, pid, scheduler, _ = env
    failed_baseline = finished(store, pid, "baseline", status="error")
    run = finished(store, pid, "fast", fails=["test_a"])

    scheduler.after_run(run)

    assert ("baseline", None) not in queued(store, pid)  # it failed minutes ago: no retry loop
    store.update_run(failed_baseline, finished_at=time.time() - 7 * 3600)
    scheduler.after_run(finished(store, pid, "fast", fails=["test_a"]))
    assert ("baseline", None) in queued(store, pid)  # hours later it is tried again


def test_a_baseline_the_user_cancelled_is_not_queued_again_at_once(env):
    from odoo_ci.daemon.scheduler import USER_CANCELLED
    store, pid, scheduler, _ = env
    queued_baseline = store.create_run(pid, "baseline", {"repo": "/repo", "mode": "baseline", "modules": [],
                                                          "tags": None, "from_run": None})
    store.update_run(queued_baseline, status="cancelled", error=USER_CANCELLED, finished_at=time.time())

    scheduler.after_run(finished(store, pid, "fast", fails=["test_a"]))  # cancelled before it ran: no key yet

    assert ("baseline", None) not in queued(store, pid)


def test_a_baseline_stopped_with_the_daemon_is_queued_again(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", status="cancelled")  # `odoo-ci daemon stop`: not the user's choice

    scheduler.after_run(finished(store, pid, "fast", fails=["test_a"]))

    assert ("baseline", None) in queued(store, pid)


def odoo_updates(store, run_id):
    return {r["method"]: r["odoo_update"] for r in store.results(run_id, ["fail", "error"])}


SNAP2 = {"odoo": "o2" * 8, "enterprise": "e1"}
SNAP1 = {"odoo": "o1" * 8, "enterprise": "e1"}


def test_a_failure_new_on_the_base_branch_since_an_odoo_update_says_so(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", fails=["test_old"], snapshot=SNAP1, passes=["test_broken"])
    finished(store, pid, "baseline", fails=["test_old", "test_broken"], snapshot=SNAP2)
    run = finished(store, pid, "fast", fails=["test_old", "test_broken", "test_mine"], snapshot=SNAP2)

    scheduler.after_run(run)

    assert labels(store, run) == {"test_old": "baseline", "test_broken": "baseline", "test_mine": "new"}
    assert odoo_updates(store, run) == {"test_old": None, "test_broken": "odoo o1o1o1o1 → o2o2o2o2",
                                        "test_mine": None}


def test_no_odoo_update_claim_when_the_base_commit_changed_too(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", snapshot=SNAP1, base="b0")
    finished(store, pid, "baseline", fails=["test_broken"], snapshot=SNAP2)
    run = finished(store, pid, "fast", fails=["test_broken"], snapshot=SNAP2)

    scheduler.after_run(run)

    assert labels(store, run) == {"test_broken": "baseline"}
    assert odoo_updates(store, run) == {"test_broken": None}


def test_a_baseline_labelled_later_also_says_since_the_odoo_update(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", snapshot=SNAP1, passes=["test_broken"])
    run = finished(store, pid, "fast", fails=["test_broken"], snapshot=SNAP2)
    scheduler.after_run(run)  # no baseline for SNAP2 yet: waits (a basecheck is queued)
    baseline = finished(store, pid, "baseline", fails=["test_broken"], snapshot=SNAP2)

    scheduler.after_run(baseline)

    assert labels(store, run) == {"test_broken": "baseline"}
    assert odoo_updates(store, run) == {"test_broken": "odoo o1o1o1o1 → o2o2o2o2"}


def test_a_basecheck_that_printed_the_same_stray_traceback_labels_it_baseline(env):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_a"])
    stray(store, source, "KeyError: 'x'")
    stray(store, source, "ValueError: only mine")
    check = finished(store, pid, "basecheck", fails=["test_a"], from_run=source)
    stray(store, check, "KeyError: 'x'")

    scheduler.after_run(check)

    assert {r["message"]: r["label"] for r in store.results(source, ["fail", "error"])} == {
        None: "baseline", "KeyError: 'x'": "baseline", "ValueError: only mine": None}
    warning = store.get_run(source)["warnings"][0]
    assert warning.startswith("1 failure could not be rerun")


def test_the_unlabelled_warning_names_baseline_run_when_background_baselines_are_off(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    scheduler = Scheduler(make_config(tmp_path / "data", background_baselines=False), store, sources=None)
    source = finished(store, pid, "fast", fails=["test_a"])
    stray(store, source, "ValueError: only mine")
    check = finished(store, pid, "basecheck", fails=["test_a"], from_run=source)

    scheduler.after_run(check)

    assert "odoo-ci baseline run" in store.get_run(source)["warnings"][0]


def test_two_threads_ensuring_a_baseline_queue_one(env, monkeypatch):
    import threading

    store, pid, scheduler, _ = env
    original = store.pending_baseline

    def slow_pending(project_id):
        found = original(project_id)
        time.sleep(0.1)  # both threads see "none pending" before either queues
        return found

    monkeypatch.setattr(store, "pending_baseline", slow_pending)
    threads = [threading.Thread(target=scheduler.ensure_baseline, args=(pid, "/repo", SNAP, "b9", "18.0"))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert queued(store, pid) == [("baseline", None)]



def test_a_test_already_failing_before_the_update_with_another_message_is_not_since_the_update(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", fails=["test_x"], snapshot=SNAP1, messages={"test_x": "record 41 missing"})
    finished(store, pid, "baseline", fails=["test_x"], snapshot=SNAP2, messages={"test_x": "record 57 missing"})
    run = finished(store, pid, "fast", fails=["test_x"], snapshot=SNAP2, messages={"test_x": "record 57 missing"})

    scheduler.after_run(run)

    assert labels(store, run) == {"test_x": "baseline"} and odoo_updates(store, run) == {"test_x": None}


def test_a_basecheck_also_says_since_the_odoo_update(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", snapshot=SNAP1, passes=["test_broken"])
    run = finished(store, pid, "fast", fails=["test_broken"], snapshot=SNAP2)
    check = finished(store, pid, "basecheck", fails=["test_broken"], snapshot=SNAP2, from_run=run)

    scheduler.after_run(check)

    assert labels(store, run) == {"test_broken": "baseline"}
    assert odoo_updates(store, run) == {"test_broken": "odoo o1o1o1o1 → o2o2o2o2"}


def test_baselines_the_scheduler_queues_are_background_runs(env):
    store, pid, scheduler, _ = env
    run = finished(store, pid, "fast", fails=["test_a"])
    scheduler.after_run(run)
    [baseline] = [r for r in store.list_runs() if r["mode"] == "baseline"]
    assert baseline["args"]["background"] is True


def test_a_reused_run_is_labelled_by_its_sources_basecheck(env):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_a"], base="b7")
    check = finished(store, pid, "basecheck", fails=["test_a"], from_run=source, base="b7")
    scheduler.after_run(check)
    reused = finished(store, pid, "fast", fails=["test_a"], base="b7")
    store.update_run(reused, reused_from=source)

    scheduler.after_run(reused)

    assert labels(store, reused) == {"test_a": "baseline"}
    assert ("basecheck", reused) not in queued(store, pid)


def test_a_reused_run_waits_for_its_sources_pending_basecheck(env):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_a"], base="b8")
    scheduler.after_run(source)  # queues the source's basecheck
    reused = finished(store, pid, "fast", fails=["test_a"], base="b8")
    store.update_run(reused, reused_from=source)
    scheduler.after_run(reused)
    assert [m for m, frm in queued(store, pid) if m == "basecheck"] == ["basecheck"]  # no second one
    [check_id] = [r["id"] for r in store.list_runs() if r["mode"] == "basecheck"]
    store.add_result(check_id, {"test_id": "odoo.addons.m.tests.t.C.test_a", "module": "m", "klass": "C",
                                "method": "test_a", "status": "fail"})
    store.update_run(check_id, status="failed", snapshot=SNAP, base_sha="b8", finished_at=time.time())

    scheduler.after_run(check_id)

    assert labels(store, source) == {"test_a": "baseline"} and labels(store, reused) == {"test_a": "baseline"}


def test_no_odoo_update_claim_when_the_update_touched_nothing_in_scope(env, monkeypatch):
    from odoo_ci.daemon import scheduler as scheduler_mod

    store, pid, scheduler, _ = env
    previous = finished(store, pid, "baseline", snapshot=SNAP1, passes=["test_broken"])
    store.update_run(previous, tags_spec="/m")
    base = finished(store, pid, "baseline", fails=["test_broken"], snapshot=SNAP2)
    store.update_run(base, tags_spec="/m")
    run = finished(store, pid, "fast", fails=["test_broken"], snapshot=SNAP2)
    monkeypatch.setattr(scheduler_mod, "affected", lambda cfg, version, old, new, scope: [])

    scheduler.after_run(run)

    assert odoo_updates(store, run) == {"test_broken": None}  # a flaky base, not the update


def test_a_carried_reference_marks_from_its_own_snapshot(env, monkeypatch):
    from odoo_ci.daemon import scheduler as scheduler_mod

    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", snapshot=SNAP1, passes=["test_broken"])
    carried = finished(store, pid, "baseline", fails=["test_broken"], snapshot=SNAP2)
    store.update_run(carried, tags_spec="/m")
    snap3 = {"odoo": "o3" * 8, "enterprise": "e1"}
    run = finished(store, pid, "fast", fails=["test_broken"], snapshot=snap3)
    monkeypatch.setattr(scheduler_mod, "affected", lambda cfg, version, old, new, scope:
                        [] if new == snap3 else ["odoo: m (x.py)"])  # SNAP2 -> snap3 carries over

    scheduler.after_run(run)

    assert labels(store, run) == {"test_broken": "baseline"}
    assert odoo_updates(store, run) == {"test_broken": "odoo o1o1o1o1 → o2o2o2o2"}


def test_a_basecheck_reference_still_says_since_the_odoo_update(env, monkeypatch):
    from odoo_ci.daemon import scheduler as scheduler_mod

    store, pid, scheduler, _ = env
    previous = finished(store, pid, "baseline", snapshot=SNAP1, passes=["test_broken"])
    store.update_run(previous, tags_spec="/account,/m")
    run = finished(store, pid, "fast", fails=["test_broken"], snapshot=SNAP2)
    check = finished(store, pid, "basecheck", fails=["test_broken"], snapshot=SNAP2, from_run=run)
    store.update_run(check, tags_spec="/m:C.test_broken")  # a basecheck names only the failures
    monkeypatch.setattr(scheduler_mod, "affected", lambda cfg, version, old, new, scope:
                        ["odoo: account (addons/account/models/x.py)"] if "account" in scope else [])

    scheduler.after_run(check)

    assert odoo_updates(store, run) == {"test_broken": "odoo o1o1o1o1 → o2o2o2o2"}


def test_the_labelling_baseline_compares_query_counts(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", status="passed", passes=["test_a"], queries={"test_a": 100})
    run = finished(store, pid, "fast", fails=["test_b"], passes=["test_a"], queries={"test_a": 300})

    scheduler.after_run(run)

    got = store.get_run(run)
    assert [(s["method"], s["queries"], s["base_queries"]) for s in got["slower"]] == [("test_a", 300, 100)]
    assert got["status"] == "failed" and labels(store, run) == {"test_b": "new"}  # slower changes neither


def test_a_baseline_finishing_later_compares_the_waiting_runs(env):
    store, pid, scheduler, _ = env
    waiting = finished(store, pid, "fast", fails=["test_b"], passes=["test_a"], queries={"test_a": 300})
    scheduler.after_run(waiting)
    assert store.get_run(waiting)["slower"] is None
    baseline = finished(store, pid, "baseline", status="passed", passes=["test_a"], queries={"test_a": 100})

    scheduler.after_run(baseline)

    assert [s["method"] for s in store.get_run(waiting)["slower"]] == ["test_a"]


def test_a_basecheck_never_compares_counts(env):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_b"], passes=["test_a"], queries={"test_a": 300})
    check = finished(store, pid, "basecheck", fails=["test_b"], passes=["test_a"], queries={"test_a": 100},
                     from_run=source)

    scheduler.after_run(check)

    assert store.get_run(source)["slower"] is None


def test_a_baseline_finishing_later_compares_passing_runs_too(env):
    store, pid, scheduler, _ = env
    waiting = finished(store, pid, "fast", status="passed", passes=["test_a"], queries={"test_a": 300})
    scheduler.after_run(waiting)
    baseline = finished(store, pid, "baseline", status="passed", passes=["test_a"], queries={"test_a": 100})

    scheduler.after_run(baseline)

    assert [s["method"] for s in store.get_run(waiting)["slower"]] == ["test_a"]


def test_a_baseline_finishing_later_compares_runs_a_basecheck_already_labelled(env):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_b"], passes=["test_a"], queries={"test_a": 300})
    scheduler.after_run(source)
    scheduler.after_run(finished(store, pid, "basecheck", fails=["test_b"], from_run=source))
    assert labels(store, source) == {"test_b": "baseline"}
    baseline = finished(store, pid, "baseline", fails=["test_b"], passes=["test_a"], queries={"test_a": 100})

    scheduler.after_run(baseline)

    assert [s["method"] for s in store.get_run(source)["slower"]] == ["test_a"]



def test_after_run_is_serialised(tmp_path):
    """Two lanes finish runs at the same time: labelling and queueing baselines must not interleave."""
    import threading

    class SlowStore:
        def __init__(self):
            self.inside, self.most = 0, 0
            self.lock = threading.Lock()

        def get_run(self, run_id):
            with self.lock:
                self.inside += 1
                self.most = max(self.most, self.inside)
            time.sleep(0.2)
            with self.lock:
                self.inside -= 1

    store = SlowStore()
    scheduler = Scheduler(make_config(tmp_path / "data"), store, sources=None)
    threads = [threading.Thread(target=scheduler.after_run, args=(n,)) for n in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)

    assert store.most == 1
