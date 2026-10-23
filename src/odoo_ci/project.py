"""Project resolver: turns "I'm in this folder" into everything needed to run its tests."""
from __future__ import annotations

import re
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .errors import GitError, OdooCiError, ProjectError
from .fingerprint import add_filesystem_roots
from .gitutil import current_branch, repo_root, rev_parse
from .manifest import read_manifest

SETTINGS_FILE = ".odoo-ci.toml"
VERSION_IN_BRANCH = re.compile(r"^(?:saas-)?(\d{2}\.\d)(?:$|[-_/])")
VERSION_IN_GITMODULES = re.compile(r"^\s*branch\s*=\s*(?:saas-)?(\d{2}\.\d)\s*$", re.M)
VERSION_IN_MANIFEST = re.compile(r"^(\d{2}\.\d)\.\d+\.\d+")
BASE_CANDIDATES = ("origin/staging", "origin/{version}", "origin/main", "origin/master")


@dataclass(frozen=True)
class RepoSettings:
    base_branch: str | None = None
    modules: tuple[str, ...] | None = None
    exclude_modules: tuple[str, ...] = ()
    demo: bool | None = None
    submodules: bool = False  # runbot does not mount client submodules (Step 0, alan#44)
    hook: str | None = None  # pre-push hook: "warn" or "block"; None: config.toml's [general] hook


@dataclass(frozen=True)
class Project:
    root: Path
    name: str
    version: str
    base_ref: str
    settings: RepoSettings


def load_settings(root: Path) -> RepoSettings:
    path = root / SETTINGS_FILE
    if not path.exists():
        return RepoSettings()
    try:
        raw = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        raise ProjectError(f"{path}: {e}", hint=f"fix the TOML syntax of {path}") from e
    modules = raw.get("modules")
    return RepoSettings(
        base_branch=raw.get("base_branch"),
        modules=tuple(modules) if modules is not None else None,
        exclude_modules=tuple(raw.get("exclude_modules", ())),
        demo=raw.get("demo"),
        submodules=bool(raw.get("submodules", False)),
        hook=_hook(raw.get("hook"), path),
    )


def _hook(value, path: Path) -> str | None:
    if value not in (None, "warn", "block"):
        raise ProjectError(f'{path}: hook must be "warn" or "block", not {value!r}')
    return value


def detect_version(root: Path) -> str:
    branch = current_branch(root)
    if branch and (m := VERSION_IN_BRANCH.match(branch)):
        return m.group(1)
    gitmodules = root / ".gitmodules"
    if gitmodules.exists() and (m := VERSION_IN_GITMODULES.search(gitmodules.read_text())):
        return m.group(1)
    seen: Counter[str] = Counter()
    for path in root.glob("*/__manifest__.py"):
        try:
            version = str(read_manifest(path).get("version", ""))
        except OdooCiError:
            continue
        if m := VERSION_IN_MANIFEST.match(version):
            seen[m.group(1)] += 1
    if seen:
        return seen.most_common(1)[0][0]
    raise ProjectError(f"cannot tell the Odoo version of {root}: no version in the branch name, "
                       ".gitmodules or module manifests",
                       hint="run odoo-ci inside an Odoo client repo, or pass --repo PATH; a branch named "
                            "like 18.0-… also tells the version")


def resolve_base_ref(root: Path, version: str, settings: RepoSettings) -> str:
    if settings.base_branch:
        ref = settings.base_branch if "/" in settings.base_branch else f"origin/{settings.base_branch}"
        if rev_parse(root, ref) is None:
            raise ProjectError(f"base branch {ref} (from {SETTINGS_FILE}) not found",
                               hint=f"git -C {root} fetch, or fix base_branch in {SETTINGS_FILE}")
        return ref
    tried = [c.format(version=version) for c in BASE_CANDIDATES]
    for ref in tried:
        if rev_parse(root, ref):
            return ref
    raise ProjectError(f"no base branch found in {root} (tried {', '.join(tried)})",
                       hint=f"git -C {root} fetch origin, or set base_branch in {SETTINGS_FILE}")


def resolve_project(path: Path, cfg: Config) -> Project:
    try:
        root = repo_root(path)
    except GitError as e:
        raise ProjectError(str(e), hint=e.hint) from e
    settings = load_settings(root)
    version = detect_version(root)
    if version not in cfg.versions:
        raise ProjectError(f"Odoo {version} is not configured",
                           hint=f'add [versions."{version}"] to your odoo-ci config, or rerun '
                                "`odoo-ci config init`")
    add_filesystem_roots([root])
    return Project(root, root.name, version, resolve_base_ref(root, version, settings), settings)
