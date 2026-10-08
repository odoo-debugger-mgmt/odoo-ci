# odoo-ci phase 7b: CLI experience, setting it up (Implementation Plan)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A teammate who never read the code gets from install to a first run with `odoo-ci config init`, `odoo-ci doctor` and `docs/guide.md`: setup problems are found and each comes with the command that fixes it.

**Architecture:** `doctor.py` holds pure check functions returning `Check(name, status, detail, fix)`; the CLI renders them with `ui.render_checks` or prints them as JSON. `layout.py` detects the usual `odoo-<v>`/`enterprise-<v>`/`venv-<v>` folders; `config.py` renders and appends version sections. A guarded console entry point turns a Python without `sqlite3` into one readable line. The guide and a one-screen README close the phase.

**Tech Stack:** Python ≥3.12, Typer, rich, psycopg 3, tomllib, pytest.

**Spec:** `docs/superpowers/specs/2026-10-08-odoo-ci-cli-experience-design.md` (section "Setting it up (7b)"). Depends on plan 7a (`docs/superpowers/plans/2026-10-08-odoo-ci-phase7a-cli-using-it.md`) being done: it uses `ui.py`, `OdooCiError.hint`, `DaemonClient.stale_daemon`, `cli.EXAMPLES`/`_examples`, `cli._console`, and 7a's test that every command has examples.

## Global Constraints

- `--json` output and exit codes of existing commands do not change (`docs/cli-json.md`); `doctor --json` is added to the contract.
- `doctor` and `config init` work without the daemon: they never call `_get_client()`.
- Human text is built with `rich.text.Text` or plain strings, never console markup.
- `config init` never edits an existing version section; it only appends missing ones (or rewrites everything with `--force`).
- Never touch `~/.config/odoo-ci` or `~/Dev/custom` from tests or measurements: tests monkeypatch `config.CONFIG_PATH`; manual checks use `ODOOCI_CONFIG=<scratch path>`.
- Commit after every task; messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files explicitly.
- Unit tests: `uv run pytest -q` (PostgreSQL-marked tests run when `psql` is on PATH).

## Review Focus

1. **A machine with no config at all** (a newcomer's first `odoo-ci doctor`): one `config` failure with the fix, not a traceback or ten failures: `test_run_checks_stops_after_a_broken_config` (Task 2).
2. **A venv created by uv** (no pip): every install hint uses `uv pip install --python …`, with `setuptools<81` shell-quoted: `test_install_command_uses_pip_only_when_the_venv_has_it` (Task 1), `test_version_check_finds_sources_venv_and_runbot_packages` (Task 2).
3. **Re-running `config init`** on a working config must never change or duplicate existing sections: `test_config_init_imports_odools_once_then_only_adds`, `test_config_init_detects_the_folders_without_odools` (Task 5).
4. **`doctor` run outside a git repo** (e.g. from `~`): no repo check, no error: `test_doctor_skips_the_repo_outside_a_git_repo` (Task 3).
5. **An odoo checkout found without its venv**: reported and skipped, never written as a broken section that `load_config` rejects: `test_config_init_detects_the_folders_without_odools` (Task 5).

## File Structure

```
src/odoo_ci/
  entry.py     NEW  console entry point guarding sqlite3 (Task 1)
  worker.py    install_command (Task 1)
  runner.py    venv warning uses install_command (Task 1)
  doctor.py    NEW  Check, check_* functions, run_checks (Task 2)
  ui.py        render_checks (Task 3)
  cli.py       doctor command, guided config init, epilog/examples (Tasks 3, 5)
  config.py    odools_versions, versions_text, config_text, append_versions; hint mentions doctor (Tasks 3, 4)
  layout.py    NEW  detect (Task 4)
  client.py    did-not-start hint mentions doctor (Task 3)
pyproject.toml (script entry point), docs/guide.md NEW, README.md, skill/odoo-ci/SKILL.md, docs/cli-json.md
tests/test_entry.py, test_doctor.py, test_layout.py NEW; test_worker.py, test_cli.py, test_config.py, test_docs.py
```

---

### Task 1: Guarded entry point; install hints that work in uv venvs

**Files:**
- Create: `src/odoo_ci/entry.py`
- Modify: `pyproject.toml` (`[project.scripts]`), `src/odoo_ci/worker.py`, `src/odoo_ci/runner.py`
- Test: `tests/test_entry.py`, `tests/test_worker.py`

**Interfaces:**
- Produces: `odoo_ci.entry.main() -> None` (the `odoo-ci` console script); `odoo_ci.worker.install_command(python: Path, packages: list[str]) -> str`.

- [ ] **Step 1: Write the failing tests.** Create `tests/test_entry.py`:

```python
import sys
import tomllib
from pathlib import Path

import pytest

from odoo_ci import entry


def test_a_python_without_sqlite3_gets_one_readable_line(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "sqlite3", None)  # `import sqlite3` now fails
    with pytest.raises(SystemExit) as caught:
        entry.main()
    assert caught.value.code == 2
    err = capsys.readouterr().err
    assert "has no sqlite3 module" in err and "uv tool install --reinstall --managed-python" in err


def test_the_console_script_is_the_guarded_entry():
    data = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    assert data["project"]["scripts"]["odoo-ci"] == "odoo_ci.entry:main"
```

Append to `tests/test_worker.py` (add `install_command` to its `odoo_ci.worker` import):

```python
def test_install_command_uses_pip_only_when_the_venv_has_it(tmp_path):
    bin_dir = tmp_path / "venv" / "bin"
    bin_dir.mkdir(parents=True)
    python = bin_dir / "python"
    assert install_command(python, ["websocket-client", "setuptools<81"]) == \
        f"uv pip install --python {python} websocket-client 'setuptools<81'"
    (bin_dir / "pip").write_text("")
    assert install_command(python, ["websocket-client"]) == f"{python} -m pip install websocket-client"
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_entry.py tests/test_worker.py -q`
Expected: FAIL at collection: `ImportError: cannot import name 'entry' from 'odoo_ci'` and `cannot import name 'install_command'`.

- [ ] **Step 3: Implement.**

Create `src/odoo_ci/entry.py`:

```python
"""Console entry point: checks odoo-ci's own Python before importing anything that needs sqlite3."""
from __future__ import annotations

import sys

NO_SQLITE = ("odoo-ci: this Python ({python}) has no sqlite3 module, which odoo-ci needs\n"
             "  fix: reinstall odoo-ci with uv's own Python: uv tool install --reinstall --managed-python "
             "--python 3.12 <path to the odoo-ci repo>")


def main() -> None:
    try:
        import sqlite3  # noqa: F401
    except ImportError:
        print(NO_SQLITE.format(python=sys.executable), file=sys.stderr)
        raise SystemExit(2)
    from .cli import app
    app()
```

`pyproject.toml`: change `odoo-ci = "odoo_ci.cli:app"` to `odoo-ci = "odoo_ci.entry:main"`, then run `uv sync --extra dev --managed-python --python 3.12` so the dev script is regenerated.

`src/odoo_ci/worker.py`: add `import shlex` to the imports and, after `missing_test_deps`:

```python
def install_command(python: Path, packages: list[str]) -> str:
    """How to install `packages` into this venv: pip when it has pip, else uv (uv venvs have none)."""
    names = " ".join(shlex.quote(p) for p in packages)
    if (python.parent / "pip").exists():
        return f"{python} -m pip install {names}"
    return f"uv pip install --python {python} {names}"
```

`src/odoo_ci/runner.py`: add `install_command` to its `from .worker import …` line, and in the missing-packages warning replace `f"Install: {env.python} -m pip install {' '.join(missing)}"` with `f"Install: {install_command(env.python, missing)}"`.

- [ ] **Step 4: Run tests**

Run: `uv run pytest -q`
Expected: all pass. Also: `uv run odoo-ci -h` prints the help (the new entry point works).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/entry.py pyproject.toml src/odoo_ci/worker.py src/odoo_ci/runner.py tests/test_entry.py tests/test_worker.py
git commit -m "Guarded entry point (readable error without sqlite3); install hints work in uv venvs

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: `doctor.py`: the setup checks

**Files:**
- Create: `src/odoo_ci/doctor.py`
- Test: `tests/test_doctor.py`

**Interfaces:**
- Consumes: `config.load_config`, `ConfigError.hint` (7a), `PostgresConfig.conninfo`, `VersionConfig`, `gitutil.rev_parse`, `gitutil.submodules`, `project.resolve_project`, `scope.client_modules`, `runner.CHROME_BINARIES`, `worker.missing_test_deps`, `worker.install_command` (Task 1), `DaemonClient.healthy` / `stale_daemon` (7a).
- Produces (`odoo_ci.doctor`): `OK, WARN, FAIL = "ok", "warn", "fail"`; `@dataclass(frozen=True) Check(name: str, status: str, detail: str, fix: str | None = None)`; `check_config(path: Path) -> tuple[Check, Config | None]`; `check_postgres(pg: PostgresConfig, connect=None) -> Check` (default: `psycopg.connect`); `check_version(vc: VersionConfig) -> list[Check]` (names `"<v> <source>"` and `"<v> venv"`); `check_chrome(which=shutil.which) -> Check`; `check_data_dir(path: Path) -> Check`; `check_daemon(cfg: Config, client=None) -> Check`; `check_repo(path: Path, cfg: Config) -> list[Check]`; `run_checks(config_path: Path, repo: Path | None) -> list[Check]`.
- `run_checks` stops after the config check when the config cannot be loaded.
- `cli.py` imports this module on every command (Task 3), so its heavy imports (`psycopg`, `runner`)
  happen inside the functions that need them: the CLI must not get slower to start.

- [ ] **Step 1: Write the failing tests.** Create `tests/test_doctor.py`:

```python
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest

from odoo_ci import doctor
from odoo_ci.config import SourceRepo, VersionConfig
from tests.helpers import add_origin, make_config, make_repo, manifest


def fake_python(venv: Path, missing=("websocket",)) -> Path:
    """A venv python that answers the version probe and cannot import the `missing` modules."""
    python = venv / "bin" / "python"
    python.parent.mkdir(parents=True)
    cases = "".join(f'  "import {module}") exit 1 ;;\n' for module in missing)
    python.write_text(f'#!/bin/sh\ncase "$2" in\n  "import sys"*) echo 3.12 ;;\n{cases}  *) exit 0 ;;\nesac\n')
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
    fake_python(tmp_path / "venv16", missing=("websocket", "pkg_resources"))
    checks16 = {c.name: c for c in doctor.check_version(old)}
    assert checks16["16.0 odoo"].status == doctor.FAIL and f"git -C {odoo} fetch" in checks16["16.0 odoo"].fix
    assert "'setuptools<81'" in checks16["16.0 venv"].fix

    absent = VersionConfig("17.0", tmp_path / "novenv", {"odoo": SourceRepo("odoo", odoo, "origin/18.0")})
    assert {c.name: c for c in doctor.check_version(absent)}["17.0 venv"].status == doctor.FAIL


def test_chrome_data_dir_and_daemon_checks(tmp_path):
    assert doctor.check_chrome(which=lambda binary: None).status == doctor.WARN
    assert doctor.check_chrome(which=lambda binary: f"/usr/bin/{binary}").status == doctor.OK
    assert doctor.check_data_dir(tmp_path / "data").status in (doctor.OK, doctor.WARN)
    blocker = tmp_path / "file"
    blocker.write_text("")
    assert doctor.check_data_dir(blocker / "data").status == doctor.FAIL
    cfg = make_config(tmp_path)
    down = SimpleNamespace(healthy=lambda: False, stale_daemon=lambda: False)
    assert doctor.check_daemon(cfg, down).detail == "not running (the next command starts it)"
    stale = SimpleNamespace(healthy=lambda: True, stale_daemon=lambda: True)
    assert doctor.check_daemon(cfg, stale).status == doctor.WARN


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


def test_run_checks_stops_after_a_broken_config(tmp_path):
    assert [c.name for c in doctor.run_checks(tmp_path / "missing.toml", None)] == ["config"]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_doctor.py -q`
Expected: FAIL at collection: `ImportError: cannot import name 'doctor' from 'odoo_ci'`.

- [ ] **Step 3: Implement.** Create `src/odoo_ci/doctor.py`:

```python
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
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_doctor.py -q`
Expected: 7 passed (6 without PostgreSQL: the `pg` one is skipped).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/doctor.py tests/test_doctor.py
git commit -m "doctor: setup checks with the fix for each problem

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: `odoo-ci doctor` command; hints point to it

**Files:**
- Modify: `src/odoo_ci/ui.py` (`render_checks`), `src/odoo_ci/cli.py` (`doctor` command, `EXAMPLES`, `TOP_EPILOG`), `src/odoo_ci/config.py` (missing-config hint), `src/odoo_ci/client.py` (did-not-start hint), `docs/cli-json.md`
- Test: `tests/test_ui.py`, `tests/test_cli.py`, `tests/test_docs.py`

**Interfaces:**
- Consumes: `doctor.run_checks`, `doctor.Check` (Task 2); `cli._emit`, `cli._console`, `cli.EXAMPLES`, `cli._examples`, `cli.TOP_EPILOG` (7a).
- Produces: `ui.render_checks(con, checks: list[dict]) -> None`; `odoo-ci doctor [--repo PATH] [--json]`: exit 0 when no check fails, 1 otherwise; JSON `{"ok": bool, "checks": [{"name", "status", "detail", "fix"}]}`.

- [ ] **Step 1: Write the failing tests.** Append to `tests/test_ui.py`:

```python
def test_checks_show_a_mark_the_detail_and_the_fix():
    checks = [{"name": "config", "status": "ok", "detail": "/c.toml (versions: 18.0)", "fix": None},
              {"name": "18.0 venv", "status": "warn", "detail": "lacks websocket-client",
               "fix": "uv pip install --python /v/bin/python websocket-client"},
              {"name": "postgres", "status": "fail", "detail": "cannot connect", "fix": "start PostgreSQL"}]
    assert squash(render(ui.render_checks, checks)) == [
        "✓ config /c.toml (versions: 18.0)",
        "! 18.0 venv lacks websocket-client",
        "fix: uv pip install --python /v/bin/python websocket-client",
        "✗ postgres cannot connect",
        "fix: start PostgreSQL",
        "1 problem to fix, 1 warning"]
    assert squash(render(ui.render_checks, checks[:1]))[-1] == "✓ all good"
```

Append to `tests/test_cli.py` (add `from odoo_ci.doctor import Check` to the imports):

```python
CHECKS = [Check("config", "ok", "/c.toml (versions: 18.0)"),
          Check("postgres", "fail", "cannot connect", "start PostgreSQL")]


def test_doctor_prints_each_check_with_its_fix_and_exits_1_on_a_problem(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "run_checks", lambda path, repo: seen.append(repo) or CHECKS)
    result = runner.invoke(cli.app, ["doctor", "--repo", str(tmp_path)])
    assert result.exit_code == 1 and seen == [tmp_path]
    assert "✗ postgres" in result.output and "fix: start PostgreSQL" in result.output
    data = json.loads(runner.invoke(cli.app, ["doctor", "--json"]).stdout)
    assert data == {"ok": False, "checks": [
        {"name": "config", "status": "ok", "detail": "/c.toml (versions: 18.0)", "fix": None},
        {"name": "postgres", "status": "fail", "detail": "cannot connect", "fix": "start PostgreSQL"}]}


def test_doctor_skips_the_repo_outside_a_git_repo(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "run_checks", lambda path, repo: seen.append(repo) or CHECKS[:1])
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(cli.app, ["doctor"])
    assert result.exit_code == 0 and seen == [None] and "all good" in result.output
```

Append to `tests/test_docs.py`:

```python
def test_contract_documents_doctor():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    assert "odoo-ci doctor" in contract and '"checks"' in contract
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_ui.py tests/test_cli.py tests/test_docs.py -q`
Expected: FAIL: `render_checks` missing; `doctor` is not a command (exit 2); the contract lacks
doctor. (Once `doctor` exists, 7a's `test_every_command_has_short_help_and_examples` needs its
`EXAMPLES` entry, which Step 3 adds.)

- [ ] **Step 3: Implement.**

Append to `src/odoo_ci/ui.py`:

```python
CHECK_MARK = {"ok": (OK, "green"), "warn": (WARN, "yellow"), "fail": (FAIL, "red")}


def render_checks(con: Console, checks: list[dict]) -> None:
    """One line per check, its fix under it, then the tally."""
    width = max((len(c["name"]) for c in checks), default=0)
    for c in checks:
        mark, style = CHECK_MARK[c["status"]]
        con.print(Text.assemble((mark, style), f" {c['name']:<{width}}  {c['detail']}"))
        if c.get("fix"):
            con.print(Text(f"  {'':<{width}}  fix: {c['fix']}", style="bold"))
    failing = sum(c["status"] == "fail" for c in checks)
    warnings = sum(c["status"] == "warn" for c in checks)
    if failing or warnings:
        con.print(Text(f"{plural(failing, 'problem')} to fix, {plural(warnings, 'warning')}", style="bold"))
    else:
        con.print(Text(f"{OK} all good", style="green"))
```

In `src/odoo_ci/cli.py`: add `from dataclasses import asdict` to the imports, plus
`from .doctor import run_checks` and `from .gitutil import repo_root`. Add to `EXAMPLES`:

```python
    "doctor": [("odoo-ci doctor", "check the setup; every problem comes with its fix"),
               ("odoo-ci doctor --repo ~/Dev/custom/psae-acme", "also check a client repo")],
```

Prepend to `TOP_EPILOG`: `"New here? odoo-ci doctor checks your setup, and docs/guide.md in the odoo-ci repo explains the daily loop.\n\n"`. Add the command:

```python
def _git_repo_or_none(path: Path) -> Path | None:
    try:
        return repo_root(path)
    except OdooCiError:
        return None


@app.command("doctor", epilog=_examples("doctor"))
def doctor_command(
    repo: Optional[Path] = typer.Option(None, "--repo", help="Also check this client repo (default: the "
                                                             "current directory, when it is a git repo)."),
    as_json: bool = _json_option(),
):
    """Check the setup and say how to fix each problem: config, PostgreSQL, sources, venvs, Chrome, daemon, repo."""
    target = repo if repo is not None else _git_repo_or_none(Path.cwd())
    checks = [asdict(c) for c in run_checks(config_mod.CONFIG_PATH, target)]
    ok = all(c["status"] != "fail" for c in checks)
    _emit({"ok": ok, "checks": checks}, as_json, lambda d: ui.render_checks(_console(), d["checks"]))
    raise typer.Exit(0 if ok else 1)
```

`src/odoo_ci/config.py`, `load_config`: change the hint to
`hint="create it with `odoo-ci config init`, then check it with `odoo-ci doctor`"`.

`src/odoo_ci/client.py`, `ensure_running`: change the hint to
`hint=f"read its log: {log}; `odoo-ci doctor` checks the setup"`.

`docs/cli-json.md`: add before `## Exit codes`:

````markdown
## Doctor (`odoo-ci doctor --json`)

```json
{"ok": false, "checks": [{"name": "postgres", "status": "fail", "detail": "cannot connect: …",
                          "fix": "start PostgreSQL, or set [postgres] host/port/user in the odoo-ci config"}]}
```

`status`: `ok` | `warn` | `fail`; `fix` is `null` for `ok`. Exit code 1 when a check fails, else 0.
Checks: `config`, `postgres`, `<version> <source>` and `<version> venv` per configured version,
`chrome`, `data`, `daemon`, and with a repo `repo`, `base branch`, `submodules`.
````

- [ ] **Step 4: Run tests**

Run: `uv run pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/ui.py src/odoo_ci/cli.py src/odoo_ci/config.py src/odoo_ci/client.py docs/cli-json.md tests/test_ui.py tests/test_cli.py tests/test_docs.py
git commit -m "odoo-ci doctor: every setup check with its fix; hints point to it

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Detect the usual folder layout; render and append version sections

**Files:**
- Create: `src/odoo_ci/layout.py`
- Modify: `src/odoo_ci/config.py` (`config_from_odools` split into `odools_versions`, `versions_text`, `config_text`; new `append_versions`)
- Test: `tests/test_layout.py`, `tests/test_config.py`

**Interfaces:**
- Produces: `layout.VERSIONS`, `layout.DEFAULT_ROOTS`, `layout.detect(roots) -> dict[str, dict]` with entries `{"venv": Path | None, "sources": {name: Path}}` (only versions whose `odoo-<v>` checkout is found; the first root having a folder wins); `config.odools_versions(odools_path: Path) -> dict[str, dict]` (same shape, venv always set); `config.versions_text(versions: dict[str, dict]) -> str`; `config.config_text(versions: dict[str, dict], origin: str) -> str`; `config.append_versions(path: Path, versions: dict[str, dict]) -> list[str]`; `config.config_from_odools(odools_path)` keeps its signature and result (now `config_text(odools_versions(path), …)`).

- [ ] **Step 1: Write the failing tests.** Create `tests/test_layout.py`:

```python
from odoo_ci import layout


def make_tree(root, *dirs, venvs=()):
    for name in dirs:
        (root / name / ".git").mkdir(parents=True)
    for name in venvs:
        (root / name / "bin").mkdir(parents=True)
        (root / name / "bin" / "python").write_text("")


def test_detect_finds_the_usual_layout_across_roots(tmp_path):
    make_tree(tmp_path, "odoo-18.0", "enterprise-18.0", "odoo-17.0", venvs=["venv-18.0"])
    other = tmp_path / "other"
    make_tree(other, "design-themes-18.0", "odoo-18.0")
    found = layout.detect([tmp_path, other, tmp_path / "missing"])
    assert found == {
        "17.0": {"venv": None, "sources": {"odoo": tmp_path / "odoo-17.0"}},
        "18.0": {"venv": tmp_path / "venv-18.0",
                 "sources": {"odoo": tmp_path / "odoo-18.0", "enterprise": tmp_path / "enterprise-18.0",
                             "design-themes": other / "design-themes-18.0"}},
    }
```

Append to `tests/test_config.py` (extend its `odoo_ci.config` import with `append_versions, config_text`):

```python
def test_versions_render_to_a_loadable_config_and_append_only_adds(tmp_path):
    v18 = {"18.0": {"venv": tmp_path / "venv-18.0", "sources": {"odoo": tmp_path / "odoo-18.0"}}}
    path = tmp_path / "config.toml"
    path.write_text(config_text(v18, "the test"))
    assert set(load_config(path).versions) == {"18.0"}
    before = path.read_text()
    v17 = {"17.0": {"venv": tmp_path / "v17", "sources": {"odoo": tmp_path / "o17",
                                                         "design-themes": tmp_path / "t17"}}}
    assert append_versions(path, {**v18, **v17}) == ["17.0"]
    assert path.read_text().startswith(before)
    cfg = load_config(path)
    assert set(cfg.versions) == {"17.0", "18.0"} and "design-themes" in cfg.versions["17.0"].sources
    assert append_versions(path, v18) == []
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_layout.py tests/test_config.py -q`
Expected: FAIL at collection: `ImportError: cannot import name 'layout'` and `cannot import name 'append_versions'`.

- [ ] **Step 3: Implement.**

Create `src/odoo_ci/layout.py`:

```python
"""Find Odoo checkouts and venvs laid out as <root>/odoo-<v>, enterprise-<v>, design-themes-<v>,
venv-<v>: what `odoo-ci config init` proposes when there is no odools.toml."""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

VERSIONS = ("16.0", "17.0", "18.0", "19.0")
DEFAULT_ROOTS = (Path("~/odoo-dev"), Path("~/Dev"), Path("~/src"))
SOURCE_DIRS = {"odoo": "odoo-{v}", "enterprise": "enterprise-{v}", "design-themes": "design-themes-{v}"}


def detect(roots: Iterable[Path]) -> dict[str, dict]:
    """{version: {"venv": Path | None, "sources": {name: Path}}} for every version whose odoo
    checkout is found; for each folder, the first root that has it wins."""
    roots = [Path(root).expanduser() for root in roots]
    found: dict[str, dict] = {}
    for version in VERSIONS:
        sources: dict[str, Path] = {}
        venv: Path | None = None
        for root in roots:
            for key, pattern in SOURCE_DIRS.items():
                path = root / pattern.format(v=version)
                if key not in sources and (path / ".git").exists():
                    sources[key] = path
            candidate = root / f"venv-{version}"
            if venv is None and (candidate / "bin" / "python").exists():
                venv = candidate
        if "odoo" in sources:
            found[version] = {"venv": venv, "sources": sources}
    return found
```

In `src/odoo_ci/config.py`, replace `config_from_odools` with:

```python
CONFIG_HEADER = ("[general]", "# workers = 5", "", "[postgres]", '# host = "localhost"', "")


def odools_versions(odools_path: Path) -> dict[str, dict]:
    """{version: {"venv": Path, "sources": {name: Path}}} from the version profiles of an odools.toml."""
    raw = tomllib.loads(odools_path.read_text())
    out: dict[str, dict] = {}
    for entry in raw.get("config", []):
        version = entry.get("name", "")
        if not SUPPORTED_VERSION.match(version):
            continue
        sources = {"odoo": Path(entry["odoo_path"])}
        for addons in entry.get("addons_paths", []):
            for key, prefix in SOURCE_PREFIXES.items():
                if Path(addons).name.startswith(prefix):
                    sources.setdefault(key, Path(addons))
        out[version] = {"venv": Path(entry["python_path"]).parent.parent, "sources": sources}
    return out


def versions_text(versions: dict[str, dict]) -> str:
    lines: list[str] = []
    for version, entry in versions.items():
        lines += [f'[versions."{version}"]', f'venv = "{entry["venv"]}"', ""]
        for key, path in entry["sources"].items():
            lines += [f'[versions."{version}".sources.{key}]', f'path = "{path}"',
                      f'branch = "origin/{version}"', ""]
    return "\n".join(lines)


def config_text(versions: dict[str, dict], origin: str) -> str:
    header = [f"# Written by `odoo-ci config init` from {origin}. Edit freely.", *CONFIG_HEADER]
    return "\n".join(header) + "\n" + versions_text(versions)


def config_from_odools(odools_path: Path) -> str:
    """Build config.toml text from the version profiles in an odools.toml."""
    return config_text(odools_versions(odools_path), f"the version profiles of {odools_path}")


def append_versions(path: Path, versions: dict[str, dict]) -> list[str]:
    """Add the versions the config at `path` lacks; existing sections are never touched."""
    existing = set(tomllib.loads(path.read_text()).get("versions", {}))
    missing = {version: entry for version, entry in versions.items() if version not in existing}
    if missing:
        with path.open("a") as out:
            out.write("\n" + versions_text(missing))
    return list(missing)
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_layout.py tests/test_config.py -q`
Expected: all pass (the existing `test_config_from_odools_keeps_supported_version_profiles_only` too).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/layout.py src/odoo_ci/config.py tests/test_layout.py tests/test_config.py
git commit -m "Detect the usual Odoo folder layout; render and append config version sections

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Guided `odoo-ci config init`

**Files:**
- Modify: `src/odoo_ci/cli.py` (`config_init`, `EXAMPLES["config init"]`)
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `layout.detect`, `layout.DEFAULT_ROOTS`, `config.odools_versions`, `config.config_text`, `config.append_versions` (Task 4); `doctor.check_config` (Task 2); `ui.render_checks` (Task 3).
- Produces: `odoo-ci config init [--from PATH] [--root PATH ...] [--force]`; module constant `cli.ODOOLS = Path("~/Dev/odools.toml")`. Source choice: `--from` given → that odools.toml (error if missing); else `--root` given → detect; else `~/Dev/odools.toml` if it exists; else detect under `DEFAULT_ROOTS`. Existing config without `--force` → only missing versions are appended. Ends with the config check and `next: odoo-ci doctor`.

- [ ] **Step 1: Write the failing tests.** In `tests/test_cli.py`, replace `test_config_init_writes_once` with:

```python
ODOOLS_18 = ('[[config]]\nname = "18.0"\nodoo_path = "/o"\naddons_paths = []\n'
             'python_path = "/v/bin/python"\n')


def test_config_init_imports_odools_once_then_only_adds(monkeypatch, tmp_path):
    target = tmp_path / "cfg" / "config.toml"
    monkeypatch.setattr(config_mod, "CONFIG_PATH", target)
    odools = tmp_path / "odools.toml"
    odools.write_text(ODOOLS_18)

    first = runner.invoke(cli.app, ["config", "init", "--from", str(odools)])
    assert first.exit_code == 0, first.output
    assert '[versions."18.0"]' in target.read_text() and "next: odoo-ci doctor" in first.output
    written = target.read_text()

    second = runner.invoke(cli.app, ["config", "init", "--from", str(odools)])
    assert second.exit_code == 0 and "already has every version found" in second.output
    assert target.read_text() == written

    forced = runner.invoke(cli.app, ["config", "init", "--from", str(odools), "--force"])
    assert forced.exit_code == 0 and "wrote" in forced.output

    missing = runner.invoke(cli.app, ["config", "init", "--from", str(tmp_path / "nope.toml")])
    assert missing.exit_code == 2 and "not found" in missing.output


def test_config_init_detects_the_folders_without_odools(monkeypatch, tmp_path):
    target = tmp_path / "cfg" / "config.toml"
    monkeypatch.setattr(config_mod, "CONFIG_PATH", target)
    monkeypatch.setattr(cli, "ODOOLS", tmp_path / "no-odools.toml")
    root = tmp_path / "odoo-dev"
    for name in ("odoo-18.0", "enterprise-18.0", "odoo-17.0"):
        (root / name / ".git").mkdir(parents=True)

    def venv(version):
        (root / f"venv-{version}" / "bin").mkdir(parents=True)
        (root / f"venv-{version}" / "bin" / "python").write_text("")

    venv("18.0")
    result = runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    assert result.exit_code == 0, result.output
    assert "no venv-17.0: skipped" in result.output
    assert set(config_mod.load_config(target).versions) == {"18.0"}

    venv("17.0")
    again = runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    assert f"{target}: added 17.0" in again.output
    assert set(config_mod.load_config(target).versions) == {"17.0", "18.0"}

    empty = runner.invoke(cli.app, ["config", "init", "--root", str(tmp_path / "empty")])
    assert empty.exit_code == 2 and "--root" in empty.output
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_cli.py -q -k config_init`
Expected: FAIL: the second `--from` run exits 2 (`exists; use --force`), `--root` is an unknown option.

- [ ] **Step 3: Implement** in `src/odoo_ci/cli.py`: add `from rich.text import Text`, `from . import layout`, `from .doctor import check_config` (next to the `run_checks` import); add the constant `ODOOLS = Path("~/Dev/odools.toml")` next to `LABELS`; set

```python
    "config init": [("odoo-ci config init", "from ~/Dev/odools.toml, or from the Odoo folders it finds"),
                    ("odoo-ci config init --root ~/work", "look for odoo-<v>, enterprise-<v>, venv-<v> there")],
```

and replace `config_init` with:

```python
@config_app.command("init", epilog=_examples("config init"))
def config_init(
    from_: Optional[Path] = typer.Option(None, "--from", help="odools.toml to import version profiles "
                                                              "from (default: ~/Dev/odools.toml when it exists)."),
    root: Optional[list[Path]] = typer.Option(None, "--root", help="Where to look for odoo-<v>, "
                                              "enterprise-<v>, design-themes-<v>, venv-<v> (repeatable; "
                                              "default: ~/odoo-dev, ~/Dev, ~/src)."),
    force: bool = typer.Option(False, "--force", help="Rewrite the config instead of adding the versions "
                                                      "it lacks."),
):
    """Write the odoo-ci config from your odools.toml, or from the Odoo folders it finds."""
    target = config_mod.CONFIG_PATH
    con = _console()
    odools = (from_ or ODOOLS).expanduser()
    if from_ is not None and not odools.exists():
        _fail(f"{odools} not found", hint="pass the right --from PATH, or omit --from to detect your folders")
    if from_ is not None or (not root and odools.exists()):
        versions = config_mod.odools_versions(odools)
        origin = f"the version profiles of {odools}"
    else:
        found = layout.detect(root or layout.DEFAULT_ROOTS)
        for version, entry in found.items():
            names = ", ".join(entry["sources"])
            if entry["venv"]:
                con.print(Text.assemble((ui.OK, "green"), f" {version}  {names}, venv"))
            else:
                con.print(Text.assemble((ui.WARN, "yellow"), f" {version}  {names} found, but no "
                                                             f"venv-{version}: skipped"))
        versions = {version: entry for version, entry in found.items() if entry["venv"]}
        origin = "the Odoo folders it found"
        if not versions:
            _fail("found no odoo-<version> checkout with a venv-<version> next to it",
                  hint="pass --root PATH where they live (repeatable), or --from odools.toml")
    if target.exists() and not force:
        added = config_mod.append_versions(target, versions)
        con.print(f"{target}: added {', '.join(added)}" if added
                  else f"{target} already has every version found; --force rewrites it")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(config_mod.config_text(versions, origin))
        con.print(f"wrote {target} from {origin}")
    check, _ = check_config(target)
    ui.render_checks(con, [asdict(check)])
    con.print(Text("next: odoo-ci doctor", style="bold"))
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/cli.py tests/test_cli.py
git commit -m "config init: detect the Odoo folders without odools.toml; re-runs only add missing versions

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: The user guide, a one-screen README, the skill

**Files:**
- Create: `docs/guide.md`
- Modify: `README.md`, `skill/odoo-ci/SKILL.md` ("Other commands"), `tests/test_docs.py`

**Interfaces:**
- Consumes: every command as built (7a + Tasks 1–5).
- Produces: `docs/guide.md` with the sections below; README links it; doc tests cover it.

- [ ] **Step 1: Write the failing tests.** In `tests/test_docs.py`, add `"docs/guide.md"` to the tuple in `test_skill_readme_and_contract_only_mention_real_commands`, and append:

```python
GUIDE_SECTIONS = ("## What it does", "## Install and set up", "## The daily loop", "## Reading results",
                  "## Baselines", "## Per-repo settings", "## Troubleshooting", "## For AI agents",
                  "## Command reference")


def test_guide_has_its_sections_and_the_readme_points_to_it():
    guide = (ROOT / "docs" / "guide.md").read_text()
    assert [s for s in GUIDE_SECTIONS if s not in guide] == []
    for command in ("odoo-ci doctor", "odoo-ci config init", "odoo-ci watch", "odoo-ci explain"):
        assert command in guide
    readme = (ROOT / "README.md").read_text()
    assert "docs/guide.md" in readme and len(readme.splitlines()) <= 45


def test_guide_troubleshooting_covers_every_doctor_check():
    troubleshooting = (ROOT / "docs" / "guide.md").read_text().split("## Troubleshooting")[1].split("\n## ")[0]
    for name in ("config", "postgres", "venv", "chrome", "data", "daemon", "repo", "submodules"):
        assert f"**{name}**" in troubleshooting, name
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_docs.py -q`
Expected: FAIL: `FileNotFoundError: docs/guide.md`, and the README test.

- [ ] **Step 3: Write the docs.**

Create `docs/guide.md`:

````markdown
# odoo-ci user guide

## What it does
odoo-ci runs the tests psxrunbot runs, on your machine, for an Odoo PS client repo: your modules
plus every module they depend on. It installs them once into a cached template database, then each
run clones it and runs the tests in parallel workers. By default it runs only the tests your change
can affect, and it tells you which failures are yours and which already fail on the base branch.

## Install and set up
Needs: Python ≥3.12 installed by uv, a local PostgreSQL where your user can create databases, one
checkout and one venv per Odoo version, Chrome or Chromium for tours.

```bash
uv tool install --managed-python --python 3.12 /path/to/odoo-ci
odoo-ci config init     # from ~/Dev/odools.toml, or from the odoo-<v>/enterprise-<v>/venv-<v> folders it finds
odoo-ci doctor          # checks everything; each problem comes with the command that fixes it
odoo-ci sources fetch   # fetches origin/<version> of odoo, enterprise, design-themes
```

- `config init` looks under `~/odoo-dev`, `~/Dev` and `~/src` (`--root PATH` to look elsewhere). It
  never changes a config that exists: re-running it only adds the versions it lacks (`--force`
  rewrites it). The config is `~/.config/odoo-ci/config.toml` (`ODOOCI_CONFIG` to use another).
- Each venv needs the test packages runbot has: `websocket-client`, `phonenumbers`, `pdfminer.six`
  (16.0 also `setuptools<81`). Without `websocket-client`, Odoo silently skips every tour and JS
  suite. `odoo-ci doctor` prints the exact install command for your venv.
- After upgrading odoo-ci, run `odoo-ci daemon stop`: the next command starts the new daemon.

## The daily loop
```bash
cd ~/Dev/custom/psae-acme
odoo-ci run                      # fast: the tests your change can affect, followed live
odoo-ci failure 345              # one of yours: message, traceback, log tail, screenshots
odoo-ci rerun-failed 42          # after fixing: only the failures
odoo-ci run --full               # before asking for review: everything runbot runs
```

- `odoo-ci run` follows the run in your terminal: queue position, what it is doing, each failure as
  it happens, then a summary that says what is yours and the next command. Ctrl-C detaches: the
  run goes on, `odoo-ci watch 42` follows it again, `odoo-ci cancel 42` stops it.
- `--detach` returns at once; piped or with `--json`, `run` always returns at once.
- The first run of a project, or after the Odoo sources moved, builds the template database:
  10–30 minutes. Later runs start from it in seconds.
- `odoo-ci status` lists this repo's runs; `odoo-ci status 42` shows one run's summary again.
- Other modes: `--module NAME` (repeatable), `--tags "/module:Class.test_method"`, `--failed`
  (the failures of this repo's latest run).

## Reading results
- **Labels.** Each failure is `new` (yours: it does not fail on the base branch), `baseline` (not
  yours: it also fails on the base branch with the same Odoo sources) or not labelled yet (a quick
  check on the base branch is running; the summary says so). `odoo-ci failures 42` lists yours
  first; `--label baseline` or `--all` lists the others.
- **Why these tests.** `odoo-ci explain 42` groups the selection by rule: your changed modules and
  the client modules depending on them (whole), test classes using a model you changed, every class
  using a model after a high-impact change (create/write/unlink overrides, stored computes, required
  fields, access rules), the standard checks of every view and every model, browser tests after an
  asset change. It also lists what selected nothing because only your own code uses it.
  `--all` shows every class with its reasons.
- **A run in `error`** did not get to run tests: usually a module failed to install. The summary
  shows the `install` result; `odoo-ci failure <id>` has the traceback.
- **`log:` results** are errors logged outside an assertion. Runbot fails on them too.
- **Warnings** in the summary matter: a fast selection that covers most of the scope (run `--full`),
  a venv missing test packages, an uninitialized submodule, Chrome missing.

## Baselines
To label failures, odoo-ci runs the full test suite of your base branch (e.g. `origin/staging`) in
the background whenever the Odoo sources or the base commit change; your own runs always go first.
Until it exists, a quick check reruns just your failures on the base branch.
`odoo-ci baseline status` shows it; `odoo-ci baseline run` queues one now. Turn background
baselines off with `background_baselines = false` in `[general]`.

## Per-repo settings
Optional, in `<repo>/.odoo-ci.toml`:

```toml
base_branch = "staging"         # default: origin/staging, then origin/<version>, main, master
modules = ["psae_x", "psae_y"]  # default: installable modules at the repo root
exclude_modules = []
demo = false                    # default: the Odoo version's own default
submodules = false              # runbot does not mount client submodules; true if yours does
```

## Troubleshooting
Run `odoo-ci doctor` first: each line below is one of its checks.
- **config**: no config, or one that does not parse. `odoo-ci config init`, then `odoo-ci doctor`.
- **postgres**: cannot connect, or your role cannot create databases. Start PostgreSQL, set
  `[postgres]` host/port/user, or `ALTER ROLE <you> CREATEDB` as the postgres user.
- **<version> odoo / enterprise / design-themes**: the path is not a git checkout, or lacks its
  tracked branch. Fix the path, or `git -C <path> fetch origin`.
- **venv**: missing, broken, or without runbot's test packages. Install them with the command
  doctor prints (uv venvs have no pip: `uv pip install --python <venv>/bin/python …`).
- **chrome**: without Chrome or Chromium, tours are skipped here but run on runbot.
- **data**: the data directory (`~/.local/share/odoo-ci`) must be writable, with room for
  templates and run databases.
- **daemon**: "running older odoo-ci code" after an upgrade: `odoo-ci daemon stop`. If it does not
  start, its log is `~/.local/share/odoo-ci/daemon.log`.
- **repo**: the Odoo version of the repo (from the branch name, `.gitmodules` or the manifests)
  must be in the config; run odoo-ci inside the client repo or pass `--repo`.
- **submodules**: only needed with `submodules = true` in `.odoo-ci.toml`:
  `git submodule update --init`.

## For AI agents
Every command takes `--json` and prints one JSON object (contract: `docs/cli-json.md`); exit codes
are stable. The skill in `skill/odoo-ci/SKILL.md` teaches the run, failures, fix, rerun loop.

## Command reference
| command | what |
|---|---|
| `odoo-ci run` | queue a run (fast by default) and follow it |
| `odoo-ci watch N` | follow a run |
| `odoo-ci status [N]` | this repo's runs, or one run's summary |
| `odoo-ci failures N` | failures, yours first |
| `odoo-ci failure ID` | one failure in full |
| `odoo-ci results N` | every result |
| `odoo-ci explain N` | why these tests |
| `odoo-ci rerun-failed N` | only the failures |
| `odoo-ci cancel N` | stop a run |
| `odoo-ci baseline status` / `odoo-ci baseline run` | the base-branch reference |
| `odoo-ci sources status` / `odoo-ci sources fetch` | the Odoo sources |
| `odoo-ci daemon status` / `start` / `stop` | the background daemon |
| `odoo-ci config init` | write the config |
| `odoo-ci doctor` | check the setup |

`odoo-ci <command> -h` shows each command's options and examples.
````

Replace `README.md` with:

````markdown
# odoo-ci

A local, change-aware runbot for Odoo PS client repos: it runs the tests psxrunbot runs, on your
machine, from a cached database, in parallel, and tells you which failures are yours.

## Install

```bash
uv tool install --managed-python --python 3.12 /path/to/odoo-ci
odoo-ci config init     # from ~/Dev/odools.toml or the Odoo folders it finds
odoo-ci doctor          # checks the setup; every problem comes with its fix
```

## Use

```bash
cd ~/Dev/custom/psae-acme
odoo-ci run                      # the tests your change can affect, followed live
odoo-ci failure 345              # one of your failures in full
odoo-ci rerun-failed 12          # only the failures, after a fix
odoo-ci run --full               # everything runbot runs, before review
odoo-ci explain 12               # why these tests
```

- **User guide:** `docs/guide.md` (setup, the daily loop, reading results, troubleshooting).
- **JSON contract for agents:** `docs/cli-json.md`; skill: `skill/odoo-ci/SKILL.md`.
- **Design:** `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`.

## Development

```bash
uv sync --extra dev --managed-python --python 3.12
uv run pytest                                   # unit tests (+ PostgreSQL tests if psql is present)
ODOOCI_TEST_ODOO=~/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=~/odoo-dev/venv-18.0 uv run pytest   # + real Odoo
```
````

In `skill/odoo-ci/SKILL.md`, add to "Other commands":

```markdown
- `odoo-ci doctor --json`: when a run fails with a setup error (no config, PostgreSQL, a venv, the
  daemon): each failing check has a `fix`; tell the user, do not change their machine yourself.
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add docs/guide.md README.md skill/odoo-ci/SKILL.md tests/test_docs.py
git commit -m "User guide, one-screen README, doctor in the skill

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Verify for real

No product code unless a check fails (then: a test first, as in the tasks above).

- [ ] **Step 1:** `uv run odoo-ci doctor` with the sandbox off, inside `~/Dev/odoo-ci` and with `ODOOCI_CONFIG=~/Dev/odoo-ci-phase3/config.toml`: read every line. Expected: config ok; postgres ok; 16.0–19.0 sources and venvs ok or warnings with a working fix command; chrome; data; daemon; repo (odoo-ci is not a client repo: `repo` fails with "Odoo … could not be detected" or similar and a hint — acceptable; note the exact text). Repeat with `--repo ~/Dev/odoo-ci-phase3/repos/psae-aimshee`: the repo line must be ok.
- [ ] **Step 2:** `config init` into a scratch path, never the user's config: `ODOOCI_CONFIG=$TMPDIR/cfg/config.toml uv run odoo-ci config init --root ~/odoo-dev`: it lists the versions found, writes the config, shows the config check and `next: odoo-ci doctor`. Run it again: "already has every version found". `cat` the file: it must load (`ODOOCI_CONFIG=… uv run odoo-ci doctor` shows config ok).
- [ ] **Step 3:** Read `docs/guide.md` top to bottom as a newcomer would, running each command it shows against the scratch config: every command exists and does what the guide says. Record anything wrong as a finding.
- [ ] **Step 4:** Tell the user to reinstall their tool, since the console script changed: `uv tool install --reinstall --managed-python --python 3.12 /home/odoo/Dev/odoo-ci`, then `odoo-ci daemon stop`.
