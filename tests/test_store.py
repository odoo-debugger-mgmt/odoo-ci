import time

import pytest

from odoo_ci.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "s.sqlite")


def new_run(store, root, mode="full"):
    pid = store.upsert_project(root, root.name, "18.0")
    return pid, store.create_run(pid, mode, {"repo": str(root), "mode": mode})


def fail_result(test_id="odoo.addons.m.tests.t.C.test_b", **extra):
    r = {"test_id": test_id, "module": "m", "klass": "C", "method": "test_b", "status": "fail",
         "duration": 2.0, "message": "boom", "traceback": "TB", "log_tail": "LOG", "worker": 0,
         "logfile": "/w.log"}
    r.update(extra)
    return r


def test_run_lifecycle_counts_and_decoding(store, tmp_path):
    pid, rid = new_run(store, tmp_path / "repo")
    assert store.upsert_project(tmp_path / "repo", "repo", "18.0") == pid
    assert store.next_queued() == rid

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
    assert store.next_queued() is None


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
