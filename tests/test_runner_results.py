from odoo_ci.fingerprint import fingerprint
from odoo_ci.runner import log_error_result


def test_log_errors_carry_the_fingerprint_of_their_message(tmp_path):
    event = {"event": "log_error", "logger": "odoo.addons.m.models.x", "level": "ERROR",
             "message": "boom at 0x7f00", "traceback": "Traceback ...\nValueError: boom", "test": None}

    r = log_error_result(event, 0, tmp_path / "w.log")

    assert r["fingerprint"] == fingerprint("boom at 0x7f00", "Traceback ...\nValueError: boom")
    assert r["test_id"] == "log:odoo.addons.m.models.x" and r["module"] == "m"
