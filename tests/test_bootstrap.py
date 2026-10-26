import json
import logging
import sys
import threading
import types
import unittest
import unittest.case
import unittest.suite

import pytest

from odoo_ci import bootstrap


class FakeResult:
    """Mimics the hook points of odoo.tests.result.OdooTestResult."""

    def __init__(self):
        self.calls = []

    def startTest(self, test):
        self.calls.append("start")

    def stopTest(self, test):
        self.calls.append("stop")

    def addError(self, test, err):
        self.calls.append("error")

    def addFailure(self, test, err):
        self.calls.append("failure")

    def addSkip(self, test, reason):
        self.calls.append("skip")

    def addSubTest(self, test, subtest, err):
        if err is not None:
            if issubclass(err[0], test.failureException):
                self.addFailure(subtest, err)
            else:
                self.addError(subtest, err)


class Sample(unittest.TestCase):
    __test__ = False  # a specimen for the hooks, not a test to collect

    def test_a(self):
        pass

    def test_b(self):
        pass


Sample.__module__ = "odoo.addons.acme.tests.test_sample"
A_ID = "odoo.addons.acme.tests.test_sample.Sample.test_a"


def exc_info(error):
    try:
        raise error
    except Exception:
        return sys.exc_info()


@pytest.fixture
def harness(tmp_path):
    path = tmp_path / "events.ndjson"
    emitter = bootstrap.Emitter(str(path))
    result_cls = type("Result", (FakeResult,), {})  # fresh class: patches never leak between tests
    bootstrap.install_hooks(result_cls, emitter)
    bootstrap.CURRENT[0] = None

    def events():
        return [json.loads(line) for line in path.read_text().splitlines()]

    return result_cls(), emitter, events


def test_parse_test_id():
    assert bootstrap.parse_test_id(A_ID) == {"module": "acme", "klass": "Sample", "method": "test_a"}
    assert bootstrap.parse_test_id("setUpClass (odoo.addons.acme.tests.test_sample.Sample)") == {
        "module": "acme", "klass": "Sample", "method": "setUpClass"}
    assert bootstrap.parse_test_id("weird") == {"module": None, "klass": None, "method": None}


def test_pass_and_fail_are_reported_when_the_test_stops(harness):
    result, _, events = harness
    a, b = Sample("test_a"), Sample("test_b")
    result.startTest(a)
    result.stopTest(a)
    result.startTest(b)
    result.addFailure(b, exc_info(AssertionError("nope")))
    result.stopTest(b)

    evs = [e for e in events() if e["event"] == "result"]
    assert [(e["method"], e["status"]) for e in evs] == [("test_a", "pass"), ("test_b", "fail")]
    assert evs[1]["message"] == "AssertionError: nope" and "AssertionError" in evs[1]["traceback"]
    assert evs[0]["module"] == "acme" and evs[0]["duration"] >= 0
    assert result.calls == ["start", "stop", "start", "failure", "stop"]  # originals still run


def test_subtest_failures_collapse_into_the_parent_test(harness):
    result, _, events = harness
    a = Sample("test_a")
    result.startTest(a)
    result.addSubTest(a, unittest.case._SubTest(a, "first", {"i": 1}), exc_info(AssertionError("x")))
    result.addSubTest(a, unittest.case._SubTest(a, "second", {"i": 2}), exc_info(ValueError("y")))
    result.stopTest(a)

    [ev] = [e for e in events() if e["event"] == "result"]
    assert ev["test"] == A_ID and ev["status"] == "error"
    assert "AssertionError" in ev["traceback"] and "ValueError" in ev["traceback"]


def test_class_setup_error_without_start_is_reported_immediately(harness):
    result, _, events = harness
    holder = unittest.suite._ErrorHolder("setUpClass (odoo.addons.acme.tests.test_sample.Sample)")
    result.addError(holder, exc_info(RuntimeError("boom")))

    [ev] = events()
    assert ev["event"] == "result" and ev["status"] == "error"
    assert (ev["module"], ev["klass"], ev["method"]) == ("acme", "Sample", "setUpClass")
    assert "RuntimeError: boom" in ev["message"]


def test_skip_keeps_the_reason(harness):
    result, _, events = harness
    a = Sample("test_a")
    result.startTest(a)
    result.addSkip(a, "why not")
    result.stopTest(a)
    [ev] = [e for e in events() if e["event"] == "result"]
    assert ev["status"] == "skip" and ev["message"] == "why not"


def test_error_log_handler_reports_stray_errors_only(harness):
    result, emitter, events = harness
    logger = logging.getLogger("odoo.addons.acme.models.thing")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    handler = bootstrap.ErrorLogHandler(emitter)
    logger.addHandler(handler)
    try:
        a = Sample("test_a")
        result.startTest(a)
        logger.warning("just a warning")
        logger.error("stray %s", "error")
        logger.error("%s: %s\n%s", "FAIL", "desc", "tb")  # Odoo's own failure report
        logger.error("%s when loading database %r", "1 failed", "db")  # Odoo's summary
        logger.error("Module %s: %d failures, %d errors of %d tests", "acme", 1, 0, 3)  # at_install summaries
        logger.error('At least one test failed when loading the modules.')
        try:
            raise KeyError("k")
        except KeyError:
            logger.exception("with traceback")
        result.stopTest(a)
    finally:
        logger.removeHandler(handler)

    logs = [e for e in events() if e["event"] == "log_error"]
    assert [e["message"] for e in logs] == ["stray error", "with traceback"]
    assert logs[0]["logger"] == "odoo.addons.acme.models.thing" and logs[0]["test"] == A_ID
    assert logs[0]["traceback"] is None and "KeyError" in logs[1]["traceback"]


def test_errors_fed_to_another_result_instance_are_ignored(harness):
    # Odoo's own metatests (base TestRunnerLogging*) build a throwaway OdooTestResult and
    # feed it deliberate errors while the real test runs: they must not fail the real test.
    result, _, events = harness
    fake_result = type(result)()
    a = Sample("test_a")
    result.startTest(a)
    fake_result.addError(a, exc_info(RuntimeError("deliberate, for a metatest")))
    fake_result.addFailure(a, exc_info(AssertionError("deliberate too")))
    result.stopTest(a)

    evs = [e for e in events() if e["event"] == "result"]
    assert [(e["method"], e["status"]) for e in evs] == [("test_a", "pass")]


def test_error_log_handler_reports_tracebacks_logged_below_warning(harness):
    _, emitter, events = harness
    logger = logging.getLogger("odoo.addons.mail.models.mail_render_mixin")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    handler = bootstrap.ErrorLogHandler(emitter)
    logger.addHandler(handler)
    try:
        logger.info("no traceback")
        logger.info("no exception to show", exc_info=(None, None, None))
        for level in (logging.INFO, 25, logging.WARNING):  # 25: Odoo's RUNBOT level
            try:
                raise ValueError(f"at {level}")
            except ValueError:
                logger.log(level, "Failed to render template: %s", level, exc_info=True)
        try:
            raise KeyError("retried")
        except KeyError:
            lowered = logger.makeRecord(logger.name, logging.INFO, __file__, 1, "lowered", (),
                                        sys.exc_info())
        lowered.levelname = "_ERROR"  # what odoo.tools.misc.lower_logging does while retrying
        handler.emit(lowered)  # lower_logging calls emit directly
    finally:
        logger.removeHandler(handler)

    logs = [e for e in events() if e["event"] == "log_error"]
    assert [e["message"] for e in logs] == ["Failed to render template: 20",
                                            "Failed to render template: 25"]
    assert logs[0]["level"] == "INFO" and "ValueError: at 20" in logs[0]["traceback"]


def test_warnings_are_reported_as_log_warning_events(harness):
    result, emitter, events = harness
    logger = logging.getLogger("odoo.fields")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    handler = bootstrap.ErrorLogHandler(emitter)
    logger.addHandler(handler)
    try:
        a = Sample("test_a")
        result.startTest(a)
        logger.warning("Field %s: unknown parameter %r", "x.y", "tracking")
        try:
            raise ValueError("at warning")
        except ValueError:
            logger.warning("with traceback", exc_info=True)
        result.stopTest(a)
        lowered = logger.makeRecord(logger.name, logging.INFO, __file__, 1, "lowered", (), None)
        lowered.levelname = "_WARNING"  # what odoo.tools.misc.lower_logging does while retrying
        handler.emit(lowered)
        logger.info("just info")
        logger.error("an error")
    finally:
        logger.removeHandler(handler)

    warns = [e for e in events() if e["event"] == "log_warning"]
    assert [(e["message"], e["level"], e["test"]) for e in warns] == [
        ("Field x.y: unknown parameter 'tracking'", "WARNING", A_ID), ("with traceback", "WARNING", A_ID)]
    assert warns[0]["logger"] == "odoo.fields" and warns[0]["traceback"] is None
    assert "ValueError: at warning" in warns[1]["traceback"]
    assert [e["message"] for e in events() if e["event"] == "log_error"] == ["an error"]


@pytest.fixture
def traced(tmp_path):
    client = tmp_path / "repo" / "psae_x"
    client.mkdir(parents=True)
    (client / "logic.py").write_text("def helper():\n    return 1\n\n\nclass Thing:\n    def run(self):\n"
                                     "        return helper()\n")
    sys.path.insert(0, str(tmp_path / "repo"))
    import importlib
    logic = importlib.import_module("psae_x.logic")
    path = tmp_path / "events.ndjson"
    emitter = bootstrap.Emitter(str(path))
    tracer = bootstrap.Tracer([str(client)])
    tracer.install()
    result_cls = type("Result", (FakeResult,), {})
    bootstrap.install_hooks(result_cls, emitter, tracer)
    bootstrap.CURRENT[0] = None
    yield result_cls(), logic, lambda: [json.loads(line) for line in path.read_text().splitlines()
                                        if json.loads(line)["event"] == "trace"]
    tracer.uninstall()
    sys.path.remove(str(tmp_path / "repo"))
    sys.modules.pop("psae_x.logic", None)
    sys.modules.pop("psae_x", None)


def test_traced_runs_emit_the_client_functions_each_test_reached(traced):
    result, logic, traces = traced
    a, b = Sample("test_a"), Sample("test_b")
    result.startTest(a)
    logic.Thing().run()
    result.stopTest(a)
    result.startTest(b)
    logic.helper()  # reached again in another test: recorded again
    result.stopTest(b)

    assert [(t["test"], t["functions"]) for t in traces()] == [
        (A_ID, [["psae_x/logic.py", "Thing.run"], ["psae_x/logic.py", "helper"]]),
        ("odoo.addons.acme.tests.test_sample.Sample.test_b", [["psae_x/logic.py", "helper"]])]


def test_hits_before_any_test_go_to_the_next_test(traced):
    result, logic, traces = traced
    logic.helper()  # setUpClass
    a = Sample("test_a")
    result.startTest(a)
    result.stopTest(a)

    assert traces()[0]["functions"] == [["psae_x/logic.py", "helper"]]


def test_no_trace_without_a_tracer(harness):
    result, _, events = harness
    a = Sample("test_a")
    result.startTest(a)
    result.stopTest(a)
    assert not [e for e in events() if e["event"] == "trace"]


def test_what_runs_between_tests_is_recorded_even_when_the_previous_test_reached_it(traced):
    result, logic, traces = traced
    a, b = Sample("test_a"), Sample("test_b")
    result.startTest(a)
    logic.helper()
    result.stopTest(a)
    logic.helper()  # the next class's setUpClass calls it again
    result.startTest(b)
    result.stopTest(b)

    assert traces()[1]["functions"] == [["psae_x/logic.py", "helper"]]


def test_roots_behind_a_symlink_are_traced(tmp_path):
    real = tmp_path / "real" / "psae_y"
    real.mkdir(parents=True)
    (real / "mod.py").write_text("def f():\n    return 2\n")
    (tmp_path / "link").symlink_to(tmp_path / "real")
    sys.path.insert(0, str(tmp_path / "real"))
    import importlib
    mod = importlib.import_module("psae_y.mod")
    tracer = bootstrap.Tracer([str(tmp_path / "link" / "psae_y")])  # Odoo resolves addons paths (realpath)
    tracer.install()
    try:
        tracer.begin()
        mod.f()
        assert tracer.end() == [["psae_y/mod.py", "f"]]
    finally:
        tracer.uninstall()
        sys.path.remove(str(tmp_path / "real"))
        sys.modules.pop("psae_y.mod", None)
        sys.modules.pop("psae_y", None)


@pytest.fixture
def stray_hooks(harness):
    _, emitter, events = harness
    saved = threading.excepthook, sys.unraisablehook
    bootstrap.install_stray_hooks(emitter)
    try:
        yield emitter, events
    finally:
        threading.excepthook, sys.unraisablehook = saved


def test_thread_exception_is_an_event_with_the_running_test(harness, stray_hooks, capsys):
    result, _, events = harness

    def boom():
        raise RuntimeError("in a thread")

    a = Sample("test_a")
    result.startTest(a)
    thread = threading.Thread(target=boom, name="cron0")
    thread.start()
    thread.join()
    result.stopTest(a)

    [ev] = [e for e in events() if e["event"] == "stray"]
    assert ev["test"] == A_ID
    lines = ev["traceback"].splitlines()
    assert lines[0] == "Exception in thread cron0:" and lines[1] == "Traceback (most recent call last):"
    assert lines[-1] == "RuntimeError: in a thread"
    assert "Traceback" not in capsys.readouterr().err  # reported once, as an event


def test_unraisable_exception_is_an_event(harness, stray_hooks, capsys):
    _, _, events = harness
    try:
        raise KeyError("in __del__")
    except KeyError as e:
        error = e
    sys.unraisablehook(types.SimpleNamespace(exc_type=KeyError, exc_value=error, exc_traceback=error.__traceback__,
                                             err_msg=None, object="<Thing>"))

    [ev] = [e for e in events() if e["event"] == "stray"]
    lines = ev["traceback"].splitlines()
    assert lines[0] == "Exception ignored in: '<Thing>'" and lines[-1] == "KeyError: 'in __del__'"
    assert ev["test"] is None
    assert capsys.readouterr().err == ""


def test_stray_hooks_hand_over_to_pythons_once_the_emitter_is_closed(harness):
    _, emitter, _ = harness
    saved = threading.excepthook, sys.unraisablehook
    seen = []
    threading.excepthook = lambda args: seen.append(args.thread.name)
    try:
        bootstrap.install_stray_hooks(emitter)
        emitter.close()
        thread = threading.Thread(target=lambda: 1 / 0, name="late")
        thread.start()
        thread.join()
    finally:
        threading.excepthook, sys.unraisablehook = saved
    assert seen == ["late"]


@pytest.fixture
def log_events(harness):
    _, emitter, events = harness
    logger = logging.getLogger("odoo.addons.acme.models.other")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    handler = bootstrap.ErrorLogHandler(emitter)
    logger.addHandler(handler)
    yield logger, events
    logger.removeHandler(handler)


def test_info_with_an_unraised_exception_is_not_reported(log_events):
    # Odoo prints no "Traceback" line for an exception that was never raised: runbot does not react
    logger, events = log_events
    logger.info("could not do it", exc_info=ValueError("never raised"))
    try:
        raise KeyError("raised")
    except KeyError:
        logger.info("this one has a traceback", exc_info=True)

    assert [e["message"] for e in events() if e["event"] == "log_error"] == ["this one has a traceback"]


def test_a_long_message_keeps_its_start_and_its_end(log_events):
    logger, events = log_events
    logger.warning("start " + "x" * 9000 + " the client call site")

    [ev] = [e for e in events() if e["event"] == "log_warning"]
    assert ev["message"].startswith("start ") and ev["message"].endswith(" the client call site")
    assert len(ev["message"]) <= 4000 and "[… cut …]" in ev["message"]


def test_the_cut_note_does_not_depend_on_the_length():
    # the message is fingerprinted: two runs whose cut parts differ in length must keep one fingerprint
    a, b = bootstrap.shortened("s" + "x" * 5000 + "e"), bootstrap.shortened("s" + "x" * 6000 + "e")
    assert a == b


@pytest.fixture
def client_module(tmp_path):
    client = tmp_path / "repo2" / "psae_z"
    client.mkdir(parents=True)
    (client / "mod.py").write_text("def f():\n    return 1\n\n\ndef gen():\n    yield 1\n    yield 2\n")
    sys.path.insert(0, str(tmp_path / "repo2"))
    import importlib
    yield importlib.import_module("psae_z.mod"), str(client)
    sys.path.remove(str(tmp_path / "repo2"))
    sys.modules.pop("psae_z.mod", None)
    sys.modules.pop("psae_z", None)


def test_an_unarmed_tracer_ignores_calls_until_the_tests_start(client_module):
    mod, root = client_module
    tracer = bootstrap.Tracer([root], armed=False)
    tracer.install()
    try:
        mod.f()  # the registry load, _register_hook: no test's
        tracer.begin()
        assert tracer.end() == []
        tracer.arm()
        mod.f()  # setUpClass of the first class: the next test's
        assert tracer.end() == [["psae_z/mod.py", "f"]]
    finally:
        tracer.uninstall()


def test_a_generator_resumed_in_a_later_test_counts_for_it(client_module):
    mod, root = client_module
    tracer = bootstrap.Tracer([root])
    tracer.install()
    try:
        tracer.begin()
        it = mod.gen()
        next(it)
        assert tracer.end() == [["psae_z/mod.py", "gen"]]
        tracer.begin()
        next(it)  # resumed, not started
        assert tracer.end() == [["psae_z/mod.py", "gen"]]
    finally:
        tracer.uninstall()


def test_the_tracer_takes_another_tool_id_or_says_it_cannot_trace(client_module):
    _, root = client_module
    mon = sys.monitoring
    mon.use_tool_id(4, "someone else")
    try:
        tracer = bootstrap.Tracer([root])
        assert tracer.install() is True and tracer.tool == 3
        tracer.uninstall()
        mon.use_tool_id(3, "a third tool")
        try:
            assert bootstrap.Tracer([root]).install() is False
        finally:
            mon.free_tool_id(3)
    finally:
        mon.free_tool_id(4)


def test_an_emit_after_close_says_so_instead_of_raising(tmp_path):
    emitter = bootstrap.Emitter(str(tmp_path / "e.ndjson"))
    assert emitter.emit(event="x") is True
    emitter.close()
    assert emitter.emit(event="late") is False


def test_an_object_whose_repr_fails_is_still_reported(harness, stray_hooks):
    _, events = stray_hooks

    class Broken:
        def __repr__(self):
            raise RuntimeError("no repr")

    try:
        raise KeyError("in __del__")
    except KeyError as e:
        error = e
    sys.unraisablehook(types.SimpleNamespace(exc_type=KeyError, exc_value=error, exc_traceback=error.__traceback__,
                                             err_msg=None, object=Broken()))
    [ev] = [e for e in events() if e["event"] == "stray"]
    assert ev["traceback"].startswith("Exception ignored in: <object repr() failed>")


def test_result_events_count_the_queries_of_the_test(tmp_path):
    path = tmp_path / "events.ndjson"
    counter = [100]
    result_cls = type("Result", (FakeResult,), {})
    bootstrap.install_hooks(result_cls, bootstrap.Emitter(str(path)), queries=lambda: counter[0])
    result, a = result_cls(), Sample("test_a")
    result.startTest(a)
    counter[0] += 37
    result.stopTest(a)
    ev = [json.loads(line) for line in path.read_text().splitlines() if '"result"' in line][0]
    assert ev["queries"] == 37


def test_without_a_counter_results_have_no_queries(harness):
    result, _, events = harness
    a = Sample("test_a")
    result.startTest(a)
    result.stopTest(a)
    assert "queries" not in [e for e in events() if e["event"] == "result"][0]
