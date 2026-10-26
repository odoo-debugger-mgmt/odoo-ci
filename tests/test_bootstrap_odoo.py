import json
import os
import subprocess
from pathlib import Path

import pytest

from odoo_ci import bootstrap

pytestmark = [pytest.mark.odoo, pytest.mark.pg]


def test_bootstrap_reports_every_outcome_on_real_odoo(tmp_path, fixtures_dir):
    odoo = Path(os.environ["ODOOCI_TEST_ODOO"])
    venv = Path(os.environ["ODOOCI_TEST_VENV"])
    db = "odooci_test_bootstrap"
    events = tmp_path / "events.ndjson"
    subprocess.run(["dropdb", "--if-exists", db], check=True)
    cmd = [
        str(venv / "bin" / "python"), bootstrap.__file__, "--odoo-src", str(odoo),
        "--events", str(events), "--",
        "-d", db, "--addons-path", f"{fixtures_dir / 'addons'},{odoo / 'addons'}",
        "--data-dir", str(tmp_path / "data"), "-i", "odooci_fixture",
        "--test-enable", "--test-tags", "/odooci_fixture", "--stop-after-init",
        "--http-interface", "127.0.0.1", "--http-port", "28069", "--max-cron-threads", "0",
        "--logfile", str(tmp_path / "odoo.log"),
    ]
    try:
        subprocess.run(cmd, cwd=odoo, capture_output=True, text=True, timeout=1200)
    finally:
        subprocess.run(["dropdb", "--if-exists", db])

    evs = [json.loads(line) for line in events.read_text().splitlines()]
    results = {(e["klass"], e["method"]): e for e in evs if e["event"] == "result"}
    assert results[("TestFixtureOutcomes", "test_pass")]["status"] == "pass"
    assert isinstance(results[("TestFixtureOutcomes", "test_pass")]["queries"], int)
    assert results[("TestFixtureOutcomes", "test_fail")]["status"] == "fail"
    assert "deliberate failure" in results[("TestFixtureOutcomes", "test_fail")]["traceback"]
    assert results[("TestFixtureOutcomes", "test_error")]["status"] == "error"
    assert results[("TestFixtureOutcomes", "test_skip")]["status"] == "skip"
    assert results[("TestFixtureSetupError", "setUpClass")]["status"] == "error"
    assert {e["module"] for e in results.values()} == {"odooci_fixture"}
    log_errors = [e for e in evs if e["event"] == "log_error"]
    assert [e["message"] for e in log_errors] == ["deliberate stray error"], log_errors
    assert log_errors[0]["test"].endswith("TestFixtureLogError.test_logs_error")
    assert evs[-1] == {"event": "exit", "code": 1}
