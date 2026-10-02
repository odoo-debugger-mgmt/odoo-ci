"""Odoo module manifests and addons-directory indexing."""
from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from .errors import ScopeError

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


def module_containers(tree: Path) -> list[Path]:
    """Sub-directories of a client repo that hold modules (typically git submodules)."""
    return [
        d for d in sorted(tree.iterdir())
        if d.is_dir() and not d.name.startswith(".") and not is_module(d)
        and any(c.is_dir() and is_module(c) for c in d.iterdir())
    ]
