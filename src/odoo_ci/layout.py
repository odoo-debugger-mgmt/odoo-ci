"""Find Odoo checkouts by their content under a few roots (`find_checkouts`), whatever the folder
names, and venvs laid out as <root>/venv-<v> (`detect`): what `odoo-ci config init` proposes."""
from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import gitutil
from .config import SUPPORTED_VERSION

VERSIONS = ("16.0", "17.0", "18.0", "19.0")
DEFAULT_ROOTS = (Path("~/odoo-dev"), Path("~/odoo"), Path("~/Dev"), Path("~/src"), Path("~/work"))
WALK_DEPTH = 3
KINDS = ("odoo", "enterprise", "design-themes")
MARKERS = {"odoo": "odoo/release.py", "enterprise": "web_enterprise/__manifest__.py",
           "design-themes": "theme_common/__manifest__.py"}
PRUNED_NAMES = ("node_modules", "__pycache__")
PATH_VERSION = re.compile(r"(?<![\d.])((?:1[6-9]|[2-9]\d)(?:\.0)?|1[0-5]\.0)(?![\d.])")
BRANCH_VERSION = re.compile(r"^([1-9]\d)\.0($|[-_./])")
VERSION_INFO = re.compile(r"""^version_info\s*=\s*\(\s*['"]?([\w~]+)['"]?\s*,\s*(\d+)""", re.M)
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


@dataclass(frozen=True)
class Checkout:
    kind: str
    version: str
    path: Path
    root: Path
    order: int


@dataclass(frozen=True)
class Skipped:
    kind: str
    path: Path
    reason: str
    unsupported: bool = False


def checkout_kind(path: Path) -> str | None:
    """What a git checkout holds, from a marker file; None for anything else."""
    if not os.path.exists(path / ".git"):
        return None
    for kind, marker in MARKERS.items():
        if os.path.isfile(path / marker):
            return kind
    return None


def release_version(odoo: Path) -> str | None:
    """The series in odoo/release.py's version_info, as text: "18.0", "saas~18.1"."""
    try:
        text = (odoo / "odoo" / "release.py").read_text()
    except (OSError, UnicodeDecodeError):
        return None
    match = VERSION_INFO.search(text)
    return f"{match.group(1)}.{match.group(2)}" if match else None


def path_version(path: Path, root: Path) -> str | None:
    """The version named by the innermost folder (the root's own name last) with exactly one."""
    try:
        parts = [root.name, *path.relative_to(root).parts]
    except ValueError:
        parts = [path.name]
    for part in reversed(parts):
        found = {f"{m.group(1)[:2]}.0" for m in PATH_VERSION.finditer(part)}
        if len(found) == 1:
            return found.pop()
    return None


def branch_version(path: Path) -> str | None:
    match = BRANCH_VERSION.match(gitutil.current_branch(path) or "")
    return f"{match.group(1)}.0" if match else None


def _is_venv(path: Path) -> bool:
    return os.path.exists(path / "pyvenv.cfg") or os.path.exists(path / "bin" / "python")


def _walk(root: Path) -> Iterable[tuple[Path, str | None]]:
    """(path, kind) of every git checkout up to WALK_DEPTH below root, depth first in sorted order."""
    seen: set[Path] = set()

    def visit(path: Path, depth: int):
        try:
            real = path.resolve()
        except (OSError, RuntimeError):
            return
        if real in seen:
            return
        seen.add(real)
        if os.path.exists(path / ".git"):
            yield path, checkout_kind(path)
            return
        if depth and (path.name.startswith(".") or path.name in PRUNED_NAMES):
            return
        if _is_venv(path) or os.path.exists(path / "__manifest__.py") or depth >= WALK_DEPTH:
            return
        try:
            names = sorted(e.name for e in os.scandir(path) if e.is_dir())
        except OSError:
            return
        for name in names:
            yield from visit(path / name, depth + 1)

    if root.is_dir():
        yield from visit(root, 0)


def _unsupported(kind: str, path: Path, series: str) -> Skipped:
    return Skipped(kind, path, f"Odoo {series} is not supported (16.0 and later)", unsupported=True)


def find_checkouts(roots: Iterable[Path]) -> tuple[list[Checkout], list[Skipped]]:
    """Every odoo, enterprise and design-themes checkout under the roots, with its version,
    and the ones left out with the reason. Reads files and the checked-out branch only."""
    candidates: list[tuple[str, Path, Path]] = []
    seen: set[Path] = set()
    for root in (Path(r).expanduser() for r in roots):
        for path, kind in _walk(root):
            real = path.resolve()
            if kind and real not in seen:
                seen.add(real)
                candidates.append((kind, path, root))
    series = {path: release_version(path) for kind, path, _ in candidates if kind == "odoo"}
    found: list[Checkout] = []
    skipped: list[Skipped] = []
    for order, (kind, path, root) in enumerate(candidates):
        if kind == "odoo":
            version = series[path]
            if version is None:
                skipped.append(Skipped(kind, path, "version unknown"))
            elif not SUPPORTED_VERSION.match(version):
                skipped.append(_unsupported(kind, path, version))
            else:
                found.append(Checkout(kind, version, path, root, order))
            continue
        from_path, from_branch = path_version(path, root), branch_version(path)
        if from_path and from_branch and from_path != from_branch:
            skipped.append(Skipped(kind, path, f"on branch {from_branch} but in a folder named {from_path}"))
            continue
        version = from_path or from_branch
        if version and not SUPPORTED_VERSION.match(version):
            skipped.append(_unsupported(kind, path, version))
            continue
        if version is None:
            siblings = {series[p] for k, p, _ in candidates if k == "odoo" and p.parent == path.parent}
            if len(siblings) == 1 and None not in siblings:
                version = siblings.pop()
                if not SUPPORTED_VERSION.match(version):
                    skipped.append(_unsupported(kind, path, version))
                    continue
        if version is None:
            skipped.append(Skipped(kind, path, "version unknown"))
        else:
            found.append(Checkout(kind, version, path, root, order))
    return found, skipped
