from pathlib import Path

import pytest

from odoo_ci.config import config_from_odools, load_config
from odoo_ci.errors import ConfigError

ODOOLS = """
[[config]]
name = "15.0"
odoo_path = "/src/odoo-15.0"
addons_paths = ["/src/odoo-15.0/addons", "/src/enterprise-15.0"]
python_path = "/venvs/venv-15.0/bin/python"

[[config]]
name = "18.0"
odoo_path = "/src/odoo-18.0"
addons_paths = ["/src/odoo-18.0/addons", "/src/enterprise-18.0", "/src/design-themes-18.0"]
python_path = "/venvs/venv-18.0/bin/python"

[[config]]
name = "psae-acme"
odoo_path = "/src/odoo-18.0"
addons_paths = ["/src/odoo-18.0/addons", "/clients/psae-acme"]
python_path = "/venvs/venv-18.0/bin/python"
"""

MINIMAL = '[versions."17.0"]\nvenv = "/v"\n[versions."17.0".sources.odoo]\npath = "/o"\n'


def test_config_from_odools_keeps_supported_version_profiles_only(tmp_path):
    odools = tmp_path / "odools.toml"
    odools.write_text(ODOOLS)
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(config_from_odools(odools))

    cfg = load_config(cfg_path)

    assert list(cfg.versions) == ["18.0"]
    v18 = cfg.versions["18.0"]
    assert v18.venv == Path("/venvs/venv-18.0")
    assert v18.python == Path("/venvs/venv-18.0/bin/python")
    assert {n: (s.path, s.branch) for n, s in v18.sources.items()} == {
        "odoo": (Path("/src/odoo-18.0"), "origin/18.0"),
        "enterprise": (Path("/src/enterprise-18.0"), "origin/18.0"),
        "design-themes": (Path("/src/design-themes-18.0"), "origin/18.0"),
    }


def test_load_config_defaults(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)

    cfg = load_config(path)

    assert cfg.daemon_port == 8975
    assert cfg.http_port_base == 18069
    assert cfg.max_templates == 6
    assert cfg.fetch_interval_hours == 24
    assert cfg.run_timeout == 6 * 3600
    assert 1 <= cfg.workers <= 5
    assert cfg.data_dir == Path("~/.local/share/odoo-ci").expanduser()
    assert cfg.versions["17.0"].sources["odoo"].branch == "origin/17.0"


def test_missing_config_tells_how_to_create_it(tmp_path):
    with pytest.raises(ConfigError, match="odoo-ci config init"):
        load_config(tmp_path / "missing.toml")


def test_version_without_odoo_source_is_rejected(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[versions."18.0"]\nvenv = "/v"\n')
    with pytest.raises(ConfigError, match="sources.odoo"):
        load_config(path)


def test_postgres_settings_feed_odoo_and_psycopg(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[postgres]\nhost = "db"\nport = 5433\nuser = "u"\n' + MINIMAL)

    cfg = load_config(path)

    assert cfg.postgres.odoo_args() == ["--db_host", "db", "--db_port", "5433", "--db_user", "u"]
    info = cfg.postgres.conninfo("x")
    assert "host=db" in info and "dbname=x" in info and "port=5433" in info
