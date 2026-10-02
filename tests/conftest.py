import os
import shutil
from pathlib import Path

import pytest

# Fixture Odoo modules contain test_*.py files that import odoo: never collect them.
collect_ignore_glob = ["fixtures/*"]


def pytest_collection_modifyitems(config, items):
    have_pg = shutil.which("psql") is not None and os.environ.get("ODOOCI_SKIP_PG") != "1"
    have_odoo = bool(os.environ.get("ODOOCI_TEST_ODOO")) and bool(os.environ.get("ODOOCI_TEST_VENV"))
    for item in items:
        if "pg" in item.keywords and not have_pg:
            item.add_marker(pytest.mark.skip(reason="no local PostgreSQL"))
        if "odoo" in item.keywords and not have_odoo:
            item.add_marker(pytest.mark.skip(reason="set ODOOCI_TEST_ODOO and ODOOCI_TEST_VENV"))


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"
