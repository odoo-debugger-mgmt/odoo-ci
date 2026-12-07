import json
import shlex
import threading
import tomllib
import time
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
from packaging.markers import default_environment

from odoo_ci import doctor
from odoo_ci.config import SourceRepo, VersionConfig
from odoo_ci.venvcheck import RUNBOT_IMAGE_PACKAGES
from odoo_ci.worker import install_command
from tests.helpers import (add_origin, commit_all, fake_ssh, git, make_config, make_repo, manifest, ssh_clone,
                           uninit_clone, with_ssh, write_files)

# runbot's test packages without websocket-client: the venv check warns about that one
SOME_EXTRAS = {"phonenumbers": "8", "pdfminer.six": "1"}
ALL_EXTRAS = {**SOME_EXTRAS, "websocket-client": "1"}


def fake_python(venv: Path, packages: dict[str, str] | None = None) -> Path:
    """A venv python that answers the version probe and lists `packages` to the package probe."""
    python = venv / "bin" / "python"
    python.parent.mkdir(parents=True)
    probe = venv / "probe.json"
    probe.write_text(json.dumps({"markers": default_environment(),
                                 "packages": SOME_EXTRAS if packages is None else packages}))
    python.write_text(f'#!/bin/sh\ncase "$2" in\n  "import sys"*) echo 3.12 ;;\n'
                      f'  "import json, os, platform"*) cat {probe} ;;\n  *) exit 0 ;;\nesac\n')
    python.chmod(0o755)
    return python


class FakeConn:
    def __init__(self, row):
        self.row = row

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql):
        return SimpleNamespace(fetchone=lambda: self.row)


def test_config_check_reports_a_missing_or_empty_config(tmp_path):
    check, cfg = doctor.check_config(tmp_path / "missing.toml")
    assert cfg is None and check.status == doctor.FAIL and "odoo-ci config init" in check.fix
    path = tmp_path / "c.toml"
    path.write_text("[general]\n")
    check, cfg = doctor.check_config(path)
    assert cfg is not None and check.status == doctor.WARN and "versions: none" in check.detail


def test_postgres_check_needs_a_role_that_can_create_databases(tmp_path):
    pg = make_config(tmp_path).postgres
    ok = doctor.check_postgres(pg, connect=lambda *a, **k: FakeConn(("odoo", True)))
    assert ok.status == doctor.OK and "odoo" in ok.detail
    cannot = doctor.check_postgres(pg, connect=lambda *a, **k: FakeConn(("odoo", False)))
    assert cannot.status == doctor.FAIL and "CREATEDB" in cannot.fix

    def refuse(*a, **k):
        raise psycopg.OperationalError("connection refused")

    down = doctor.check_postgres(pg, connect=refuse)
    assert down.status == doctor.FAIL and "connection refused" in down.detail and down.fix


@pytest.mark.pg
def test_postgres_check_against_the_local_server(tmp_path):
    assert doctor.check_postgres(make_config(tmp_path).postgres).status == doctor.OK


def test_version_check_finds_sources_venv_and_runbot_packages(tmp_path):
    odoo = make_repo(tmp_path / "odoo", {"README": "x"})
    add_origin(odoo, tmp_path / "odoo.git", ["18.0"])
    python = fake_python(tmp_path / "venv")
    vc = VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", odoo, "origin/18.0"),
        "enterprise": SourceRepo("enterprise", tmp_path / "nowhere", "origin/18.0")})
    checks = {c.name: c for c in doctor.check_version(vc)}
    assert checks["18.0 odoo"].status == doctor.OK
    assert checks["18.0 enterprise"].status == doctor.FAIL
    assert "not a git checkout" in checks["18.0 enterprise"].detail
    venv = checks["18.0 venv"]
    assert venv.status == doctor.WARN and "websocket-client" in venv.detail
    assert venv.fix == f"uv pip install --python {python} websocket-client"

    old = VersionConfig("16.0", tmp_path / "venv16", {"odoo": SourceRepo("odoo", odoo, "origin/16.0")})
    fake_python(tmp_path / "venv16")
    checks16 = {c.name: c for c in doctor.check_version(old)}
    assert checks16["16.0 odoo"].status == doctor.FAIL and f"git -C {odoo} fetch" in checks16["16.0 odoo"].fix
    assert "'setuptools<81'" in checks16["16.0 venv"].fix

    absent = VersionConfig("17.0", tmp_path / "novenv", {"odoo": SourceRepo("odoo", odoo, "origin/18.0")})
    assert {c.name: c for c in doctor.check_version(absent)}["17.0 venv"].status == doctor.FAIL


def test_a_version_without_enterprise_fails_with_the_clone_command_and_config_lines(tmp_path):
    odoo = make_repo(tmp_path / "odoo-18.0", {"README": "x"})
    add_origin(odoo, tmp_path / "odoo.git", ["18.0"])
    fake_python(tmp_path / "venv", ALL_EXTRAS)
    vc = VersionConfig("18.0", tmp_path / "venv", {"odoo": SourceRepo("odoo", odoo, "origin/18.0")})
    check = {c.name: c for c in doctor.check_version(vc)}["18.0 enterprise"]
    assert check.status == doctor.FAIL
    assert check.detail == ("no enterprise source: psxrunbot always has enterprise on the addons path; modules "
                            "that depend on enterprise fail here, and the results differ from runbot's")
    target = tmp_path / "enterprise-18.0"
    assert check.fix == (f"git clone git@github.com:odoo/enterprise.git --branch 18.0 {target}, then add "
                         f'path = "{target}" under [versions."18.0".sources.enterprise] in the odoo-ci config')


def test_the_enterprise_fix_is_valid_toml_and_a_shell_command_when_the_path_has_a_space(tmp_path):
    odoo = make_repo(tmp_path / "my odoo-18.0", {"README": "x"})
    fake_python(tmp_path / "venv", ALL_EXTRAS)
    vc = VersionConfig("18.0", tmp_path / "venv", {"odoo": SourceRepo("odoo", odoo, "origin/18.0")})
    fix = {c.name: c for c in doctor.check_version(vc)}["18.0 enterprise"].fix
    target = tmp_path / "my enterprise-18.0"
    clone, _, rest = fix.partition(", then add ")
    assert shlex.split(clone)[-1] == str(target)
    assignment, _, tail = rest.partition(" under ")
    assert tail == '[versions."18.0".sources.enterprise] in the odoo-ci config'
    parsed = tomllib.loads('[versions."18.0".sources.enterprise]\n' + assignment)
    assert Path(parsed["versions"]["18.0"]["sources"]["enterprise"]["path"]) == target


def test_an_enterprise_checkout_on_disk_but_not_configured_only_needs_the_config_line(tmp_path):
    odoo = make_repo(tmp_path / "18.0" / "odoo", {"README": "x"})
    (tmp_path / "18.0" / "enterprise" / ".git").mkdir(parents=True)
    fake_python(tmp_path / "venv", ALL_EXTRAS)
    vc = VersionConfig("18.0", tmp_path / "venv", {"odoo": SourceRepo("odoo", odoo, "origin/18.0")})
    check = {c.name: c for c in doctor.check_version(vc)}["18.0 enterprise"]
    target = tmp_path / "18.0" / "enterprise"
    assert check.status == doctor.FAIL and check.detail == doctor.NO_ENTERPRISE
    assert check.fix == (f'found a checkout at {target}: add path = "{target}" under '
                         '[versions."18.0".sources.enterprise] in the odoo-ci config')


def test_enterprise_path_follows_the_odoo_checkouts_layout(tmp_path):
    def vc(odoo):
        return VersionConfig("18.0", tmp_path / "venv", {"odoo": SourceRepo("odoo", odoo, "origin/18.0")})
    assert doctor.enterprise_path(vc(tmp_path / "18.0" / "odoo")) == tmp_path / "18.0" / "enterprise"
    assert doctor.enterprise_path(vc(tmp_path / "src")) == tmp_path / "enterprise-18.0"


def test_a_configured_design_themes_warns(tmp_path):
    sources = {}
    for name, folder in (("odoo", "odoo-18.0"), ("enterprise", "enterprise-18.0"),
                         ("design-themes", "design-themes-18.0")):
        repo = make_repo(tmp_path / folder, {"README": "x"})
        add_origin(repo, tmp_path / f"{name}.git", ["18.0"])
        sources[name] = SourceRepo(name, repo, "origin/18.0")
    fake_python(tmp_path / "venv", ALL_EXTRAS)
    checks = {c.name: c for c in doctor.check_version(VersionConfig("18.0", tmp_path / "venv", sources))}
    check = checks["18.0 design-themes"]
    assert check.status == doctor.WARN
    assert ("psxrunbot does not mount design-themes: a module depending on a theme installs here but fails on "
            "runbot") in check.detail
    assert check.fix == ('remove [versions."18.0".sources.design-themes] from the odoo-ci config, unless your '
                         "runbot has it")
    assert checks["18.0 enterprise"].status == doctor.OK


def test_chrome_data_dir_and_daemon_checks(tmp_path):
    assert doctor.check_chrome(which=lambda binary: None).status == doctor.WARN
    assert doctor.check_chrome(which=lambda binary: f"/usr/bin/{binary}").status == doctor.OK
    assert doctor.check_data_dir(tmp_path / "data").status in (doctor.OK, doctor.WARN)
    blocker = tmp_path / "file"
    blocker.write_text("")
    assert doctor.check_data_dir(blocker / "data").status == doctor.FAIL
    cfg = make_config(tmp_path)
    down = SimpleNamespace(healthy=lambda: False, stale_daemon=lambda: False, health=lambda: None)
    assert doctor.check_daemon(cfg, down).detail == "not running (the next command starts it)"
    stale = SimpleNamespace(healthy=lambda: True, stale_daemon=lambda: True, health=lambda: {})
    assert doctor.check_daemon(cfg, stale).status == doctor.WARN


def daemon(health: dict | None):
    return SimpleNamespace(healthy=lambda: True, stale_daemon=lambda: False, health=lambda: health)


def test_daemon_without_the_shells_ssh_agent_warns(tmp_path):
    cfg, shell = make_config(tmp_path), {"SSH_AUTH_SOCK": "/s"}
    check = doctor.check_daemon(cfg, daemon({"ssh_agent": False}), environ=shell)
    assert check.status == doctor.WARN and "SSH agent" in check.detail
    assert check.fix == "restart the daemon from this shell: `odoo-ci daemon stop`"
    assert doctor.check_daemon(cfg, daemon({"ssh_agent": True}), environ=shell).status == doctor.OK
    assert doctor.check_daemon(cfg, daemon({"ssh_agent": False}), environ={}).status == doctor.OK
    assert doctor.check_daemon(cfg, daemon({}), environ=shell).status == doctor.OK  # a daemon from before the field


def test_repo_check_resolves_the_project(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"psae_x/__manifest__.py": manifest(), "psae_x/__init__.py": ""},
                     branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    checks = doctor.check_repo(repo, cfg)
    assert checks[0].status == doctor.OK
    assert "psae-acme: Odoo 18.0, base origin/staging, 1 client module" == checks[0].detail
    unconfigured = doctor.check_repo(repo, make_config(tmp_path / "other"))
    assert unconfigured[0].status == doctor.FAIL and "not configured" in unconfigured[0].detail
    assert unconfigured[0].fix


def test_repo_check_warns_about_a_module_odoo_cannot_name_in_test_tags(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"psae_x/__manifest__.py": manifest(), "psae_x/__init__.py": "",
                                              "psae-y/__manifest__.py": manifest(), "psae-y/__init__.py": ""},
                     branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    [check] = [c for c in doctor.check_repo(repo, cfg) if c.name == "module names"]
    assert check.status == doctor.WARN and "psae-y" in check.detail and "psae_x" not in check.detail
    assert check.fix


def test_run_checks_stops_after_a_broken_config(tmp_path):
    assert [c.name for c in doctor.run_checks(tmp_path / "missing.toml", None)] == ["config"]


def test_every_failing_repo_check_has_a_fix(tmp_path):
    plain = make_repo(tmp_path / "not-odoo", {"README": "x"})  # a git repo, but no Odoo version anywhere
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    check = doctor.check_repo(plain, cfg)[0]
    assert check.status == doctor.FAIL and "cannot tell the Odoo version" in check.detail
    assert check.fix and "--repo" in check.fix
    nobase = make_repo(tmp_path / "psae-nobase", {"psae_x/__manifest__.py": manifest(), "psae_x/__init__.py": ""},
                       branch="18.0-x")
    check = doctor.check_repo(nobase, cfg)[0]
    assert check.status == doctor.FAIL and "no base branch" in check.detail and "base_branch" in check.fix


def test_a_16_venv_without_pkg_resources_cannot_start_odoo(tmp_path):
    odoo = make_repo(tmp_path / "odoo", {"README": "x"})
    add_origin(odoo, tmp_path / "odoo.git", ["16.0"])
    fake_python(tmp_path / "venv16", ALL_EXTRAS)
    venv = {c.name: c for c in doctor.check_version(VersionConfig("16.0", tmp_path / "venv16", {
        "odoo": SourceRepo("odoo", odoo, "origin/16.0")}))}["16.0 venv"]
    assert venv.status == doctor.FAIL and "Odoo 16 cannot start" in venv.detail and "tour" not in venv.detail
    assert "'setuptools<81'" in venv.fix
    fake_python(tmp_path / "venv18", {"websocket-client": "1", "pdfminer.six": "1"})
    only = {c.name: c for c in doctor.check_version(VersionConfig("18.0", tmp_path / "venv18", {
        "odoo": SourceRepo("odoo", odoo, "origin/16.0")}))}["18.0 venv"]
    assert only.status == doctor.WARN and "phonenumbers" in only.detail and "tour" not in only.detail


def test_doctor_never_crashes_on_a_broken_repo_or_an_unexpected_error(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "psae-acme", {"psae_x/__manifest__.py": "{'name': ", "psae_x/__init__.py": ""},
                     branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    checks = doctor.check_repo(repo, cfg)
    assert checks[0].status == doctor.FAIL and checks[0].fix

    def boom(*a, **k):
        raise RuntimeError("chrome probe exploded")

    monkeypatch.setattr(doctor, "check_chrome", boom)
    config = tmp_path / "c.toml"
    config.write_text("[general]\n")
    names = {c.name: c for c in doctor.run_checks(config, None)}
    assert names["chrome"].status == doctor.FAIL and "chrome probe exploded" in names["chrome"].detail


def test_a_cwd_that_is_not_a_client_repo_is_skipped_not_failed(tmp_path):
    plain = make_repo(tmp_path / "not-odoo", {"README": "x"})
    cfg = make_config(tmp_path / "data")
    implicit = doctor.check_repo(plain, cfg, explicit=False)
    assert [c.status for c in implicit] == [doctor.OK] and "skipped" in implicit[0].detail
    assert doctor.check_repo(plain, cfg)[0].status == doctor.FAIL  # --repo given: it must resolve


def test_a_config_without_versions_points_to_the_folder_detection(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("[general]\n")
    check, _ = doctor.check_config(path)
    assert "--root" in check.fix and "by content" in check.fix and "venv-<v>" not in check.fix


def test_version_check_compares_the_branchs_requirements(tmp_path):
    odoo = make_repo(tmp_path / "odoo", {"requirements.txt": "lxml==5.2.1\npolib==1.1.1\n"})
    add_origin(odoo, tmp_path / "odoo.git", ["18.0"])
    python = fake_python(tmp_path / "venv", {"lxml": "5.3.0", **ALL_EXTRAS})
    venv = {c.name: c for c in doctor.check_version(VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", odoo, "origin/18.0")}))}["18.0 venv"]
    assert venv.status == doctor.WARN
    assert "lacks polib; lxml 5.3.0 (wants ==5.2.1)" in venv.detail and "tour" not in venv.detail
    assert venv.fix == f"uv pip install --python {python} lxml==5.2.1 polib==1.1.1"


def test_a_matching_venv_is_ok(tmp_path):
    odoo = make_repo(tmp_path / "odoo", {"requirements.txt": "polib==1.1.1\n"})
    add_origin(odoo, tmp_path / "odoo.git", ["18.0"])
    fake_python(tmp_path / "venv", {"polib": "1.1.1", **ALL_EXTRAS})
    venv = {c.name: c for c in doctor.check_version(VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", odoo, "origin/18.0")}))}["18.0 venv"]
    assert venv.status == doctor.OK and "matches runbot's requirements" in venv.detail and venv.fix is None


def test_image_packages_are_a_separate_doctor_check(tmp_path):
    odoo = make_repo(tmp_path / "odoo", {"README": "x"})
    add_origin(odoo, tmp_path / "odoo.git", ["18.0"])
    python = fake_python(tmp_path / "venv", ALL_EXTRAS)
    vc = VersionConfig("18.0", tmp_path / "venv", {"odoo": SourceRepo("odoo", odoo, "origin/18.0")})
    checks = {c.name: c for c in doctor.check_version(vc)}
    assert checks["18.0 venv"].status == doctor.OK
    image = checks["18.0 image packages"]
    assert image.status == doctor.WARN and "lacks aiosmtpd, paramiko" in image.detail and "skipped" in image.detail
    assert image.fix == install_command(python, RUNBOT_IMAGE_PACKAGES)
    fake_python(tmp_path / "full", {**ALL_EXTRAS, **{name: "1" for name in RUNBOT_IMAGE_PACKAGES}})
    full = VersionConfig("18.0", tmp_path / "full", {"odoo": SourceRepo("odoo", odoo, "origin/18.0")})
    assert {c.name: c for c in doctor.check_version(full)}["18.0 image packages"].status == doctor.OK


def test_repo_requirements_are_checked_against_the_versions_venv(tmp_path):
    files = {"psae_x/__manifest__.py": manifest(), "psae_x/__init__.py": ""}
    repo = make_repo(tmp_path / "psae-acme", {**files, "requirements.txt": "odoo_upgrade @ git+https://x/u@master\n"},
                     branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    python = fake_python(tmp_path / "venv", ALL_EXTRAS)
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    check = {c.name: c for c in doctor.check_repo(repo, cfg)}["requirements"]
    assert check.status == doctor.WARN and "lacks odoo_upgrade" in check.detail
    assert check.fix == f"uv pip install --python {python} 'odoo_upgrade @ git+https://x/u@master'"
    plain = make_repo(tmp_path / "psae-plain", files, branch="18.0-x")
    add_origin(plain, tmp_path / "p.git", ["staging"])
    assert "requirements" not in {c.name for c in doctor.check_repo(plain, cfg)}


def test_client_files_check_names_what_runbot_needs(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"m/__manifest__.py": manifest(), "m/__init__.py": "from . import models\n",
                                              "m/models/__init__.py": "from . import a\n", "m/models/a.py": ""},
                     branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    write_files(repo, {"m/models/__init__.py": "from . import a, b\n", "m/models/b.py": ""})

    check = next(c for c in doctor.check_repo(repo, cfg) if c.name == "client files")
    assert check.status == doctor.WARN and "m/models/b.py" in check.detail
    assert check.fix.startswith(f"git -C {repo} add -- ")

    commit_all(repo, "add b")
    check = next(c for c in doctor.check_repo(repo, cfg) if c.name == "client files")
    assert (check.status, check.detail) == (doctor.OK, "every file in the module folders is committed")


def test_client_files_fix_never_force_adds_a_folder(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {".gitignore": "n/\n*.csv\n",
                                              "m/__manifest__.py": manifest(depends=["n"], data=["d.csv"]),
                                              "m/__init__.py": ""}, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    write_files(repo, {"m/d.csv": "", "n/__init__.py": "", "n/__manifest__.py": manifest(), "m/x.py": ""})
    write_files(repo, {"m/models.py": ""})

    check = next(c for c in doctor.check_repo(repo, cfg) if c.name == "client files")
    assert check.status == doctor.WARN
    assert f"git -C {repo} add -f -- m/d.csv" in check.fix
    assert "-f -- n/" not in check.fix and "n/ is ignored by .gitignore" in check.fix


def test_doctor_warns_when_ionice_is_missing():
    check = doctor.check_priority(which=lambda tool: None if tool == "ionice" else f"/usr/bin/{tool}")
    assert check.name == "background priority" and check.status == doctor.WARN
    assert "ionice" in check.detail and "nice 19" in check.detail and "util-linux" in check.fix
    ok = doctor.check_priority(which=lambda tool: f"/usr/bin/{tool}")
    assert ok.status == doctor.OK and "BFQ" in ok.detail  # ionice -c3 only acts under the BFQ I/O scheduler


def test_missing_system_tools_warn():
    check = doctor.check_system_tools(which=lambda tool: None if tool == "ocrmypdf" else f"/usr/bin/{tool}")
    assert check.status == doctor.WARN and "ocrmypdf" in check.detail and "faketime" not in check.detail
    assert "apt install ocrmypdf" in check.fix
    assert doctor.check_system_tools(which=lambda tool: f"/usr/bin/{tool}").status == doctor.OK


def odoo_checkout(tmp_path: Path) -> Path:
    """Enough of an odoo checkout for the dependency check: base and product."""
    odoo = tmp_path / "odoo"
    write_files(odoo, {"odoo/addons/base/__manifest__.py": manifest(depends=[]),
                       "addons/product/__manifest__.py": manifest()})
    return odoo


def odoo_config(tmp_path: Path, odoo: Path, enterprise: Path | None = None):
    if enterprise is None:
        enterprise = tmp_path / "enterprise"
        enterprise.mkdir(exist_ok=True)
    return make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", odoo, "origin/18.0"),
        "enterprise": SourceRepo("enterprise", enterprise, "origin/18.0")})})


def client_with_uninit_submodule(tmp_path: Path, depends: list[str]) -> Path:
    clone = uninit_clone(tmp_path, {"psae_x/__init__.py": "", "psae_x/__manifest__.py": manifest(depends=depends)},
                         {"inner/__manifest__.py": manifest()}, branch="18.0-x")
    git(tmp_path / "parent", "branch", "staging")  # the clone's origin is the parent: its base branch
    git(clone, "fetch", "-q", "origin")
    return clone


def test_a_missing_dependency_fails_the_repo_check_with_the_run_text(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"psae_x/__init__.py": "",
                                              "psae_x/__manifest__.py": manifest(depends=["product", "ghost"])},
                     branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    cfg = odoo_config(tmp_path, odoo_checkout(tmp_path))
    deps = [c for c in doctor.check_repo(repo, cfg) if c.name == "dependencies"]
    assert [c.status for c in deps] == [doctor.FAIL]
    assert deps[0].detail.startswith("`ghost` (needed by psae_x) is not on the addons path: ")
    assert deps[0].fix == "check the depends of psae_x in its __manifest__.py, or add `ghost` to the repo"


def test_a_module_an_uninitialized_submodule_may_provide_fails_instead_of_not_needed(tmp_path):
    clone = client_with_uninit_submodule(tmp_path, ["inner"])
    checks = doctor.check_repo(clone, odoo_config(tmp_path, odoo_checkout(tmp_path)))
    deps = [c for c in checks if c.name == "dependencies"]
    assert deps[0].status == doctor.FAIL and "`psae-internal` is not initialized and may provide it" in deps[0].detail
    assert deps[0].fix.startswith(f"git -C {clone} submodule update --init psae-internal")
    assert not any("not needed" in c.detail for c in checks)


def test_an_unneeded_uninitialized_submodule_keeps_the_ok_line(tmp_path):
    clone = client_with_uninit_submodule(tmp_path, ["product"])
    checks = {c.name: c for c in doctor.check_repo(clone, odoo_config(tmp_path, odoo_checkout(tmp_path)))}
    assert checks["submodules"].status == doctor.OK and "not needed" in checks["submodules"].detail
    assert checks["dependencies"].status == doctor.OK


def test_dependency_check_is_skipped_without_an_odoo_checkout(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"psae_x/__init__.py": "",
                                              "psae_x/__manifest__.py": manifest(depends=["product"])},
                     branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    cfg = odoo_config(tmp_path, tmp_path / "no-odoo")
    assert [c for c in doctor.check_repo(repo, cfg) if c.name == "dependencies"] == []


def odoo_only_config(tmp_path: Path):
    return make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", odoo_checkout(tmp_path), "origin/18.0")})})


def repo_depending_on(tmp_path: Path, *depends: str) -> Path:
    repo = make_repo(tmp_path / "psae-acme", {"psae_x/__init__.py": "",
                                              "psae_x/__manifest__.py": manifest(depends=list(depends))},
                     branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    return repo


def test_without_enterprise_the_repo_check_names_what_enterprise_would_provide(tmp_path):
    repo = repo_depending_on(tmp_path, "account_accountant")
    gone = odoo_config(tmp_path, tmp_path / "odoo", enterprise=tmp_path / "no-enterprise")
    for cfg in (odoo_only_config(tmp_path), gone):
        deps = [c for c in doctor.check_repo(repo, cfg) if c.name == "dependencies"]
        assert [c.status for c in deps] == [doctor.FAIL]
        assert deps[0].detail == ("without enterprise, 1 module the client modules need is on no addons path: "
                                  "`account_accountant` (needed by psae_x): psxrunbot has enterprise, which "
                                  "provides it if it is an enterprise module")
        assert deps[0].fix == "configure enterprise: see the `18.0 enterprise` check"


def test_without_enterprise_several_missing_modules_are_listed_five_then_an_ellipsis(tmp_path):
    repo = repo_depending_on(tmp_path, *(f"ent{i}" for i in range(7)))
    deps = [c for c in doctor.check_repo(repo, odoo_only_config(tmp_path)) if c.name == "dependencies"]
    assert [c.status for c in deps] == [doctor.FAIL]
    assert deps[0].detail.startswith("without enterprise, 7 modules the client modules need are on no addons "
                                     "path: `ent0` (needed by psae_x), ")
    assert deps[0].detail.endswith(", …: psxrunbot has enterprise, which provides them if they are "
                                   "enterprise modules")
    assert "`ent4`" in deps[0].detail and "`ent5`" not in deps[0].detail


def test_without_enterprise_a_repo_needing_only_odoo_is_ok(tmp_path):
    repo = repo_depending_on(tmp_path, "product")
    deps = [c for c in doctor.check_repo(repo, odoo_only_config(tmp_path)) if c.name == "dependencies"]
    assert deps == [doctor.Check("dependencies", doctor.OK, "the client modules need no module beyond odoo and "
                                 "the repo (enterprise is still missing: see `18.0 enterprise`)")]


def test_without_enterprise_an_uninitialized_submodule_is_named_not_called_unneeded(tmp_path):
    clone = client_with_uninit_submodule(tmp_path, ["inner"])
    checks = doctor.check_repo(clone, odoo_only_config(tmp_path))
    deps = [c for c in checks if c.name == "dependencies"]
    assert deps[0].status == doctor.FAIL and "`psae-internal`" in deps[0].detail
    assert f"git -C {clone} submodule update --init psae-internal" in deps[0].detail
    assert not any("not needed" in c.detail for c in checks)


def test_without_enterprise_a_module_an_initialized_submodule_provides_gets_its_own_fail(tmp_path):
    clone = client_with_uninit_submodule(tmp_path, ["inner", "account_accountant"])
    git(clone, "-c", "protocol.file.allow=always", "submodule", "update", "--init", "-q")
    deps = [c for c in doctor.check_repo(clone, odoo_only_config(tmp_path)) if c.name == "dependencies"]
    assert [c.status for c in deps] == [doctor.FAIL, doctor.FAIL]
    own = next(c for c in deps if "`inner`" in c.detail)
    assert not own.detail.startswith("without enterprise") and "`account_accountant`" not in own.detail
    assert "submodules = true" in own.fix
    summary = next(c for c in deps if c is not own)
    assert summary.detail.startswith("without enterprise, 1 module")
    assert "`account_accountant`" in summary.detail and "`inner`" not in summary.detail
    assert summary.fix == "configure enterprise: see the `18.0 enterprise` check"


def test_without_enterprise_only_a_submodule_module_missing_has_no_enterprise_line(tmp_path):
    clone = client_with_uninit_submodule(tmp_path, ["inner"])
    git(clone, "-c", "protocol.file.allow=always", "submodule", "update", "--init", "-q")
    deps = [c for c in doctor.check_repo(clone, odoo_only_config(tmp_path)) if c.name == "dependencies"]
    assert [c.status for c in deps] == [doctor.FAIL]
    assert "`inner`" in deps[0].detail and not deps[0].detail.startswith("without enterprise")


def remote_config(tmp_path, sources: dict[str, tuple[Path, str]]):
    return make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        name: SourceRepo(name, path, branch) for name, (path, branch) in sources.items()})})


def test_remote_check_reports_reachable_missing_branch_and_missing_remote(tmp_path):
    odoo = make_repo(tmp_path / "odoo", {"f": "1"})
    add_origin(odoo, tmp_path / "odoo.git", ["18.0"])
    cfg = remote_config(tmp_path, {"odoo": (odoo, "origin/18.0"), "enterprise": (odoo, "origin/17.0"),
                                   "design-themes": (odoo, "upstream/18.0"),
                                   "other": (tmp_path / "nowhere", "origin/18.0")})
    checks = {c.name: c for c in doctor.check_remotes(cfg)}
    assert set(checks) == {"18.0 odoo remote", "18.0 enterprise remote", "18.0 design-themes remote"}
    assert checks["18.0 odoo remote"].status == doctor.OK
    assert checks["18.0 odoo remote"].detail == "origin/18.0 answers without a prompt"
    assert checks["18.0 enterprise remote"].status == doctor.FAIL
    assert checks["18.0 enterprise remote"].detail == "origin has no branch 17.0"
    assert f"git -C {odoo} ls-remote --heads origin" in checks["18.0 enterprise remote"].fix
    assert checks["18.0 design-themes remote"].detail == f"no remote `upstream` in {odoo}"
    assert f"git -C {odoo} remote -v" in checks["18.0 design-themes remote"].fix
    assert "origin/18.0" in checks["18.0 design-themes remote"].fix
    assert checks["18.0 design-themes remote"].fix.endswith(
        "; or remove the source: psxrunbot does not mount design-themes")
    assert "remove the source" not in checks["18.0 enterprise remote"].fix


def test_a_branch_without_a_remote_part_fails_with_a_fix_that_names_one(tmp_path):
    odoo = make_repo(tmp_path / "odoo", {"f": "1"})
    add_origin(odoo, tmp_path / "odoo.git", ["18.0"])
    calls = []
    cfg = remote_config(tmp_path, {"odoo": (odoo, "18.0")})
    (check,) = doctor.check_remotes(cfg, ls_remote=lambda *a, **k: calls.append(a))
    assert check.status == doctor.FAIL and calls == []
    assert check.detail == "`18.0` is not a remote branch like origin/18.0"
    assert check.fix == 'set versions."18.0".sources.odoo.branch to `origin/18.0`'


def test_remote_check_fails_with_gits_reason_and_the_shell_hint(tmp_path):
    clone = ssh_clone(tmp_path)
    ssh = fake_ssh(tmp_path, 'echo "git@github.com: Permission denied (publickey)." >&2; exit 255')
    [check] = doctor.check_remotes(remote_config(tmp_path, {"odoo": (clone, "origin/main")}), environ=with_ssh(ssh))
    assert check.status == doctor.FAIL and "Permission denied (publickey)" in check.detail
    assert "this shell has no SSH agent" in check.fix


def test_a_silent_remote_fails_after_the_timeout(tmp_path):
    clone = ssh_clone(tmp_path)
    cfg = remote_config(tmp_path, {"odoo": (clone, "origin/main")})
    [check] = doctor.check_remotes(cfg, environ=with_ssh(fake_ssh(tmp_path, "sleep 60")), timeout=1)
    assert check.status == doctor.FAIL and check.detail == "origin did not answer in 1 s"


def test_remote_checks_run_four_at_a_time(tmp_path):
    sources = {}
    for i in range(6):
        repo = make_repo(tmp_path / f"repo{i}", {"f": "1"})
        add_origin(repo, tmp_path / f"repo{i}.git", ["main"])
        sources[f"src{i}"] = (repo, "origin/main")
    lock, running, peak = threading.Lock(), [0], [0]

    def slow_ls_remote(repo, ref, timeout=20, environ=None):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.2)
        with lock:
            running[0] -= 1
        return True

    checks = doctor.check_remotes(remote_config(tmp_path, sources), ls_remote=slow_ls_remote)
    assert peak[0] == 4 and [c.status for c in checks] == [doctor.OK] * 6
    assert [c.name for c in checks] == [f"18.0 src{i} remote" for i in range(6)]


def test_a_corrupt_checkout_fails_on_its_own_line_only(tmp_path):
    good = make_repo(tmp_path / "good", {"f": "1"})
    add_origin(good, tmp_path / "good.git", ["main"])
    bad = tmp_path / "bad"
    (bad / ".git").mkdir(parents=True)  # exists, but is not a repository
    cfg = remote_config(tmp_path, {"odoo": (good, "origin/main"), "enterprise": (bad, "origin/main")})
    checks = {c.name: c for c in doctor.check_remotes(cfg)}
    assert checks["18.0 odoo remote"].status == doctor.OK
    assert checks["18.0 enterprise remote"].status == doctor.FAIL
    assert checks["18.0 enterprise remote"].detail.startswith("origin: ")
    assert checks["18.0 enterprise remote"].fix == f"git -C {bad} status"


POSTGRES_DOWN = doctor.Check("postgres", doctor.FAIL, "down", "start PostgreSQL")


def test_next_step_is_the_fix_of_the_first_fail(tmp_path):
    ok, data = doctor.Check("config", doctor.OK, "c"), doctor.Check("data", doctor.FAIL, "x", "y")
    assert doctor.next_step([ok, POSTGRES_DOWN, data], None, tmp_path) == "start PostgreSQL"
    assert doctor.next_step([doctor.Check("repo", doctor.FAIL, "broken")], None, tmp_path) == 'fix "repo": broken'


def test_next_step_when_green_runs_the_checked_repo(tmp_path):
    repo = make_repo(tmp_path / "psae acme", {"psae_x/__manifest__.py": manifest()})
    warn = doctor.Check("chrome", doctor.WARN, "no chrome", "install it")
    assert doctor.next_step([warn], repo, repo / "psae_x") == "odoo-ci run"
    assert doctor.next_step([warn], repo, tmp_path) == f"odoo-ci run --repo {shlex.quote(str(repo))}"
    assert doctor.next_step([warn], None, tmp_path) == "check a client repo: odoo-ci doctor --repo PATH"


def test_is_client_repo_needs_a_module_at_the_root(tmp_path):
    assert doctor.is_client_repo(make_repo(tmp_path / "c", {"psae_x/__manifest__.py": manifest()}))
    assert not doctor.is_client_repo(make_repo(tmp_path / "plain", {"README": "x"}))


def test_doctor_with_no_config_points_to_config_init(tmp_path):
    [check] = doctor.run_checks(tmp_path / "missing.toml", None)
    assert check.detail.startswith("no config at ") and "odoo-ci config init" in check.fix
    assert doctor.next_step([check], None, tmp_path).startswith("create it with `odoo-ci config init`")


def test_next_step_for_repo_dot_from_a_module_folder_is_plain_run(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "psae-acme", {"psae_x/__manifest__.py": manifest()})
    monkeypatch.chdir(repo / "psae_x")
    assert doctor.next_step([], Path("."), repo / "psae_x") == "odoo-ci run"
    assert doctor.next_step([], repo / "psae_x", repo / "psae_x") == "odoo-ci run"
