from pathlib import Path

import pytest

from odoo_ci.config import PostgresConfig, SourceRepo, VersionConfig
from odoo_ci.odoo_cmd import OdooEnv, build_odoo_env, odoo_args
from odoo_ci.project import Project, RepoSettings
from odoo_ci.sources import Snapshot, SourceRev
from tests.helpers import make_config


def env(version="18.0", demo=None):
    return OdooEnv(python=Path("/venv/bin/python"), odoo_src=Path("/src/odoo"),
                   addons_path=[Path("/c"), Path("/src/odoo/addons")], data_dir=Path("/data"),
                   pg=PostgresConfig(user="u"), version=version, demo=demo)


def value(args, flag):
    return args[args.index(flag) + 1]


def test_base_arguments():
    args = odoo_args(env(), db="odooci_x", logfile=Path("/l.log"))
    assert args[:2] == ["-d", "odooci_x"]
    assert "--stop-after-init" in args and "--no-http" in args
    assert value(args, "--addons-path") == "/c,/src/odoo/addons"
    assert value(args, "--max-cron-threads") == "0"
    assert value(args, "--db_user") == "u"
    assert value(args, "--data-dir") == "/data" and value(args, "--logfile") == "/l.log"
    assert "--test-enable" not in args and "-i" not in args and "-u" not in args


def test_tests_install_update_http_and_screenshots():
    args = odoo_args(env(), db="d", logfile=Path("/l"), install=["a", "b"], update=["c"],
                     test_tags="/a,/b", http_port=18070, screenshots=Path("/shots"))
    assert value(args, "-i") == "a,b" and value(args, "-u") == "c"
    assert "--test-enable" in args and value(args, "--test-tags") == "/a,/b"
    assert value(args, "--http-port") == "18070" and value(args, "--http-interface") == "127.0.0.1"
    assert "--no-http" not in args and value(args, "--screenshots") == "/shots"


@pytest.mark.parametrize("version,demo,expected", [
    ("16.0", False, ["--without-demo=all"]),
    ("18.0", False, ["--without-demo=all"]),
    ("18.0", True, []),
    ("18.0", None, []),
    ("19.0", True, ["--with-demo"]),
    ("19.0", False, []),
])
def test_demo_flags_follow_each_versions_default(version, demo, expected):
    args = odoo_args(env(version, demo), db="d", logfile=Path("/l"))
    assert [a for a in args if "demo" in a] == expected


def test_build_odoo_env_orders_addons_like_odoo_dev(tmp_path):
    client = tmp_path / "client"
    (client / "a").mkdir(parents=True)
    (client / "a" / "__manifest__.py").write_text("{}")
    (client / "psae-internal" / "inner").mkdir(parents=True)
    (client / "psae-internal" / "inner" / "__manifest__.py").write_text("{}")
    (client / "odoo-ps" / "psae-internal" / "deep").mkdir(parents=True)
    (client / "odoo-ps" / "psae-internal" / "deep" / "__manifest__.py").write_text("{}")
    odoo_dir, ent_dir = tmp_path / "odoo@1", tmp_path / "enterprise@2"
    snapshot = Snapshot("18.0", {"odoo": SourceRev("odoo", "1" * 40, odoo_dir),
                                 "enterprise": SourceRev("enterprise", "2" * 40, ent_dir)})
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "o", "origin/18.0")})})
    project = Project(client, "client", "18.0", "origin/staging", RepoSettings(demo=False))

    e = build_odoo_env(cfg, project, snapshot, client)

    assert e.addons_path == [client, odoo_dir / "addons", ent_dir]  # runbot mounts no submodules
    with_subs = Project(client, "client", "18.0", "origin/staging",
                        RepoSettings(demo=False, submodules=True))
    assert build_odoo_env(cfg, with_subs, snapshot, client).addons_path == [
        client, client / "odoo-ps" / "psae-internal", client / "psae-internal",
        odoo_dir / "addons", ent_dir]
    assert e.scan_dirs()[-1] == odoo_dir / "odoo" / "addons"
    assert e.python == tmp_path / "venv" / "bin" / "python"
    assert e.data_dir == tmp_path / "data" / "odoo" and e.demo is False and e.major == 18
