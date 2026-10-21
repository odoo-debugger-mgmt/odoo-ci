"""Odoo module manifests and addons-directory indexing."""
from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from .errors import GitError, ScopeError
from .gitutil import tracked_dirs

MANIFEST = "__manifest__.py"


def read_manifest(path: Path) -> dict:
    try:
        data = ast.literal_eval(path.read_text())
    except (SyntaxError, ValueError) as e:
        raise ScopeError(f"cannot parse {path}: {e}") from e
    if not isinstance(data, dict):
        raise ScopeError(f"cannot parse {path}: not a dict")
    return data


@dataclass(frozen=True)
class ModuleInfo:
    name: str
    path: Path
    depends: tuple[str, ...]
    auto_install: bool | tuple[str, ...]
    installable: bool


def is_module(d: Path) -> bool:
    return (d / MANIFEST).is_file()


def module_info(module_dir: Path) -> ModuleInfo:
    data = read_manifest(module_dir / MANIFEST)
    name = module_dir.name
    depends = tuple(data.get("depends") or ())
    if not depends and name != "base":
        depends = ("base",)
    auto = data.get("auto_install", False)
    auto = tuple(auto) if isinstance(auto, (list, tuple)) else bool(auto)
    return ModuleInfo(name, module_dir, depends, auto, bool(data.get("installable", True)))


def scan_addons(dirs: list[Path]) -> dict[str, ModuleInfo]:
    """Index every module in `dirs`; like Odoo's addons_path, the first directory wins."""
    index: dict[str, ModuleInfo] = {}
    for d in dirs:
        if not d.is_dir():
            continue
        for child in sorted(d.iterdir()):
            if child.name not in index and child.is_dir() and is_module(child):
                index[child.name] = module_info(child)
    return index


CONTAINER_DEPTH = 3  # a submodule may sit below the root: odoo-ps/psae-internal is 2 deep
SKIP_CONTAINER_DIRS = frozenset({"node_modules", "__pycache__"})


def module_containers(tree: Path, depth: int = CONTAINER_DEPTH) -> list[Path]:
    """Directories under a client repo that hold modules (typically git submodules).

    Searched down to `depth` levels below `tree`; module directories, hidden directories,
    symlinks (never a submodule; may lead to another Odoo tree) and SKIP_CONTAINER_DIRS are
    not searched, nor are unreadable directories. Sorted, a directory before those inside it.
    In a git checkout, only folders git tracks something in, and submodules, are searched: an
    untracked folder does not exist on runbot. An export holds only committed files anyway.
    """
    found: list[Path] = []
    tracked = None
    if (tree / ".git").exists():
        try:
            tracked = tracked_dirs(tree)
        except GitError:  # not a repo git can read: search every folder, as for an export
            pass

    def is_tracked(d: Path) -> bool:
        if tracked is None:
            return True
        rel = d.relative_to(tree).as_posix()
        dirs, gitlinks = tracked
        return rel in dirs or any(rel == g or rel.startswith(g + "/") for g in gitlinks)

    def readable_module(d: Path) -> bool:
        try:
            return is_module(d)
        except OSError:
            return False

    def walk(d: Path, level: int) -> None:
        try:
            children = sorted(c for c in d.iterdir()
                              if c.is_dir() and not c.is_symlink() and not c.name.startswith(".")
                              and c.name not in SKIP_CONTAINER_DIRS and is_tracked(c))
        except OSError:
            return
        modules = [c for c in children if readable_module(c)]
        if level > 0 and modules:
            found.append(d)
        if level < depth:
            for c in children:
                if c not in modules:
                    walk(c, level + 1)

    walk(tree, 0)
    return found
