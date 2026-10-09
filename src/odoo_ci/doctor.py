"""Setup checks behind `odoo-ci doctor`. Each returns Check(s) with the fix for anything not ok;
nothing here prints. Works without the daemon: reads the config, asks PostgreSQL, git and the
venvs directly."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .client import DaemonClient
from .config import Config, PostgresConfig, VersionConfig, load_config
from .errors import OdooCiError
from .gitutil import rev_parse, submodules
from .project import resolve_project
from .scope import client_modules
from .worker import install_command, missing_test_deps

OK, WARN, FAIL = "ok", "warn", "fail"
FREE_GB_WARNING = 10  # templates and run databases need room


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str
    fix: str | None = None


def check_config(path: Path) -> tuple[Check, Config | None]:
    try:
        cfg = load_config(path)
    except OdooCiError as e:
        return Check("config", FAIL, str(e), e.hint or f"fix {path}"), None
    versions = ", ".join(sorted(cfg.versions)) or "none"
    if not cfg.versions:
        return Check("config", WARN, f"{path} (versions: {versions})",
                     'add a [versions."18.0"] section, or rerun `odoo-ci config init`'), cfg
    return Check("config", OK, f"{path} (versions: {versions})"), cfg


def check_postgres(pg: PostgresConfig, connect=None) -> Check:
    import psycopg  # here, not at the top: the CLI imports this module on every command

    connect = connect or psycopg.connect
    try:
        with connect(pg.conninfo(), connect_timeout=5) as conn:
            user, can_create = conn.execute(
                "SELECT current_user, rolcreatedb OR rolsuper FROM pg_roles "
                "WHERE rolname = current_user").fetchone()
    except psycopg.Error as e:
        return Check("postgres", FAIL, f"cannot connect: {str(e).strip().splitlines()[0]}",
                     "start PostgreSQL, or set [postgres] host/port/user in the odoo-ci config")
    if not can_create:
        return Check("postgres", FAIL, f"connected as {user}, who cannot create databases",
                     f"sudo -u postgres psql -c 'ALTER ROLE \"{user}\" CREATEDB'")
    return Check("postgres", OK, f"connected as {user}, can create databases")


def check_version(vc: VersionConfig) -> list[Check]:
    checks = []
    for name, src in vc.sources.items():
        label = f"{vc.version} {name}"
        if not (src.path / ".git").exists():
            checks.append(Check(label, FAIL, f"{src.path} is not a git checkout",
                                f'clone it there, or fix versions."{vc.version}".sources.{name}.path'))
        elif rev_parse(src.path, src.branch) is None:
            checks.append(Check(label, FAIL, f"{src.path} has no {src.branch}", f"git -C {src.path} fetch origin"))
        else:
            checks.append(Check(label, OK, f"{src.path} ({src.branch})"))
    label, python = f"{vc.version} venv", vc.python
    if not python.exists():
        return [*checks, Check(label, FAIL, f"{python} does not exist",
                               f'create the venv, or fix versions."{vc.version}".venv')]
    probe = subprocess.run([str(python), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                           capture_output=True, text=True)
    if probe.returncode != 0:
        return [*checks, Check(label, FAIL, f"{python} does not run", f"recreate the venv {vc.venv}")]
    missing = missing_test_deps(python)
    if vc.version == "16.0" and missing_test_deps(python, {"pkg_resources": "setuptools<81"}):
        missing.append("setuptools<81")
    where = f"{vc.venv} (Python {probe.stdout.strip()})"
    if missing:
        checks.append(Check(label, WARN, f"{where} lacks {', '.join(missing)}, which runbot has: without "
                                         "websocket-client every tour and JS suite is skipped",
                            install_command(python, missing)))
    else:
        checks.append(Check(label, OK, f"{where}, runbot's test packages installed"))
    return checks


def check_chrome(which=shutil.which) -> Check:
    from .runner import CHROME_BINARIES  # here, not at the top: runner imports most of odoo-ci

    found = next((path for path in (which(b) for b in CHROME_BINARIES) if path), None)
    if found:
        return Check("chrome", OK, found)
    return Check("chrome", WARN, "no Chrome or Chromium: browser tours are skipped here, but runbot runs them",
                 "install google-chrome-stable or chromium")


def check_data_dir(path: Path) -> Check:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".doctor"
        probe.write_text("ok")
        probe.unlink()
    except OSError as e:
        return Check("data", FAIL, f"{path} is not writable: {e}",
                     "set [general] data_dir to a writable directory")
    free = shutil.disk_usage(path).free / 2**30
    if free < FREE_GB_WARNING:
        return Check("data", WARN, f"{path} ({free:.0f} GB free)", "free some disk space: templates "
                                                                   "and run databases need room")
    return Check("data", OK, f"{path} ({free:.0f} GB free)")


def check_daemon(cfg: Config, client=None) -> Check:
    client = client or DaemonClient(cfg)
    if not client.healthy():
        return Check("daemon", OK, "not running (the next command starts it)")
    if client.stale_daemon():
        return Check("daemon", WARN, "running older odoo-ci code than this command",
                     "odoo-ci daemon stop (the next command starts the new one)")
    return Check("daemon", OK, "running")


def check_repo(path: Path, cfg: Config) -> list[Check]:
    try:
        project = resolve_project(path, cfg)
    except OdooCiError as e:
        return [Check("repo", FAIL, str(e), e.hint)]
    settings = project.settings
    roots = client_modules(project.root, settings.modules, settings.exclude_modules)
    detail = (f"{project.name}: Odoo {project.version}, base {project.base_ref}, "
              f"{len(roots)} client module{'' if len(roots) == 1 else 's'}")
    checks = [Check("repo", OK, detail) if roots else
              Check("repo", WARN, detail, "no installable module at the repo root: set `modules` in "
                                          ".odoo-ci.toml")]
    if rev_parse(project.root, project.base_ref) is None:
        checks.append(Check("base branch", FAIL, f"{project.base_ref} not found in {project.root}",
                            f"git -C {project.root} fetch origin"))
    empty = [sub for sub, _ in submodules(project.root, "HEAD")
             if not (project.root / sub).is_dir() or not any((project.root / sub).iterdir())]
    if empty:
        if settings.submodules:
            checks.append(Check("submodules", FAIL, f"not initialized: {', '.join(empty)}",
                                f"git -C {project.root} submodule update --init"))
        else:
            checks.append(Check("submodules", OK, f"not initialized: {', '.join(empty)} (not needed: "
                                                  "runbot does not mount client submodules)"))
    return checks


def run_checks(config_path: Path, repo: Path | None) -> list[Check]:
    config_check, cfg = check_config(config_path)
    if cfg is None:
        return [config_check]
    checks = [config_check, check_postgres(cfg.postgres)]
    for vc in cfg.versions.values():
        checks += check_version(vc)
    checks += [check_chrome(), check_data_dir(cfg.data_dir), check_daemon(cfg)]
    if repo is not None:
        checks += check_repo(repo, cfg)
    return checks
