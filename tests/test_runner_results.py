from odoo_ci.fingerprint import fingerprint
from odoo_ci.runner import log_error_result, stray_traceback_results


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
