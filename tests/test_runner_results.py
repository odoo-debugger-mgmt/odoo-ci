from odoo_ci.fingerprint import fingerprint
from odoo_ci.runner import WarningCollector, log_error_result, stray_traceback_results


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
