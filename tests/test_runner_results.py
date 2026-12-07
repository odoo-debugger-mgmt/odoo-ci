import threading

import pytest

from odoo_ci.fingerprint import fingerprint
from odoo_ci.runner import (WarningCollector, head_results, log_error_result, result_from_event, stray_results,
                            stray_traceback_results)
from odoo_ci.worker import stray_tracebacks


def test_log_errors_carry_the_fingerprint_of_their_message(tmp_path):
    event = {"event": "log_error", "logger": "odoo.addons.m.models.x", "level": "ERROR",
             "message": "boom at 0x7f00", "traceback": "Traceback ...\nValueError: boom", "test": None}

    r = log_error_result(event, 0, tmp_path / "w.log")

    assert r["fingerprint"] == fingerprint("boom at 0x7f00", "Traceback ...\nValueError: boom")
    assert r["test_id"] == "log:odoo.addons.m.models.x" and r["module"] == "m"


def test_stray_tracebacks_become_one_error_per_distinct_traceback(tmp_path):
    out = tmp_path / "worker-1.out"
    tb = 'Traceback (most recent call last):\n  File "/x/{n}.py", line {n}, in f\nRuntimeError: boom\n'
    out.write_text(tb.format(n=1) + tb.format(n=2)
                   + 'Traceback (most recent call last):\n  File "/y.py", line 1, in g\nKeyError: k\n')

    got = stray_traceback_results(out, 1)

    assert [(r["test_id"], r["status"], r["message"], r["worker"]) for r in got] == [
        ("stderr", "error", "RuntimeError: boom (printed 2 times)", 1),
        ("stderr", "error", "KeyError: k", 1)]
    assert got[0]["module"] is None and got[0]["logfile"] == str(out)
    assert got[0]["fingerprint"] != got[1]["fingerprint"]
    assert stray_traceback_results(tmp_path / "missing.out", 0) == []


def test_log_errors_keep_the_level_they_were_logged_at(tmp_path):
    event = {"event": "log_error", "logger": "odoo.addons.mail.models.mail_render_mixin",
             "level": "INFO", "message": "Failed to render template: x",
             "traceback": "Traceback ...\nValueError: boom", "test": None}

    assert log_error_result(event, 0, tmp_path / "w.log")["level"] == "INFO"


def test_the_line_before_a_stray_traceback_is_kept_out_of_its_message_and_fingerprint(tmp_path):
    tb = 'Traceback (most recent call last):\n  File "/t.py", line 1, in run\nRuntimeError: boom\n'
    a, b = tmp_path / "a.out", tmp_path / "b.out"
    a.write_text("Exception in thread Thread-1 (_run):\n" + tb)
    b.write_text("Exception in thread Thread-7 (_run):\n" + tb)

    [ra], [rb] = stray_traceback_results(a, 0), stray_traceback_results(b, 0)

    assert ra["traceback"].startswith("Exception in thread Thread-1 (_run):\nTraceback")
    assert ra["message"] == "RuntimeError: boom" and ra["fingerprint"] == rb["fingerprint"]


def warning_event(message, logger="odoo.fields", test=None, traceback=None):
    return {"event": "log_warning", "logger": logger, "level": "WARNING", "message": message,
            "traceback": traceback, "test": test}


def test_a_warning_logged_again_is_counted_not_repeated(tmp_path):
    found = WarningCollector()
    found.add(warning_event("Field a.b: unknown parameter 'tracking'"), 0, tmp_path / "worker-0.log")
    found.add(warning_event("Field a.b: unknown parameter 'tracking'"), 1, tmp_path / "worker-1.log")
    found.add(warning_event("Field a.c: unknown parameter 'stored'"), None, tmp_path / "prepare.log")
    found.add(warning_event("Field a.b: unknown parameter 'tracking'", logger="odoo.other"), 0,
              tmp_path / "worker-0.log")

    got = found.results()
    assert [(r["test_id"], r["message"], r["occurrences"], r["worker"]) for r in got] == [
        ("log:odoo.fields", "Field a.b: unknown parameter 'tracking'", 2, 0),
        ("log:odoo.fields", "Field a.c: unknown parameter 'stored'", 1, None),
        ("log:odoo.other", "Field a.b: unknown parameter 'tracking'", 1, 0)]
    assert {(r["status"], r["level"]) for r in got} == {("warn", "WARNING")}
    assert got[0]["fingerprint"] == fingerprint("Field a.b: unknown parameter 'tracking'", None)
    assert got[1]["logfile"] == str(tmp_path / "prepare.log")


def test_a_warning_names_the_test_it_was_first_logged_in(tmp_path):
    found = WarningCollector()
    found.add(warning_event("Warning Creating a new warehouse", logger="odoo.tests.form.onchange",
                            test="odoo.addons.psae_x.tests.test_wh.TestWh.test_create"), 0, tmp_path / "w.log")
    found.add(warning_event("Warning Creating a new warehouse", logger="odoo.tests.form.onchange",
                            test="odoo.addons.psae_x.tests.test_wh.TestWh.test_other"), 1, tmp_path / "w.log")

    [r] = found.results()
    assert (r["module"], r["klass"], r["method"], r["occurrences"]) == ("psae_x", "TestWh", "test_create", 2)


def test_a_warning_logged_thousands_of_times_is_one_result(tmp_path):
    found = WarningCollector()
    for i in range(14209):
        found.add(warning_event("[Owl] Unhandled error. Destroying the root component",
                                logger="odoo.addons.web.tests.test_js.WebSuite.browser"), i % 4,
                  tmp_path / "w.log")

    [r] = found.results()
    assert r["occurrences"] == 14209 and r["worker"] == 0


def test_a_warning_has_the_same_fingerprint_in_the_working_tree_and_the_base_export(tmp_path):
    branch, base = WarningCollector(), WarningCollector()
    branch.add(warning_event("/home/me/Dev/custom/psae-x/psae_x/models/a.py:12: DeprecationWarning: x",
                             logger="py.warnings"), 0, tmp_path / "w.log")
    base.add(warning_event("/home/me/.local/share/odoo-ci/trees/7f3a/psae_x/models/a.py:12: "
                           "DeprecationWarning: x", logger="py.warnings"), 0, tmp_path / "w.log")

    assert branch.results()[0]["fingerprint"] == base.results()[0]["fingerprint"]


def test_stray_results_from_blocks_match_the_file_reader(tmp_path):
    out = tmp_path / "template.out"
    tb = 'Traceback (most recent call last):\n  File "/x.py", line 1, in f\nRuntimeError: boom\n'
    out.write_text(tb + tb + 'Traceback (most recent call last):\n  File "/y.py", line 1, in g\nKeyError: k\n')

    assert stray_results(stray_tracebacks(out), None, out) == stray_traceback_results(out, None)


def test_head_template_events_become_results(tmp_path):
    log = tmp_path / "template.log"
    events = {"events": [{"event": "log_error", "logger": "odoo.addons.m.models", "level": "ERROR",
                          "message": "boom", "traceback": None, "test": None},
                         {"event": "log_warning", "logger": "odoo.fields", "level": "WARNING",
                          "message": "Field a.b: unknown parameter", "traceback": None, "test": None}],
              "strays": ["Traceback (most recent call last):\n  File \"/y.py\", line 1, in g\nKeyError: k"],
              "log": str(log)}
    found = WarningCollector()

    got = head_results(events, found)

    assert [(r["test_id"], r["message"], r["worker"]) for r in got] == [
        ("log:odoo.addons.m.models", "boom", None), ("stderr", "KeyError: k", None)]
    assert got[0]["logfile"] == str(log) and got[1]["logfile"] == str(tmp_path / "template.out")
    assert [(r["test_id"], r["message"]) for r in found.results()] == [("log:odoo.fields", "Field a.b: unknown parameter")]


def test_results_the_head_install_already_reported_are_dropped():
    from odoo_ci.runner import without_known

    head = [{"test_id": "log:odoo.sql_db", "fingerprint": "f1"}, {"test_id": "stderr", "fingerprint": "f2"}]
    again = [{"test_id": "log:odoo.sql_db", "fingerprint": "f1", "worker": 2},
             {"test_id": "log:odoo.sql_db", "fingerprint": "f3", "worker": 2},
             {"test_id": "stderr", "fingerprint": "f2", "worker": 2}]

    assert without_known(again, head) == [again[1]]
    assert without_known(again, []) == again


def key_args(**overrides):
    args = dict(mode="fast", tree_key="t1", base_sha="b1", snapshot={"odoo": "o1"}, specs=["/a", "/b"],
                exclude=("-/x:Y",), python="/v/python", demo=None, packages={"websocket-client": "1.8.0"},
                chrome=True)
    args.update(overrides)
    return args


def test_inputs_key_follows_every_input():
    from odoo_ci.runner import inputs_key

    key = inputs_key(**key_args())
    assert key == inputs_key(**key_args(specs=["/b", "/a"]))
    assert key == inputs_key(**key_args(mode="changed"))  # same database preparation as fast
    for change in (dict(mode="full"), dict(tree_key="t2"), dict(base_sha="b2"), dict(snapshot={"odoo": "o2"}),
                   dict(specs=["/a"]), dict(exclude=()), dict(python="/w/python"), dict(demo=False),
                   dict(mode="tags"), dict(packages={}), dict(packages={"websocket-client": "1.9.0"}),
                   dict(chrome=False)):
        assert inputs_key(**key_args(**change)) != key, change
    assert len(key) == 16


def test_screenshots_of_a_reused_result_come_from_the_run_that_took_them(tmp_path):
    from odoo_ci.runner import screenshots_for
    from tests.helpers import make_config

    cfg = make_config(tmp_path / "data")
    shots = cfg.data_dir / "runs" / "3" / "screenshots" / "x"
    shots.mkdir(parents=True)
    (shots / "test_tour_failure.png").write_bytes(b"png")
    reused = {"run_id": 9, "method": "test_tour", "logfile": str(cfg.data_dir / "runs" / "3" / "worker-0.log")}

    assert screenshots_for(cfg, reused) == [str(shots / "test_tour_failure.png")]
    assert screenshots_for(cfg, {**reused, "logfile": None}) == []


def browser_index():
    from odoo_ci.index import ModuleIndex
    from odoo_ci.index import TestClass as IndexedClass
    return {"web": ModuleIndex("web", (), (IndexedClass("web", "TestTours", True, True, True, ()),
                                           IndexedClass("web", "TestPlain", True, True, False, ())))}


def failed(rid, klass, method="test_a", worker=0, test_id=None, status="fail"):
    return {"id": rid, "test_id": test_id or f"odoo.addons.web.tests.t.{klass}.{method}", "module": "web",
            "klass": klass, "method": method, "status": status, "worker": worker}


def test_retry_candidates():
    from odoo_ci.runner import retry_candidates

    results = [failed(1, "TestTours"), failed(2, "TestPlain"), failed(3, "TestTours", "test_b", worker=2),
               failed(4, "TestTours", test_id="log:odoo.addons.web"), failed(5, "TestTours", "test_c", status="error")]

    assert retry_candidates(results, browser_index(), workers=2) == ["/web:TestTours.test_a", "/web:TestTours.test_c"]
    many = [failed(i, "TestTours", f"test_{i}") for i in range(11)]
    assert retry_candidates(many, browser_index(), workers=2) == []  # a shared cause, not flakiness


def test_retry_labels_only_tests_that_pass_again():
    from odoo_ci.runner import flaky_ids

    results = [failed(1, "TestTours"), failed(2, "TestTours", "test_b"),
               failed(3, "TestTours", test_id="log:odoo.addons.web"),  # logged during test_a
               failed(4, "TestTours", "test_b", test_id="log:odoo.addons.web")]
    retried = {"web:TestTours.test_a": "pass", "web:TestTours.test_b": "fail"}

    assert flaky_ids(results, retried) == [1, 3]


def test_a_retry_that_logs_an_error_is_not_a_pass():
    from odoo_ci.runner import retry_statuses

    test = "odoo.addons.web.tests.t.TestTours.test_a"
    events = [{"event": "result", "test": test, "module": "web", "klass": "TestTours", "method": "test_a",
               "status": "pass"},
              {"event": "result", "test": "odoo.addons.web.tests.t.TestTours.test_b", "module": "web",
               "klass": "TestTours", "method": "test_b", "status": "pass"},
              {"event": "log_error", "logger": "odoo.addons.web", "level": "ERROR", "message": "boom", "test": test}]

    assert retry_statuses(events) == {"web:TestTours.test_a": "error", "web:TestTours.test_b": "pass"}


def test_an_install_failure_shows_the_last_error_not_an_info_traceback():
    from odoo_ci.runner import install_traceback

    errors = [{"level": "ERROR", "traceback": "TB error"}, {"level": "INFO", "traceback": "TB info"}]
    assert install_traceback(errors) == "TB error"
    assert install_traceback(errors[1:]) == "TB info"  # better than nothing
    assert install_traceback([]) is None


def test_reuse_copies_results_and_says_so_but_not_another_runs_selection(tmp_path):
    from odoo_ci.runner import Runner
    from odoo_ci.store import Store

    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    source = store.create_run(pid, "fast", {})
    store.update_run(source, status="failed", workers=3, selection={"specs": ["/a"], "reasons": {}})
    store.add_result(source, {"test_id": "t", "module": "a", "klass": "C", "method": "test_x", "status": "fail"})
    target = store.create_run(pid, "module", {})
    runner = Runner.__new__(Runner)
    runner.store = store

    status = runner._reuse(target, store.get_run(source))

    run = store.get_run(target)
    assert status == "failed" and run["reused_from"] == source and run["workers"] == 3
    assert run["selection"] is None  # a module run selects nothing: a fast run's reasons would mislead
    assert [r["test_id"] for r in store.results(target)] == ["t"]
    assert any(f"reused from run {source}" in w for w in run["warnings"])


def test_an_install_failure_prefers_a_record_with_a_traceback():
    from odoo_ci.runner import install_traceback

    errors = [{"level": "ERROR", "traceback": "TB registry"}, {"level": "ERROR", "traceback": None},
              {"level": "INFO", "traceback": "TB info"}]
    assert install_traceback(errors) == "TB registry"


def test_an_install_failure_never_shows_an_info_traceback_over_an_error():
    from odoo_ci.runner import install_traceback
    assert install_traceback([{"level": "INFO", "traceback": "TB info"}, {"level": "ERROR", "traceback": None}]) is None


def test_stray_results_name_the_test_the_traceback_happened_in(tmp_path):
    tb = "Exception in thread cron0:\nTraceback (most recent call last):\n  File \"/b.py\", line 2, in g\nValueError: 2"
    test = "odoo.addons.acme.tests.test_x.TestX.test_y"

    [r] = stray_results([(tb, test), (tb, "odoo.addons.acme.tests.test_x.TestX.test_z")], 3, tmp_path / "w.out")

    # which test was running is timing: it is said, never part of the result's identity (labels, reruns)
    assert (r["test_id"], r["module"], r["klass"], r["method"]) == ("stderr", None, None, None)
    assert r["message"] == "ValueError: 2 (during acme:TestX.test_y) (printed 2 times)"
    assert r["fingerprint"] == stray_results([tb], 3, tmp_path / "w.out")[0]["fingerprint"]


def test_every_distinct_warning_is_kept_whatever_the_order(tmp_path):
    # labels compare warnings with the base branch's one by one: none may be folded away
    found = WarningCollector()
    for n in range(40):
        found.add(warning_event(f"Field a.f{n}: unknown parameter"), 0, tmp_path / "w.log")
    assert len(found.results()) == 40


def test_a_reused_run_keeps_the_sources_warnings(tmp_path):
    from odoo_ci.runner import Runner
    from odoo_ci.store import Store

    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    source = store.create_run(pid, "fast", {})
    store.add_warning(source, "no module changed compared to the base branch; nothing to run")
    store.add_warning(source, "results reused from run 1 (same tree, sources, base commit and tests; …)")
    store.update_run(source, status="passed", workers=2)
    run = store.create_run(pid, "fast", {})

    Runner(None, store, None, None, None)._reuse(run, store.get_run(source))

    warnings = store.get_run(run)["warnings"]
    assert "no module changed compared to the base branch; nothing to run" in warnings
    assert [w for w in warnings if w.startswith("results reused from run")] == [
        f"results reused from run {source} (same tree, sources, base commit and tests; odoo-ci run --no-reuse "
        "to run again)"]


def test_a_rerun_of_a_rerun_of_a_full_run_is_still_a_full_rerun(tmp_path):
    from odoo_ci.runner import root_mode
    from odoo_ci.store import Store

    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    full = store.create_run(pid, "full", {})
    first = store.create_run(pid, "failed", {"from_run": full})
    second = store.create_run(pid, "failed", {"from_run": first})
    fast = store.create_run(pid, "fast", {})
    assert root_mode(store, store.get_run(second)) == "full"
    assert root_mode(store, store.get_run(store.create_run(pid, "failed", {"from_run": fast}))) == "fast"


def test_a_reused_run_does_not_repeat_its_own_warnings(tmp_path):
    from odoo_ci.runner import Runner
    from odoo_ci.store import Store

    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    source = store.create_run(pid, "fast", {})
    for warning in ("venv lacks x", "could not check the failures on the base branch (run 3 ended in error); …"):
        store.add_warning(source, warning)
    store.update_run(source, status="failed", workers=1)
    run = store.create_run(pid, "fast", {})
    store.add_warning(run, "venv lacks x")  # the run logged it before finding the source

    Runner(None, store, None, None, None)._reuse(run, store.get_run(source))

    warnings = store.get_run(run)["warnings"]
    assert warnings.count("venv lacks x") == 1 and not any(w.startswith("could not check") for w in warnings)


def test_result_events_keep_their_query_count_except_in_the_at_install_part(tmp_path):
    event = {"event": "result", "test": "odoo.addons.m.tests.t.C.test_a", "module": "m", "klass": "C",
             "method": "test_a", "status": "pass", "duration": 0.1, "queries": 42}
    assert result_from_event(event, 0, tmp_path / "w.log")["queries"] == 42
    assert result_from_event(event, 1, tmp_path / "w.log", queries=False)["queries"] is None


def test_run_databases_carry_the_data_dir_tag(tmp_path):
    """Run databases are named after the data dir, so that another odoo-ci on the same
    PostgreSQL (whose run ids also start at 1) never shares or drops them."""
    from odoo_ci.pgdb import namespace
    from odoo_ci.runner import Runner
    from tests.helpers import make_config

    runner = Runner(make_config(tmp_path / "data"), None, None, None, None)
    assert runner.run_db(7) == f"odooci_run_{namespace(tmp_path / 'data')}_7"


def lane_runner(tmp_path, monkeypatch, failing: int = 1):
    """A Runner whose Odoo processes and databases are faked: each worker fails `failing` browser tests."""
    import threading
    from pathlib import Path
    from types import SimpleNamespace

    from odoo_ci import runner as runner_module
    from odoo_ci.config import PostgresConfig
    from odoo_ci.odoo_cmd import OdooEnv
    from odoo_ci.runner import Runner
    from odoo_ci.store import Store
    from odoo_ci.worker import WorkerResult
    from tests.helpers import make_config

    calls = []

    def fake_run_odoo(env, args, events, *, on_event, cancel, timeout, stdout, extra_env=None, **kwargs):
        calls.append({"args": args, "timeout": timeout, **kwargs})
        if "--test-tags" in args and "-i" not in args and events.name.startswith("worker-"):
            worker = int(events.name.split("-")[1].split(".")[0])
            for n in range(failing):
                test = f"odoo.addons.web.tests.t.TestTours.test_{worker}_{n}"
                on_event({"event": "result", "test": test, "module": "web", "klass": "TestTours",
                          "method": f"test_{worker}_{n}", "status": "fail", "message": "tour timed out"})
        return WorkerResult(returncode=1)

    monkeypatch.setattr(runner_module, "run_odoo", fake_run_odoo)
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    run_id = store.create_run(pid, "baseline", {"background": True})
    clones = []
    pg = SimpleNamespace(clone=lambda a, b, **kw: clones.append((b, kw)), set_base_url_port=lambda db, port: None,
                         drop=lambda db: None)
    runner = Runner(make_config(tmp_path / "data", workers=5, background_workers=2, http_port_base=18069,
                                run_timeout=100), store, None, None, pg)
    env = OdooEnv(python=Path("/py"), odoo_src=Path("/odoo"), addons_path=[Path("/a")], data_dir=tmp_path / "o",
                  pg=PostgresConfig(), version="18.0", demo=None)
    return SimpleNamespace(runner=runner, store=store, run_id=run_id, env=env, calls=calls, clones=clones,
                           cancel=threading.Event(), rdir=tmp_path / "run")


def ports_of(calls):
    return [int(c["args"][c["args"].index("--http-port") + 1]) for c in calls if "--http-port" in c["args"]]


def test_a_background_run_uses_its_lanes_ports_and_holds(tmp_path, monkeypatch):
    import dataclasses

    from odoo_ci.lanes import make_lanes
    from odoo_ci.runner import AtInstall, WarningCollector

    t = lane_runner(tmp_path, monkeypatch)
    holds = []
    lane = dataclasses.replace(make_lanes(t.runner.cfg)["background"],
                               hold=lambda run_id, cancel, step: holds.append((run_id, step)))

    status = t.runner._run_tests(t.run_id, t.env, "odooci_run_x", [["/web"], ["/base"]], t.rdir, t.cancel, [],
                                 at_install=AtInstall(["web"], None), found=WarningCollector(),
                                 test_index=lambda modules: browser_index(), lane=lane)

    assert status == "failed"
    assert sorted(ports_of(t.calls)) == [18076, 18077, 18078, 18079]  # workers, at_install part, retry
    assert all(c["timeout"] == 400 for c in t.calls)  # run_timeout × 4
    assert all(c["low_priority"] for c in t.calls)
    # one start gate for the step's three processes (two workers, the at_install part: spec Q2 sizes the 6 GB
    # gate for such a step), so that they do not all pass on one reading; then the retry and its process
    assert holds == [(t.run_id, "process"), (t.run_id, "retry"), (t.run_id, "process")]
    assert len(t.clones) == 3 and all(kw == {"low_priority": True} for _, kw in t.clones)  # workers, retry: niced cp


def test_a_contended_run_retries_more_than_max_retried(tmp_path, monkeypatch):
    import dataclasses

    from odoo_ci.lanes import make_lanes
    from odoo_ci.runner import MAX_RETRIED, WarningCollector

    t = lane_runner(tmp_path, monkeypatch, failing=MAX_RETRIED)
    background = make_lanes(t.runner.cfg)["background"]
    args = {"found": WarningCollector(), "test_index": lambda modules: browser_index()}

    t.runner._run_tests(t.run_id, t.env, "odooci_run_x", [["/web"], ["/base"]], t.rdir, t.cancel, [],
                        lane=dataclasses.replace(background, contended=lambda run_id: True), **args)
    assert len(ports_of(t.calls)) == 3  # 20 failed tours under CPU contention: retried anyway

    t.calls.clear()
    t.runner._run_tests(t.run_id, t.env, "odooci_run_x", [["/web"], ["/base"]], t.rdir, t.cancel, [],
                        lane=background, **args)
    assert len(ports_of(t.calls)) == 2  # not contended: more than MAX_RETRIED points to a shared cause



class PinRecorder:
    """Sources and templates that record what a run pins and unpins."""

    def __init__(self):
        self.pinned, self.unpinned = [], []

    def unpin(self, what):
        self.unpinned.extend(what if isinstance(what, list) else [what])


@pytest.mark.parametrize("ending", ["passed", "cancelled", "error", "crash"])
def test_a_run_releases_its_pins_however_it_ends(tmp_path, ending):
    from pathlib import Path

    from odoo_ci.errors import RunCancelled, SourceError
    from odoo_ci.runner import Runner
    from odoo_ci.store import Store
    from tests.helpers import make_config

    store = Store(tmp_path / "s.sqlite")
    run_id = store.create_run(store.upsert_project(tmp_path / "repo", "repo", "18.0"), "fast", {})
    sources, templates = PinRecorder(), PinRecorder()
    runner = Runner(make_config(tmp_path / "data"), store, sources, templates, None)

    def body(run, cancel, dbs, lane, pins):
        pins.add_paths([Path("/src/odoo@1"), Path("/trees/repo@1")])
        pins.set_template("odooci_tpl_x")
        if ending == "cancelled":
            raise RunCancelled()
        if ending == "error":
            raise SourceError("no")
        if ending == "crash":
            raise KeyError("boom")
        return "passed"

    runner._execute = body
    runner.execute(run_id, threading.Event())

    assert sorted(sources.unpinned) == [Path("/src/odoo@1"), Path("/trees/repo@1")]
    assert templates.unpinned == ["odooci_tpl_x"]


def test_a_run_unpins_its_template_once_it_is_cloned(tmp_path):
    from odoo_ci.runner import RunPins

    templates = PinRecorder()
    pins = RunPins(PinRecorder(), templates)
    pins.set_template("odooci_tpl_x")

    pins.release_template()
    pins.release()

    assert templates.unpinned == ["odooci_tpl_x"]
