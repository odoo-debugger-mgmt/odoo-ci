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


from odoo_ci.config import SourceRepo, VersionConfig  # noqa: E402
from tests.helpers import build_client_repo, make_config  # noqa: E402


@pytest.fixture(scope="session")
def odoo_cfg():
    """Config for tests against a real Odoo checkout (only used by `odoo`-marked tests)."""
    odoo = Path(os.environ["ODOOCI_TEST_ODOO"])
    venv = Path(os.environ["ODOOCI_TEST_VENV"])
    version = os.environ.get("ODOOCI_TEST_VERSION", "18.0")
    data = Path(os.environ.get("ODOOCI_TEST_DATA", "~/.cache/odoo-ci-tests")).expanduser()
    source = SourceRepo("odoo", odoo, f"origin/{version}")
    # web's JS suites take ~30 min per full run once the venv has websocket-client; the runner
    # tests are about odoo-ci, not Odoo's JS, so full-mode fixture runs leave them out.
    exclude = ("-/web:WebSuite", "-/web:MobileWebSuite")
    return make_config(data, {version: VersionConfig(version, venv, {"odoo": source}, exclude)},
                       workers=2, max_templates=3, run_timeout=1800)


@pytest.fixture
def client_repo(tmp_path, fixtures_dir, odoo_cfg):
    return build_client_repo(tmp_path, fixtures_dir, next(iter(odoo_cfg.versions)))


@pytest.fixture(autouse=True)
def _filesystem_roots():
    """Configs and projects register their paths as fingerprint roots: keep that within each test."""
    from odoo_ci import fingerprint

    saved = set(fingerprint.FILESYSTEM_ROOTS), set(fingerprint.FILESYSTEM_PREFIXES)
    yield
    for current, before in zip((fingerprint.FILESYSTEM_ROOTS, fingerprint.FILESYSTEM_PREFIXES), saved):
        current.clear()
        current.update(before)
