"""Setup checks behind `odoo-ci doctor`. Each returns Check(s) with the fix for anything not ok;
nothing here prints. Works without the daemon: reads the config, asks PostgreSQL, git and the
venvs directly."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from . import discovery, gitutil
from .client import DaemonClient
from .config import Config, PostgresConfig, SourceRepo, VersionConfig, _toml_str, load_config
from .errors import GitError, GitTimeout, OdooCiError
from .gitutil import rev_parse, show_file, submodules
from .manifest import scan_addons
from .odoo_cmd import build_odoo_env
from .project import Project, resolve_project
from .scope import MissingDependency, client_modules, explain_missing, missing_dependencies
from .sources import Snapshot, SourceRev
from .testspec import runbot_invalid_tags, untaggable
from .uncommitted import find_uncommitted
from .venvcheck import (image_packages, Gap, VenvProbeError, compare, compare_all, describe,
                        extra_requirements, parse_requirements)
from .venvcheck import probe as venv_probe
from .worker import install_command

OK, WARN, FAIL = "ok", "warn", "fail"
FREE_GB_WARNING = 10  # templates and run databases need room
REMOTE_PARALLEL = 4  # ls-remote calls at once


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
                     'add a [versions."18.0"] section, or run `odoo-ci config init`: it finds the checkouts by '
                     'content, whatever the folders are called (`--root PATH` to look elsewhere)'), cfg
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


NO_ENTERPRISE = ("no enterprise source: psxrunbot always has enterprise on the addons path; modules that "
                 "depend on enterprise fail here, and the results differ from runbot's")
DESIGN_THEMES = ("psxrunbot does not mount design-themes: a module depending on a theme installs here but "
                 "fails on runbot")


def enterprise_path(vc: VersionConfig) -> Path:
    """Where to clone enterprise: next to the odoo checkout, `odoo` in its name replaced by `enterprise`."""
    return discovery.sibling_path(vc.sources["odoo"].path, "enterprise", vc.version)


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
            detail = f"{src.path} ({src.branch})"
            if name == "design-themes":
                checks.append(Check(label, WARN, f"{detail}: {DESIGN_THEMES}",
                                    f'remove [versions."{vc.version}".sources.design-themes] from the odoo-ci '
                                    "config, unless your runbot has it"))
            else:
                checks.append(Check(label, OK, detail))
    if "enterprise" not in vc.sources and "odoo" in vc.sources:
        target = enterprise_path(vc)
        config_line = (f"add path = {_toml_str(target)} under "
                       f'[versions."{vc.version}".sources.enterprise] in the odoo-ci config')
        if (target / ".git").exists():
            fix = f"found a checkout at {target}: {config_line}"
        else:
            fix = (f"git clone git@github.com:odoo/enterprise.git --branch {vc.version} "
                   f"{shlex.quote(str(target))}, then {config_line}")
        checks.append(Check(f"{vc.version} enterprise", FAIL, NO_ENTERPRISE, fix))
    label, python = f"{vc.version} venv", vc.python
    if not python.exists():
        return [*checks, Check(label, FAIL, f"{python} does not exist",
                               f'create the venv, or fix versions."{vc.version}".venv')]
    probe = subprocess.run([str(python), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                           capture_output=True, text=True)
    if probe.returncode != 0:
        return [*checks, Check(label, FAIL, f"{python} does not run", f"recreate the venv {vc.venv}")]
    where = f"{vc.venv} (Python {probe.stdout.strip()})"
    try:
        info = venv_probe(python)
    except VenvProbeError as e:
        return [*checks, Check(label, FAIL, f"{where}: could not list its packages: {e}",
                               f"recreate the venv {vc.venv}")]
    sources = [("runbot's image", extra_requirements(vc.version))]
    for name, src in vc.sources.items():
        text = show_file(src.path, src.branch, "requirements.txt") if (src.path / ".git").exists() else None
        if text:
            sources.append((f"{name}/requirements.txt", parse_requirements(text)))
    gaps = compare_all(info, sources)
    checks.append(_venv_check(label, where, vc.version, python, gaps))
    image = compare(info, parse_requirements("\n".join(image_packages(info))), "runbot's image")
    if image:
        checks.append(Check(f"{vc.version} image packages", WARN,
                            f"{vc.venv} {describe(image)} (runbot's image has them: tests needing them are "
                            "skipped here)", install_command(python, [g.spec for g in image])))
    else:
        checks.append(Check(f"{vc.version} image packages", OK, "runbot's image packages installed"))
    return checks


def check_remotes(cfg: Config, environ: Mapping[str, str] | None = None, ls_remote=gitutil.ls_remote,
                  timeout: float = 20) -> list[Check]:
    """One line per source checkout: its remote answers `git ls-remote` from this shell without a prompt."""
    environ = os.environ if environ is None else environ
    jobs = [(vc.version, name, src) for vc in cfg.versions.values() for name, src in vc.sources.items()
            if (src.path / ".git").exists()]  # a non-checkout already fails in check_version

    def one(job: tuple[str, str, SourceRepo]) -> Check:
        version, name, src = job
        label, path = f"{version} {name} remote", src.path
        remote, _, branch = src.branch.partition("/")
        if not branch:
            try:
                known = gitutil.remotes(path)[0]
            except (GitError, IndexError):
                known = "origin"
            return _removable(name, Check(label, FAIL, f"`{src.branch}` is not a remote branch like origin/{version}",
                                          f'set versions."{version}".sources.{name}.branch to `{known}/{version}`'))
        return _removable(name, remote_check(version, name, src, label, path, remote, branch))

    def remote_check(version, name, src, label, path, remote, branch) -> Check:
        try:
            names = gitutil.remotes(path)
        except GitError as e:
            return Check(label, FAIL, f"{remote}: {e}", f"git -C {path} status")
        if remote not in names:
            known = names[0] if names else "origin"
            return Check(label, FAIL, f"no remote `{remote}` in {path}",
                         f"`git -C {path} remote -v` lists its remotes: set "
                         f'versions."{version}".sources.{name}.branch to `{known}/{branch}`')
        try:
            found = ls_remote(path, src.branch, timeout=timeout, environ=environ)
        except GitTimeout as e:
            return Check(label, FAIL, f"{remote} did not answer in {timeout:g} s", e.hint)
        except GitError as e:
            return Check(label, FAIL, f"{remote}: {e}",
                         e.hint or f"run `git -C {path} ls-remote --heads {remote} {branch}` in this shell to see why")
        if not found:
            return Check(label, FAIL, f"{remote} has no branch {branch}",
                         f"`git -C {path} ls-remote --heads {remote}` lists its branches: fix "
                         f'versions."{version}".sources.{name}.branch')
        return Check(label, OK, f"{remote}/{branch} answers without a prompt")

    with ThreadPoolExecutor(max_workers=REMOTE_PARALLEL) as pool:
        return list(pool.map(one, jobs))


def _removable(name: str, check: Check) -> Check:
    if name != "design-themes" or check.status == OK:
        return check
    return Check(check.name, check.status, check.detail,
                 f"{check.fix}; or remove the source: psxrunbot does not mount design-themes")


def _venv_check(label: str, where: str, version: str, python: Path, gaps: list[Gap]) -> Check:
    if not gaps:
        return Check(label, OK, f"{where}, matches runbot's requirements and test packages")
    fix = install_command(python, [g.spec for g in gaps])
    if version == "16.0" and any(g.name == "setuptools" for g in gaps):
        others = [g for g in gaps if g.name != "setuptools"]
        rest = f"; also {describe(others)}, unlike runbot" if others else ""
        return Check(label, FAIL, f"{where} lacks setuptools<81 (pkg_resources): Odoo 16 cannot start "
                                  f"without it{rest}", fix)
    why = (": without websocket-client every tour and JS suite is skipped"
           if any(g.have is None and g.name == "websocket-client" for g in gaps) else "")
    return Check(label, WARN, f"{where} {describe(gaps)}, unlike runbot{why}", fix)


def check_chrome(which=shutil.which) -> Check:
    from .runner import CHROME_BINARIES  # here, not at the top: runner imports most of odoo-ci

    found = next((path for path in (which(b) for b in CHROME_BINARIES) if path), None)
    if found:
        return Check("chrome", OK, found)
    return Check("chrome", WARN, "no Chrome or Chromium: browser tours are skipped here, but runbot runs them",
                 "install google-chrome-stable or chromium")


SYSTEM_TOOLS = ("faketime", "ocrmypdf")  # in runbot's image (dockerfile_data.xml); some tests call them


def check_system_tools(which=shutil.which) -> Check:
    missing = [tool for tool in SYSTEM_TOOLS if not which(tool)]
    if not missing:
        return Check("system tools", OK, ", ".join(SYSTEM_TOOLS))
    return Check("system tools", WARN, f"{', '.join(missing)} not found: runbot's image has them (tests calling "
                                       "them fail or skip here)", f"sudo apt install {' '.join(missing)}")


def check_priority(which=shutil.which) -> Check:
    """The background lane's processes run under `nice -n 19 ionice -c3` (two-lanes spec)."""
    if not which("ionice"):
        return Check("background priority", WARN, "ionice not found: background runs get nice 19 but keep a "
                                                  "normal I/O priority", "sudo apt install util-linux")
    return Check("background priority", OK, "nice 19 and ionice -c3 (ionice only acts under the BFQ I/O "
                                            "scheduler; with `none` or mq-deadline, nice and the low "
                                            "background_workers do the work)")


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


def check_daemon(cfg: Config, client=None, environ: Mapping[str, str] | None = None) -> Check:
    client = client or DaemonClient(cfg)
    environ = os.environ if environ is None else environ
    if not client.healthy():
        return Check("daemon", OK, "not running (the next command starts it)")
    if client.stale_daemon():
        return Check("daemon", WARN, "running older odoo-ci code than this command",
                     "odoo-ci daemon stop (the next command starts the new one)")
    if "SSH_AUTH_SOCK" in environ and (client.health() or {}).get("ssh_agent") is False:
        return Check("daemon", WARN, "running without an SSH agent, unlike this shell: its `sources fetch` "
                                     "over SSH fails",
                     "restart the daemon from this shell: `odoo-ci daemon stop`")
    return Check("daemon", OK, "running")


REPO_FIX = "run odoo-ci inside the client repo, or check another with `odoo-ci doctor --repo PATH`"


def is_client_repo(path: Path) -> bool:
    """Whether `path` holds an Odoo module at its root, as a client repo does."""
    return any(path.glob("*/__manifest__.py"))


def check_repo(path: Path, cfg: Config, explicit: bool = True) -> list[Check]:
    """The client repo at `path`. A directory that was only implied (the current one, not --repo) and
    has no module at its root is not a client repo: skipped, not failed."""
    if not explicit and not is_client_repo(path):
        return [Check("repo", OK, f"{path} is not an Odoo client repo: skipped (check one with "
                                  "`odoo-ci doctor --repo PATH`)")]
    try:
        return _repo_checks(path, cfg)
    except OdooCiError as e:
        return [Check("repo", FAIL, str(e), e.hint or REPO_FIX)]


def _repo_checks(path: Path, cfg: Config) -> list[Check]:
    project = resolve_project(path, cfg)
    settings = project.settings
    roots = client_modules(project.root, settings.modules, settings.exclude_modules)
    detail = (f"{project.name}: Odoo {project.version}, base {project.base_ref}, "
              f"{len(roots)} client module{'' if len(roots) == 1 else 's'}")
    checks = [Check("repo", OK, detail) if roots else
              Check("repo", WARN, detail, "no installable module at the repo root: set `modules` in "
                                          ".odoo-ci.toml")]
    names, with_tests = untaggable(roots, scan_addons([project.root]))
    if names:
        red = ("; runbot's post_install build names every module and logs `Invalid tag` (an ERROR: red)"
               if runbot_invalid_tags(project.version, names) else "")
        tests = f"; odoo-ci does not run the post_install tests of {', '.join(with_tests)}" if with_tests else ""
        checks.append(Check("module names", WARN, f"Odoo cannot name {', '.join(names)} in --test-tags "
                                                  f"(only letters, digits and _){red}{tests}",
                            "rename the module folder to a name with only letters, digits and _"))
    if rev_parse(project.root, project.base_ref) is None:
        checks.append(Check("base branch", FAIL, f"{project.base_ref} not found in {project.root}",
                            f"git -C {project.root} fetch origin"))
    dependency_checks, missing = _dependency_checks(project, roots, cfg)
    empty = [sub for sub, _ in submodules(project.root, "HEAD")
             if not (project.root / sub).is_dir() or not any((project.root / sub).iterdir())]
    if empty:
        if settings.submodules:
            checks.append(Check("submodules", FAIL, f"not initialized: {', '.join(empty)}",
                                f"git -C {project.root} submodule update --init"))
        elif not any(m.uninitialized for m in missing):  # else the dependencies check names them
            checks.append(Check("submodules", OK, f"not initialized: {', '.join(empty)} (not needed: "
                                                  "runbot does not mount client submodules)"))
    checks += dependency_checks
    checks.append(_uncommitted_check(project.root, roots))
    return [*checks, *_requirements_check(project.root / "requirements.txt", cfg.versions.get(project.version))]


def _dependency_checks(project: Project, roots: list[str],
                       cfg: Config) -> tuple[list[Check], list[MissingDependency]]:
    """The client modules' dependencies against the run's addons path, built from the configured
    checkouts (not exports: only module presence matters). Skipped when the version or its odoo checkout
    is missing: without `base` everything looks missing. Without enterprise (not configured, or its path
    is no directory) every enterprise module looks missing, and the wrong fix would explain each one
    (runbot always has enterprise): one line says what the repo needs beyond odoo and itself instead."""
    vc = cfg.versions.get(project.version)
    odoo = vc.sources.get("odoo") if vc else None
    if odoo is None or not (odoo.path / "odoo" / "addons" / "base" / "__manifest__.py").is_file():
        return [], []
    enterprise = vc.sources.get("enterprise")
    no_enterprise = enterprise is None or not enterprise.path.is_dir()
    sources = {name: src for name, src in vc.sources.items() if not (name == "enterprise" and no_enterprise)}
    snapshot = Snapshot(project.version, {name: SourceRev(name, "", src.path) for name, src in sources.items()})
    env = build_odoo_env(cfg, project, snapshot, project.root)
    missing = missing_dependencies(roots, project.root, scan_addons(env.scan_dirs()), project.root, "HEAD")
    if no_enterprise:
        return _without_enterprise_checks(project, missing, env.addons_path), missing
    if not missing:
        return [Check("dependencies", OK, "every dependency of the client modules is on the addons path")], []
    return _explained(project, missing, env.addons_path), missing


def _explained(project: Project, missing: list[MissingDependency], addons_path) -> list[Check]:
    return [Check("dependencies", FAIL, *explain_missing(m, repo_root=project.root,
                                                         submodules_on=project.settings.submodules,
                                                         addons_path=addons_path))
            for m in missing]


def _without_enterprise_checks(project: Project, missing: list[MissingDependency],
                               addons_path) -> list[Check]:
    """A version without enterprise: a module an initialized submodule provides is explained as usual;
    one line says what else the repo needs that is on no addons path."""
    provided = [m for m in missing if m.submodule]
    checks = _explained(project, provided, addons_path)
    if not missing:
        return [_without_enterprise_ok(project)]
    rest = [m for m in missing if not m.submodule]
    return [*checks, *([_without_enterprise_check(project, rest)] if rest else [])]


def _without_enterprise_ok(project: Project) -> Check:
    return Check("dependencies", OK, f"the client modules need no module beyond odoo and the repo "
                                     f"(enterprise is still missing: see `{project.version} enterprise`)")


def _without_enterprise_check(project: Project, missing: list[MissingDependency]) -> Check:
    """The summary line: what the repo needs that is on no addons path."""
    items = [f"`{m.module}` (needed by {' -> '.join(m.needed_by)})" for m in missing]
    listed = ", ".join(items[:5]) + (", …" if len(items) > 5 else "")
    n = len(missing)
    detail = (f"without enterprise, {_plural(n, 'module')} the client modules need {'is' if n == 1 else 'are'} "
              f"on no addons path: {listed}: psxrunbot has enterprise, which provides "
              f"{'it if it is an enterprise module' if n == 1 else 'them if they are enterprise modules'}")
    uninitialized = sorted({p for m in missing for p in m.uninitialized})
    if uninitialized:
        names = ", ".join(f"`{p}`" for p in uninitialized)
        command = (f"git -C {shlex.quote(str(project.root))} submodule update --init "
                   + " ".join(shlex.quote(p) for p in uninitialized))
        detail += (f"; or the repo's uninitialized submodule{'' if len(uninitialized) == 1 else 's'} "
                   f"{names} may: {command}")
    return Check("dependencies", FAIL, detail,
                 f"configure enterprise: see the `{project.version} enterprise` check")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _uncommitted_check(root: Path, roots: list[str]) -> Check:
    """Files in the module folders that are not committed: runbot tests the pushed commit."""
    found = find_uncommitted(root, roots, scan_addons([root]))
    needed = [f for f in found if f.effect != "other"]
    if not found:
        return Check("client files", OK, "every file in the module folders is committed")
    if not needed:
        return Check("client files", OK, f"{_plural(len(found), 'uncommitted path')} runbot will not see, "
                                         f"none needed (e.g. {found[0].path})")
    what = "break its install" if any(f.effect == "install" for f in needed) else "change its tests"
    shown = ", ".join(f.path for f in needed[:5]) + (", …" if len(needed) > 5 else "")
    return Check("client files", WARN,
                 f"runbot will not see {_plural(len(needed), 'uncommitted path')} that {what}: {shown}",
                 _add_command(root, needed))


def _add_command(root: Path, needed: list) -> str:
    """`git add` for what runbot needs; `-f` only for ignored files, never for a folder (it would
    add the folder's ignored bytecode too): an ignored folder must be un-ignored first."""
    def add(flag: str, paths: list) -> str:
        return f"git -C {root} add{flag} -- {' '.join(shlex.quote(f.path) for f in paths)}"
    exported = [f.path for f in needed if f.export_ignored]
    needed = [f for f in needed if not f.export_ignored]
    plain = [f for f in needed if not f.ignored]
    forced = [f for f in needed if f.ignored and not f.path.endswith("/")]
    folders = [f.path for f in needed if f.ignored and f.path.endswith("/")]
    parts = ([add("", plain)] if plain else []) + ([add(" -f", forced)] if forced else [])
    parts += [f"{d} is ignored by .gitignore: un-ignore it, then git -C {root} add -- {d}" for d in folders]
    if exported:
        parts.append(f"remove export-ignore in .gitattributes for {', '.join(exported)}")
    return "; ".join(parts)


def _requirements_check(path: Path, vc: VersionConfig | None) -> list[Check]:
    """The repo's own requirements.txt, which runbot installs, against its version's venv."""
    if not path.is_file() or vc is None or not vc.python.exists():
        return []
    try:
        info = venv_probe(vc.python)
    except VenvProbeError:
        return []  # `<version> venv` reports it
    gaps = compare(info, parse_requirements(path.read_text(errors="replace")), "the repo's requirements.txt")
    if not gaps:
        return [Check("requirements", OK, f"requirements.txt installed in {vc.venv}")]
    return [Check("requirements", WARN, f"requirements.txt: {describe(gaps)} in {vc.venv} (runbot installs it)",
                  install_command(vc.python, [g.spec for g in gaps]))]


def next_step(checks: list[Check], repo: Path | None, cwd: Path) -> str:
    """What to do after doctor: the fix of the first failing check, else run the checked client repo
    (`repo`, None when none was checked)."""
    failing = next((c for c in checks if c.status == FAIL), None)
    if failing is not None:
        return failing.fix or f'fix "{failing.name}": {failing.detail}'
    if repo is None:
        return "check a client repo: odoo-ci doctor --repo PATH"
    if _git_root(cwd) == _git_root(repo):
        return "odoo-ci run"
    return f"odoo-ci run --repo {shlex.quote(str(repo))}"


def _git_root(path: Path) -> Path:
    """The repository `path` is in (a module folder counts as its repo), else `path` itself."""
    try:
        return gitutil.repo_root(path.resolve()).resolve()
    except OdooCiError:
        return path.resolve()


def _guarded(name: str, check, *args, **kwargs) -> list[Check]:
    """Run one check; an unexpected error becomes a failed check, so the others still report."""
    try:
        result = check(*args, **kwargs)
    except Exception as e:  # noqa: BLE001 - doctor must print its checklist, never a traceback
        return [Check(name, FAIL, f"the check itself failed: {type(e).__name__}: {e}",
                      "this is an odoo-ci bug: report it with this line; the other checks still ran")]
    return result if isinstance(result, list) else [result]


def run_checks(config_path: Path, repo: Path | None, explicit: bool = True) -> list[Check]:
    """Every check; `explicit`: the repo was asked for (--repo), not just the current directory."""
    config_check, cfg = check_config(config_path)
    if cfg is None:
        return [config_check]
    checks = [config_check, *_guarded("postgres", check_postgres, cfg.postgres)]
    for vc in cfg.versions.values():
        checks += _guarded(f"{vc.version} venv", check_version, vc)
    checks += _guarded("remotes", check_remotes, cfg)
    checks += _guarded("chrome", check_chrome)
    checks += _guarded("system tools", check_system_tools)
    checks += _guarded("background priority", check_priority)
    checks += _guarded("data", check_data_dir, cfg.data_dir)
    checks += _guarded("daemon", check_daemon, cfg)
    if repo is not None:
        checks += _guarded("repo", check_repo, repo, cfg, explicit=explicit)
    return checks
