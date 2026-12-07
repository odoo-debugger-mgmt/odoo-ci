import sqlite3
import time
from pathlib import Path

import pytest

from odoo_ci.fingerprint import fingerprint, result_fingerprint
from odoo_ci.store import BACKGROUND, FOREGROUND, Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "s.sqlite")


def new_run(store, root, mode="full", extra=None):
    pid = store.upsert_project(root, root.name, "18.0")
    return pid, store.create_run(pid, mode, {"repo": str(root), "mode": mode, **(extra or {})})


def fail_result(test_id="odoo.addons.m.tests.t.C.test_b", **extra):
    r = {"test_id": test_id, "module": "m", "klass": "C", "method": "test_b", "status": "fail",
         "duration": 2.0, "message": "boom", "traceback": "TB", "log_tail": "LOG", "worker": 0,
         "logfile": "/w.log"}
    r.update(extra)
    return r


def test_run_lifecycle_counts_and_decoding(store, tmp_path):
    pid, rid = new_run(store, tmp_path / "repo")
    assert store.upsert_project(tmp_path / "repo", "repo", "18.0") == pid
    assert store.next_queued(FOREGROUND) == rid

    store.update_run(rid, status="running", phase="tests", snapshot={"odoo": "abc"})
    store.add_warning(rid, "w1")
    store.add_warning(rid, "w2")
    store.add_result(rid, {"test_id": "t1", "module": "m", "klass": "C", "method": "test_a",
                           "status": "pass", "duration": 1.5})
    store.add_result(rid, fail_result())

    run = store.get_run(rid)
    assert run["status"] == "running" and run["phase"] == "tests"
    assert run["args"]["mode"] == "full" and run["snapshot"] == {"odoo": "abc"}
    assert run["warnings"] == ["w1", "w2"]
    assert run["counts"] == {"pass": 1, "fail": 1}
    assert run["project_name"] == "repo" and run["project_root"] == str(tmp_path / "repo")
    assert run["version"] == "18.0"
    assert store.next_queued(FOREGROUND) is None


def test_result_listing_is_light_detail_is_full(store, tmp_path):
    _, rid = new_run(store, tmp_path / "repo")
    store.add_result(rid, {"test_id": "t1", "module": "m", "klass": "C", "method": "a", "status": "pass"})
    store.add_result(rid, fail_result())

    listed = store.results(rid, ["fail", "error"])

    assert [r["test_id"] for r in listed] == ["odoo.addons.m.tests.t.C.test_b"]
    assert "traceback" not in listed[0] and "log_tail" not in listed[0]
    detail = store.result(listed[0]["id"])
    assert detail["traceback"] == "TB" and detail["log_tail"] == "LOG" and detail["run_id"] == rid
    assert store.result(9999) is None


def test_abort_unfinished_only_touches_running_runs(store, tmp_path):
    _, queued = new_run(store, tmp_path / "repo")
    _, running = new_run(store, tmp_path / "repo")
    _, done = new_run(store, tmp_path / "repo")
    store.update_run(running, status="running")
    store.update_run(done, status="passed")

    assert store.abort_unfinished() == 1

    assert store.get_run(queued)["status"] == "queued"
    aborted = store.get_run(running)
    assert aborted["status"] == "aborted" and "daemon stopped" in aborted["error"]
    assert aborted["finished_at"] is not None
    assert store.get_run(done)["status"] == "passed"


def test_update_run_rejects_unknown_fields(store, tmp_path):
    _, rid = new_run(store, tmp_path / "repo")
    with pytest.raises(ValueError, match="bogus"):
        store.update_run(rid, bogus=1)


def test_list_runs_filters_by_project_newest_first(store, tmp_path):
    _, a1 = new_run(store, tmp_path / "a")
    _, b1 = new_run(store, tmp_path / "b")
    _, a2 = new_run(store, tmp_path / "a")
    assert [r["id"] for r in store.list_runs(tmp_path / "a")] == [a2, a1]
    assert [r["id"] for r in store.list_runs(limit=2)] == [a2, b1]


def test_templates_crud_and_lru_order(store, tmp_path):
    pid, _ = new_run(store, tmp_path / "repo")
    store.put_template("k1", "odooci_tpl_k1", pid, "ready", installed=["base"],
                       snapshot={"odoo": "/x"}, tree="/t")
    time.sleep(0.01)
    store.put_template("k2", "odooci_tpl_k2", pid, "ready", installed=["base"])
    time.sleep(0.01)
    store.touch_template("k1")

    assert [t["key"] for t in store.list_templates()] == ["k1", "k2"]
    t1 = store.get_template("k1")
    assert t1["installed"] == ["base"] and t1["snapshot"] == {"odoo": "/x"} and t1["tree"] == "/t"
    store.put_template("k1", "odooci_tpl_k1", pid, "failed", error="nope")
    assert store.get_template("k1")["status"] == "failed"
    store.delete_template("k2")
    assert store.get_template("k2") is None


def test_module_durations_use_latest_non_rerun_run(store, tmp_path):
    pid, full = new_run(store, tmp_path / "repo", "full")
    for module, duration in (("m1", 1.0), ("m1", 2.0), ("m2", 5.0)):
        store.add_result(full, {"test_id": f"{module}-{duration}", "module": module, "status": "pass",
                                "duration": duration})
    changed = store.create_run(pid, "changed", {})
    store.add_result(changed, {"test_id": "x", "module": "m1", "status": "pass", "duration": 10.0})
    rerun = store.create_run(pid, "failed", {})
    store.add_result(rerun, {"test_id": "y", "module": "m1", "status": "pass", "duration": 0.1})

    assert store.module_durations(pid) == {"m1": 10.0, "m2": 5.0}


def test_meta_and_active_projects(store, tmp_path):
    assert store.get_meta("last_fetch") is None
    store.set_meta("last_fetch", "123")
    store.set_meta("last_fetch", "456")
    assert store.get_meta("last_fetch") == "456"
    store.upsert_project(tmp_path / "repo", "repo", "18.0")
    assert [p["name"] for p in store.active_projects()] == ["repo"]


def test_test_durations_per_method_from_the_latest_module_run(store, tmp_path):
    pid, full = new_run(store, tmp_path / "repo", "full")
    for klass, method, duration in (("A", "t1", 1.0), ("A", "t2", 2.0), ("B", "t1", 5.0)):
        store.add_result(full, {"test_id": f"{klass}.{method}", "module": "m1", "klass": klass,
                                "method": method, "status": "pass", "duration": duration})
    store.add_result(full, {"test_id": "log:odoo.x", "module": "m1", "klass": "A", "method": "t1",
                            "status": "error", "duration": None})
    rerun = store.create_run(pid, "failed", {})
    store.add_result(rerun, {"test_id": "A.t1", "module": "m1", "klass": "A", "method": "t1",
                             "status": "pass", "duration": 9.0})

    assert store.test_durations(pid) == {("m1", "A", "t1"): 1.0, ("m1", "A", "t2"): 2.0,
                                         ("m1", "B", "t1"): 5.0}


OLD_SCHEMA = """
CREATE TABLE projects (id INTEGER PRIMARY KEY, root TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
                       version TEXT NOT NULL, last_used_at REAL NOT NULL);
CREATE TABLE runs (id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
                   mode TEXT NOT NULL, args_json TEXT NOT NULL, status TEXT NOT NULL, phase TEXT,
                   head_sha TEXT, base_sha TEXT, dirty INTEGER, snapshot_json TEXT, tags_spec TEXT,
                   workers INTEGER, warnings_json TEXT NOT NULL DEFAULT '[]', error TEXT,
                   created_at REAL NOT NULL, started_at REAL, finished_at REAL);
"""


def test_old_databases_gain_the_selection_column(tmp_path):
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript(OLD_SCHEMA)
    db.close()

    store = Store(path)
    pid = store.upsert_project(tmp_path, "p", "18.0")
    run_id = store.create_run(pid, "fast", {})
    store.update_run(run_id, selection={"specs": ["/a"]})

    assert store.get_run(run_id)["selection"] == {"specs": ["/a"]}


OLD_RESULTS = OLD_SCHEMA + """
CREATE TABLE results (id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id),
                      test_id TEXT NOT NULL, module TEXT, klass TEXT, method TEXT, status TEXT NOT NULL,
                      duration REAL, message TEXT, traceback TEXT, log_tail TEXT, label TEXT,
                      worker INTEGER, logfile TEXT);
"""


def test_old_databases_gain_the_fingerprint_column(tmp_path):
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript(OLD_RESULTS)
    db.close()

    store = Store(path)
    pid = store.upsert_project(tmp_path, "p", "18.0")
    run_id = store.create_run(pid, "fast", {})
    store.add_result(run_id, {"test_id": "log:x", "status": "error", "fingerprint": "f1"})

    assert store.results(run_id)[0]["fingerprint"] == "f1"
    assert store.failing_keys(run_id) == {("log:x", None, None, "f1")}
    assert store.results(run_id)[0]["base_message"] is None  # and the base_message column


def test_scheduler_baselines_go_to_the_background_lane(store, tmp_path):
    pid, baseline = new_run(store, tmp_path / "repo", "baseline", {"background": True})
    fast = store.create_run(pid, "fast", {})

    assert store.next_queued(FOREGROUND) == fast and store.next_queued(BACKGROUND) == baseline
    store.update_run(fast, status="passed")
    assert store.next_queued(FOREGROUND) is None and store.next_queued(BACKGROUND) == baseline


def test_find_baseline_matches_snapshot_and_base_exactly(store, tmp_path):
    pid, b1 = new_run(store, tmp_path / "repo", "baseline")
    store.update_run(b1, status="failed", base_sha="aaa", snapshot={"odoo": "1", "enterprise": "2"})

    assert store.find_baseline(pid, {"enterprise": "2", "odoo": "1"}, "aaa")["id"] == b1
    assert store.find_baseline(pid, {"odoo": "1", "enterprise": "3"}, "aaa") is None
    assert store.find_baseline(pid, {"odoo": "1", "enterprise": "2"}, "bbb") is None

    b2 = store.create_run(pid, "baseline", {})
    assert store.pending_baseline(pid)["id"] == b2
    store.update_run(b2, status="error", base_sha="aaa", snapshot={"odoo": "1", "enterprise": "2"})
    assert store.find_baseline(pid, {"odoo": "1", "enterprise": "2"}, "aaa")["id"] == b1  # errors don't count
    assert store.pending_baseline(pid) is None


def test_labels_are_stored_counted_and_filterable(store, tmp_path):
    pid, run_id = new_run(store, tmp_path / "repo", "fast")
    a = store.add_result(run_id, fail_result("odoo.addons.m.tests.t.C.test_a", method="test_a"))
    b = store.add_result(run_id, fail_result())
    store.add_result(run_id, {"test_id": "ok", "status": "pass"})
    store.update_run(run_id, status="failed", base_sha="aaa", snapshot={"odoo": "1"})

    fp = result_fingerprint("x", "boom", "TB")  # a test failure's fingerprint does not depend on its id
    assert store.failing_keys(run_id) == {("odoo.addons.m.tests.t.C.test_a", "C", "test_a", fp),
                                          ("odoo.addons.m.tests.t.C.test_b", "C", "test_b", fp)}
    assert store.get_run(run_id)["labels"] == {"unlabelled": 2}
    assert store.runs_awaiting_labels(pid, {"odoo": "1"}, "aaa") == [run_id]

    store.set_labels({a: "baseline", b: "new"})

    assert [r["id"] for r in store.results(run_id, ["fail", "error"], label="new")] == [b]
    assert store.get_run(run_id)["labels"] == {"baseline": 1, "new": 1}
    assert store.runs_awaiting_labels(pid, {"odoo": "1"}, "aaa") == []


def test_fast_runs_do_not_replace_the_duration_history(store, tmp_path):
    pid, full = new_run(store, tmp_path / "repo", "full")
    for klass in ("A", "B"):
        store.add_result(full, {"test_id": f"web-{klass}", "module": "web", "klass": klass, "method": "test_x",
                                "status": "pass", "duration": 100.0})
    fast = store.create_run(pid, "fast", {})  # ran one class of web only
    store.add_result(fast, {"test_id": "web-A-2", "module": "web", "klass": "A", "method": "test_x",
                            "status": "pass", "duration": 2.0})

    assert store.module_durations(pid) == {"web": 200.0}
    assert store.test_durations(pid) == {("web", "A", "test_x"): 100.0, ("web", "B", "test_x"): 100.0}


def test_queued_runs_know_how_many_start_before_them(store, tmp_path):
    root = tmp_path / "repo"
    _, background = new_run(store, root, mode="baseline", extra={"background": True})
    _, running = new_run(store, root)
    store.update_run(running, status="running")
    _, first = new_run(store, root)
    _, second = new_run(store, root, mode="fast")

    fg = {"running": running, "lane": "foreground", "held": None}
    assert store.get_run(first)["queue"] == {"ahead": 0, **fg}
    assert store.get_run(second)["queue"] == {"ahead": 1, **fg}
    assert store.get_run(background)["queue"] == {"ahead": 0, "running": None, "lane": "background",
                                                  "held": None}  # its own lane: waits for no foreground run
    assert store.get_run(running)["queue"] is None
    assert [r["queue"] for r in store.list_runs(root, 2)] == [{"ahead": 1, **fg}, {"ahead": 0, **fg}]


def test_a_pending_baseline_has_its_counts_and_queue_position(store, tmp_path):
    pid, baseline = new_run(store, tmp_path / "repo", mode="baseline")
    pending = store.pending_baseline(pid)
    assert pending["id"] == baseline and pending["counts"] == {} and pending["queue"] == {
        "ahead": 0, "running": None, "lane": "foreground", "held": None}


def test_old_databases_gain_the_level_column(tmp_path):
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript(OLD_RESULTS)
    db.close()

    store = Store(path)
    pid = store.upsert_project(tmp_path, "p", "18.0")
    run_id = store.create_run(pid, "fast", {})
    result_id = store.add_result(run_id, {"test_id": "log:x", "status": "error", "level": "INFO"})

    assert store.result(result_id)["level"] == "INFO"


def test_stored_fingerprints_follow_the_current_cleaners(tmp_path):
    path = tmp_path / "s.sqlite"
    store = Store(path)
    _, run_id = new_run(store, tmp_path / "repo")
    tb = "Traceback (most recent call last):\nRuntimeError: boom"
    log = store.add_result(run_id, fail_result("log:odoo.http", message="GET /my/orders/5 failed",
                                               traceback=None, fingerprint="stale1"))
    stray = store.add_result(run_id, fail_result("stderr", message="RuntimeError: boom (printed 2 times)",
                                                 traceback=tb, fingerprint="stale2"))
    test = store.add_result(run_id, fail_result(fingerprint="stale3"))
    passed = store.add_result(run_id, fail_result(status="pass", message=None, traceback=None))

    Store(path)  # what the daemon does when it starts

    assert store.result(log)["fingerprint"] == fingerprint("GET /my/orders/5 failed")
    assert store.result(stray)["fingerprint"] == fingerprint("RuntimeError: boom", tb)
    assert store.result(test)["fingerprint"] == fingerprint("boom", "TB")
    assert store.result(passed)["fingerprint"] is None


def test_a_baseline_recorded_before_an_upgrade_of_the_detector_is_not_reused(tmp_path):
    # it lacks the errors the new detector reports (tracebacks logged at INFO): reusing it would
    # label them `new` until the base branch moves
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript(OLD_RESULTS + """
        INSERT INTO projects VALUES (1, '/repo', 'repo', '18.0', 0);
        INSERT INTO runs (id, project_id, mode, args_json, status, base_sha, snapshot_json, created_at)
        VALUES (1, 1, 'baseline', '{}', 'passed', 'aaa', '{"odoo": "1"}', 0);
    """)
    db.close()

    store = Store(path)
    assert store.find_baseline(1, {"odoo": "1"}, "aaa") is None
    fresh = store.create_run(1, "baseline", {})
    store.update_run(fresh, status="passed", base_sha="aaa", snapshot={"odoo": "1"})
    assert store.find_baseline(1, {"odoo": "1"}, "aaa")["id"] == fresh


def warn_result(message="Field x.y: unknown parameter 'tracking'", fingerprint="f1", **extra):
    r = {"test_id": "log:odoo.fields", "status": "warn", "message": message, "fingerprint": fingerprint,
         "level": "WARNING", "occurrences": 230}
    r.update(extra)
    return r


def test_warnings_are_counted_apart_from_failures(store, tmp_path):
    _, run_id = new_run(store, tmp_path / "repo", "fast")
    store.add_result(run_id, fail_result())
    store.add_result(run_id, warn_result())
    store.update_run(run_id, status="failed", base_sha="aaa", snapshot={"odoo": "1"})

    run = store.get_run(run_id)
    assert run["counts"] == {"fail": 1, "warn": 1}
    assert run["labels"] == {"unlabelled": 1} and run["log_warnings"] == {"unlabelled": 1}
    assert store.failing_keys(run_id) == {("odoo.addons.m.tests.t.C.test_b", "C", "test_b",
                                           result_fingerprint("odoo.addons.m.tests.t.C.test_b", "boom", "TB"))}
    assert store.warning_keys(run_id) == {("log:odoo.fields", "f1")}
    [listed] = store.results(run_id, ["warn"])
    assert (listed["occurrences"], listed["level"]) == (230, "WARNING")


def test_runs_with_only_unlabelled_warnings_await_a_baseline(store, tmp_path):
    pid, run_id = new_run(store, tmp_path / "repo", "fast")
    w = store.add_result(run_id, warn_result())
    store.update_run(run_id, status="passed", base_sha="aaa", snapshot={"odoo": "1"})

    assert store.runs_awaiting_labels(pid, {"odoo": "1"}, "aaa") == [run_id]
    store.set_labels({w: "new"})
    assert store.runs_awaiting_labels(pid, {"odoo": "1"}, "aaa") == []
    assert store.get_run(run_id)["log_warnings"] == {"new": 1}


def test_old_databases_gain_the_occurrences_column(tmp_path):
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript(OLD_RESULTS)
    db.close()

    store = Store(path)
    pid = store.upsert_project(tmp_path, "p", "18.0")
    run_id = store.create_run(pid, "fast", {})
    result_id = store.add_result(run_id, warn_result(occurrences=3))

    assert store.result(result_id)["occurrences"] == 3


def test_a_baseline_recorded_before_warnings_were_reported_is_not_reused(store, tmp_path):
    # it has no `warn` results: reusing it would label every warning `new`
    pid, run_id = new_run(store, tmp_path / "repo", "baseline")
    store.update_run(run_id, status="passed", base_sha="aaa", snapshot={"odoo": "1"})
    assert store.find_baseline(pid, {"odoo": "1"}, "aaa")["id"] == run_id

    store._exec("UPDATE runs SET results_version = 2 WHERE id = ?", (run_id,))

    assert store.find_baseline(pid, {"odoo": "1"}, "aaa") is None


def test_runs_carry_uncommitted_files_upstream_and_committed(store, tmp_path):
    pid, rid = new_run(store, tmp_path / "repo")
    run = store.get_run(rid)
    assert run["uncommitted_files"] == [] and run["upstream"] is None and run["committed"] is False

    files = [{"path": "m/a.py", "ignored": False, "effect": "install", "why": "x"}]
    store.update_run(rid, uncommitted_files=files, upstream={"ref": "origin/x", "ahead": 2, "behind": 0})
    for run in (store.get_run(rid), store.list_runs(tmp_path / "repo")[0]):
        assert run["uncommitted_files"] == files
        assert run["upstream"] == {"ref": "origin/x", "ahead": 2, "behind": 0}

    committed = store.create_run(pid, "fast", {"repo": str(tmp_path / "repo"), "committed": True})
    assert store.get_run(committed)["committed"] is True


def test_old_databases_gain_the_uncommitted_and_upstream_columns(tmp_path):
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript(OLD_SCHEMA)
    db.close()

    store = Store(path)
    pid = store.upsert_project(tmp_path, "p", "18.0")
    run_id = store.create_run(pid, "fast", {})
    store.update_run(run_id, upstream={"ref": None, "ahead": None, "behind": None})
    assert store.get_run(run_id)["upstream"] == {"ref": None, "ahead": None, "behind": None}


def test_failures_are_stored_with_a_fingerprint(store, tmp_path):
    _, run_id = new_run(store, tmp_path / "repo")
    tb = "Traceback (most recent call last):\nAssertionError: 1 != 2"
    rid = store.add_result(run_id, fail_result(message="AssertionError: 1 != 2", traceback=tb))
    legacy = store.add_result(run_id, fail_result(fingerprint=None))  # stored before test fingerprints
    passed = store.add_result(run_id, fail_result(status="pass", message=None, traceback=None))

    assert store.result(rid)["fingerprint"] == result_fingerprint("odoo.addons.m.tests.t.C.test_b",
                                                                  "AssertionError: 1 != 2", tb)
    assert store.result(legacy)["fingerprint"] is None
    assert store.result(passed)["fingerprint"] is None


def test_reopening_fills_in_fingerprints_of_old_failures(tmp_path):
    path = tmp_path / "s.sqlite"
    store = Store(path)
    _, run_id = new_run(store, tmp_path / "repo")
    old = store.add_result(run_id, fail_result(fingerprint=None))
    store.set_labels({old: "baseline"})

    row = Store(path).result(old)

    assert row["fingerprint"] == result_fingerprint(row["test_id"], "boom", "TB")
    assert row["label"] == "baseline"


def test_base_messages_and_changed_labels_are_stored(store, tmp_path):
    _, run_id = new_run(store, tmp_path / "repo")
    first = store.add_result(run_id, fail_result(message="first"))
    store.add_result(run_id, fail_result(message="second"))
    store.add_result(run_id, fail_result("ok", status="pass"))

    assert store.failing_messages(run_id) == {("odoo.addons.m.tests.t.C.test_b", "C", "test_b"): "first"}

    store.set_labels({first: "changed"}, {first: "NameError: x"})

    listed = store.results(run_id, ["fail"])
    assert [(r["label"], r["base_message"]) for r in listed] == [("changed", "NameError: x"), (None, None)]
    assert store.result(first)["base_message"] == "NameError: x"


def traced(store) -> list[str]:
    statements: list[str] = []
    store._db.set_trace_callback(statements.append)
    return statements


def in_one_transaction(statements: list[str], update: str) -> bool:
    """Every `update` statement runs between one BEGIN and the COMMIT after it (autocommit would
    sync the file once per row: seconds on the first start after an upgrade)."""
    updates = [i for i, s in enumerate(statements) if s.startswith(update)]
    begins = [i for i, s in enumerate(statements) if s.startswith("BEGIN")]
    commits = [i for i, s in enumerate(statements) if s.startswith("COMMIT")]
    return bool(updates and begins and commits) and begins[0] < updates[0] and updates[-1] < commits[0] \
        and not any(begins[0] < i < updates[-1] for i in commits)


def test_back_filling_fingerprints_is_one_transaction(tmp_path):
    path = tmp_path / "s.sqlite"
    store = Store(path)
    _, run_id = new_run(store, tmp_path / "repo")
    for n in range(3):
        store.add_result(run_id, fail_result(message=f"boom {n}", fingerprint=None))
    statements = traced(store)

    assert store.refresh_fingerprints() == 3

    assert in_one_transaction(statements, "UPDATE results SET fingerprint")


def test_labels_are_set_in_one_transaction(store, tmp_path):
    _, run_id = new_run(store, tmp_path / "repo")
    ids = [store.add_result(run_id, fail_result(message=f"boom {n}")) for n in range(3)]
    statements = traced(store)

    store.set_labels({i: "changed" for i in ids}, {i: "old" for i in ids})

    assert in_one_transaction(statements, "UPDATE results SET")
    assert {r["label"] for r in store.results(run_id)} == {"changed"}


def test_head_templates_store_their_build_events(store, tmp_path):
    pid, _ = new_run(store, tmp_path / "repo")
    events = {"events": [{"event": "log_warning", "logger": "odoo.fields", "message": "w"}],
              "strays": ["Traceback (most recent call last):\nKeyError: 'k'"], "log": "/runs/1/template.log"}
    store.put_template("h1", "odooci_tpl_h1", pid, "ready", installed=["base"], snapshot={}, tree="/t",
                       kind="head", events=events)
    store.put_template("b1", "odooci_tpl_b1", pid, "ready", installed=["base"], snapshot={}, tree="/t")

    head, base = store.get_template("h1"), store.get_template("b1")
    assert (head["kind"], head["events"]) == ("head", events)
    assert (base["kind"], base["events"]) == (None, None)


def test_old_template_tables_gain_kind_and_events(tmp_path):
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript("CREATE TABLE templates (key TEXT PRIMARY KEY, dbname TEXT NOT NULL, project_id INTEGER, "
                     "status TEXT NOT NULL, installed_json TEXT, snapshot_json TEXT, tree TEXT, "
                     "build_seconds REAL, error TEXT, created_at REAL NOT NULL, last_used_at REAL NOT NULL);"
                     "INSERT INTO templates VALUES ('k', 'odooci_tpl_k', 1, 'ready', '[]', '{}', '/t', 1, NULL, 1, 1);")
    db.close()

    template = Store(path).get_template("k")

    assert (template["kind"], template["events"]) == (None, None)


def test_duration_history_leaves_out_the_at_install_part(store, tmp_path):
    pid, run_id = new_run(store, tmp_path / "repo", "full")
    store.update_run(run_id, workers=2, status="failed")
    for worker, klass, seconds in ((0, "TestPost", 5.0), (1, "TestPost2", 3.0), (2, "TestAt", 100.0)):
        store.add_result(run_id, {"test_id": f"t.{klass}", "module": "stock", "klass": klass, "method": "test_x",
                                  "status": "pass", "duration": seconds, "worker": worker})

    assert store.module_durations(pid) == {"stock": 8.0}  # worker 2 is the at_install part, never a worker's job
    assert store.test_durations(pid) == {("stock", "TestPost", "test_x"): 5.0, ("stock", "TestPost2", "test_x"): 3.0}


def test_find_reusable_skips_unfinished_and_other_modes(store, tmp_path):
    pid, _ = new_run(store, tmp_path / "repo", "fast")

    def run(mode, status, key="k1"):
        run_id = store.create_run(pid, mode, {})
        store.update_run(run_id, status=status, inputs_key=key)
        return run_id

    run("fast", "cancelled")
    run("fast", "error")
    run("failed", "failed")
    fast = run("fast", "passed")
    run("fast", "passed", key="other")
    assert store.find_reusable(pid, "k1", before=10_000)["id"] == fast
    full = run("full", "failed")
    current = run("fast", "running")
    assert store.find_reusable(pid, "k1", before=current)["id"] == full
    assert store.find_reusable(pid, "k1", before=fast) is None


def test_reused_results_are_unlabelled_copies(store, tmp_path):
    _, source = new_run(store, tmp_path / "repo", "fast")
    ids = [store.add_result(source, fail_result(message=f"m{i}")) for i in range(3)]
    store.set_labels({i: "changed" for i in ids}, {i: "old" for i in ids})
    target = store.create_run(store.get_run(source)["project_id"], "fast", {})

    assert store.copy_results(source, target) == 3

    copies = store.results(target)
    assert [(r["message"], r["status"], r["label"], r["base_message"]) for r in copies] == [
        ("m0", "fail", None, None), ("m1", "fail", None, None), ("m2", "fail", None, None)]
    assert [r["fingerprint"] for r in copies] == [r["fingerprint"] for r in store.results(source)]


def test_copied_results_keep_the_flaky_label(store, tmp_path):
    _, source = new_run(store, tmp_path / "repo", "fast")
    flaky, mine = store.add_result(source, fail_result(message="tour")), store.add_result(source, fail_result())
    store.set_labels({flaky: "flaky", mine: "new"})
    target = store.create_run(store.get_run(source)["project_id"], "fast", {})

    store.copy_results(source, target)

    assert [r["label"] for r in store.results(target)] == ["flaky", None]  # flaky came from its own retry


def test_traces_fill_the_impact_map(store, tmp_path):
    _, run_id = new_run(store, tmp_path / "repo", "baseline")
    store.add_trace(run_id, "odoo.addons.sale.tests.t.TestA.test_x", [["psae_x/models/sale.py", "SaleOrder.write"],
                                                                     ["psae_x/models/sale.py", "helper"]])
    store.add_trace(run_id, "odoo.addons.sale.tests.t.TestB.test_y", [["psae_x/models/sale.py", "helper"]])
    store.add_trace(run_id, "odoo.addons.sale.tests.t.TestB.test_z", [])

    assert store.impact_tests(run_id, [("psae_x/models/sale.py", "helper"), ("psae_x/models/sale.py", "nope")]) == {
        ("psae_x/models/sale.py", "helper"): {"odoo.addons.sale.tests.t.TestA.test_x",
                                             "odoo.addons.sale.tests.t.TestB.test_y"}}
    assert store.has_impact(run_id) and not store.has_impact(run_id + 1)


def test_impact_rows_are_unique_and_only_the_latest_traced_baseline_keeps_them(store, tmp_path):
    pid, old = new_run(store, tmp_path / "repo", "baseline")
    new = store.create_run(pid, "baseline", {})
    store.add_trace(old, "t1", [["p.py", "f"]])
    store.add_trace(new, "t1", [["p.py", "f"]])
    store.add_trace(new, "t1", [["p.py", "f"]])  # Odoo retried the test

    store.prune_impact(pid, keep=new)

    assert store._query("SELECT run_id, COUNT(*) AS n FROM impact GROUP BY run_id") == [{"run_id": new, "n": 1}]


def test_stored_fingerprints_are_refreshed_with_the_known_projects_roots(tmp_path):
    from odoo_ci import fingerprint

    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(Path("/workspaces/acme"), "acme", "18.0")
    run = store.create_run(pid, "fast", {})
    message = 'bad value in "/workspaces/acme/psae_x/models/a.py"'
    store.add_result(run, {"test_id": "log:odoo.addons.psae_x.models.a", "module": "psae_x", "klass": None,
                           "method": None, "status": "error", "message": message})
    fingerprint.FILESYSTEM_PREFIXES.clear()  # a new daemon process: only the config's paths are known

    reopened = Store(tmp_path / "s.sqlite")

    [r] = reopened.results(run)
    assert r["fingerprint"] == fingerprint.fingerprint('bad value in "a.py"')


def passed(store, run_id, name, queries, *, status="pass", path="t"):
    store.add_result(run_id, {"test_id": f"odoo.addons.m.tests.{path}.C.{name}", "module": "m", "klass": "C",
                              "method": name, "status": status, "queries": queries})


def compared(store, tmp_path, base: dict, head: dict):
    """Runs whose pass results have these counts (name -> queries), the head compared with the base."""
    _, base_run = new_run(store, tmp_path / "repo", "baseline")
    _, head_run = new_run(store, tmp_path / "repo", "fast")
    for name, queries in base.items():
        passed(store, base_run, name, queries)
    for name, queries in head.items():
        passed(store, head_run, name, queries)
    store.set_base_queries(head_run, base_run)
    return base_run, head_run


def test_slower_lists_tests_with_clearly_more_queries_than_the_base_run(store, tmp_path):
    _, head = compared(store, tmp_path, {"t1": 200, "t2": 200, "t3": 100, "t4": 300, "t5": 100},
                       {"t1": 220, "t2": 219, "t3": 119, "t4": 329, "t5": 300})

    assert [s["method"] for s in store.slower(head)] == ["t5", "t1"]  # +20 at ×1.1 counts; +19 or ×1.097 do not
    assert store.get_run(head)["slower"][0] == {"test_id": "odoo.addons.m.tests.t.C.t5", "module": "m", "klass": "C",
                                                "method": "t5", "queries": 300, "base_queries": 100}


def test_slower_is_none_when_the_base_run_has_no_counts(store, tmp_path):
    _, head = compared(store, tmp_path, {"t1": None}, {"t1": 500})
    assert store.slower(head) is None and store.get_run(head)["slower"] is None

    _, head = compared(store, tmp_path, {"t1": 100}, {"t1": 101})
    assert store.slower(head) == []


def test_failing_tests_are_never_compared(store, tmp_path):
    _, base = new_run(store, tmp_path / "repo", "baseline")
    _, head = new_run(store, tmp_path / "repo", "fast")
    passed(store, base, "t1", 10, status="fail")
    passed(store, head, "t1", 500)
    passed(store, base, "t2", 10)
    passed(store, head, "t2", 500, status="fail")
    store.set_base_queries(head, base)
    assert store.slower(head) is None


def test_same_class_name_in_two_files_compares_by_test_id(store, tmp_path):
    _, base = new_run(store, tmp_path / "repo", "baseline")
    _, head = new_run(store, tmp_path / "repo", "fast")
    for run_id in (base, head):
        passed(store, run_id, "test_x", 100, path="f1")
        passed(store, run_id, "test_x", 500, path="f2")
    store.set_base_queries(head, base)
    assert store.slower(head) == []


def test_reused_results_keep_counts_but_not_base_counts(store, tmp_path):
    _, head = compared(store, tmp_path, {"t1": 100}, {"t1": 300})
    other = store.create_run(store.get_run(head)["project_id"], "fast", {})
    store.copy_results(head, other)
    copy = store.results(other)[0]
    assert (copy["queries"], copy["base_queries"]) == (300, None)


def test_base_counts_are_looked_up_by_index(store, tmp_path):
    """set_base_queries looks up each test in the base run: without an index on (run_id, test_id) that is
    a scan of the base run per test (a second or more per run on a real baseline)."""
    plan = store._query("EXPLAIN QUERY PLAN SELECT b.queries FROM results b WHERE b.run_id = 1 "
                        "AND b.status = 'pass' AND b.test_id = 'x' AND b.queries IS NOT NULL LIMIT 1")
    assert any("results_by_test" in row["detail"] for row in plan), plan


def test_a_baseline_the_user_asked_for_is_taken_before_background_baselines(store, tmp_path):
    pid, background = new_run(store, tmp_path / "repo", "baseline", {"background": True})
    manual = store.create_run(pid, "baseline", {})  # `odoo-ci baseline run`

    assert store.next_queued(FOREGROUND) == manual and store.next_queued(BACKGROUND) == background
    assert store.queue_info(background)["ahead"] == 0 and store.queue_info(manual)["ahead"] == 0  # two lanes


def test_next_queued_per_lane_puts_basechecks_first(store, tmp_path):
    pid, background = new_run(store, tmp_path / "repo", "baseline", {"background": True})
    fast = store.create_run(pid, "fast", {})
    manual = store.create_run(pid, "baseline", {})  # `odoo-ci baseline run`: the user's, foreground
    check = store.create_run(pid, "basecheck", {"from_run": fast})

    assert store.next_queued(lane="foreground") == check  # short, and labels a run the user has
    store.update_run(check, status="passed")
    assert store.next_queued(lane="foreground") == fast
    store.update_run(fast, status="passed")
    assert store.next_queued(lane="foreground") == manual
    assert store.next_queued(lane="background") == background
    store.update_run(background, status="running")
    assert store.next_queued(lane="background") is None


def test_queue_info_counts_only_the_same_lane(store, tmp_path):
    root = tmp_path / "repo"
    pid, running = new_run(store, root)
    store.update_run(running, status="running")
    first_bg = store.create_run(pid, "baseline", {"background": True})
    second_bg = store.create_run(pid, "baseline", {"background": True})
    fast = store.create_run(pid, "fast", {})

    assert store.queue_info(first_bg) == {"ahead": 0, "running": None, "lane": "background", "held": None}
    assert store.queue_info(second_bg)["ahead"] == 1
    assert store.queue_info(fast) == {"ahead": 0, "running": running, "lane": "foreground", "held": None}
    store.update_run(first_bg, status="running")
    assert store.queue_info(second_bg) == {"ahead": 0, "running": first_bg, "lane": "background", "held": None}
    assert store.get_run(fast)["lane"] == "foreground" and store.get_run(first_bg)["lane"] == "background"


def test_held_is_stored_and_listed(store, tmp_path):
    pid, background = new_run(store, tmp_path / "repo", "baseline", {"background": True})
    fast = store.create_run(pid, "fast", {})

    store.set_held_queued("background", "memory")

    assert store.get_run(background)["held"] == "memory"
    assert store.get_run(background)["queue"]["held"] == "memory"
    assert store.get_run(fast)["held"] is None
    store.set_held_queued("background", None)
    assert store.get_run(background)["held"] is None
    store.update_run(background, held="foreground_busy")
    assert store.get_run(background)["held"] == "foreground_busy"


def test_foreground_last_active_while_a_long_run_runs(store, tmp_path):
    now = time.time()
    assert store.foreground_last_active(now) is None
    pid, background = new_run(store, tmp_path / "repo", "baseline", {"background": True})
    store.update_run(background, status="passed", finished_at=now + 500)
    assert store.foreground_last_active(now) is None  # background runs are not the user's activity
    fast = store.create_run(pid, "fast", {})
    store._exec("UPDATE runs SET created_at = ? WHERE id = ?", (now - 3600, fast))
    store.update_run(fast, status="running")
    assert store.foreground_last_active(now) == now  # running for an hour: busy, not idle since its start
    store.update_run(fast, status="passed", finished_at=now - 60)
    assert store.foreground_last_active(now) == now - 60


def test_lane_counts_and_running_background_baseline(store, tmp_path):
    pid, background = new_run(store, tmp_path / "repo", "baseline", {"background": True})
    other_pid, _ = new_run(store, tmp_path / "other", "baseline", {"background": True})
    fast = store.create_run(pid, "fast", {})
    store.create_run(pid, "full", {})
    store.update_run(fast, status="running")

    assert store.lane_counts() == {"foreground": {"running": fast, "queued": 1},
                                   "background": {"running": None, "queued": 2}}
    assert store.running_background_baseline(pid) is None
    store.update_run(background, status="running")
    assert store.running_background_baseline(pid)["id"] == background
    assert store.running_background_baseline(other_pid) is None
    manual = store.create_run(pid, "baseline", {})
    store.update_run(manual, status="running")
    assert store.running_background_baseline(pid)["id"] == background  # a manual one is not background
