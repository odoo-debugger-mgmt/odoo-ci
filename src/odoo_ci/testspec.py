"""Odoo --test-tags specs, and mapping changed paths to modules."""
from __future__ import annotations

from pathlib import Path

from .manifest import ModuleInfo


def specs_for_modules(modules) -> list[str]:
    return [f"/{m}" for m in modules]


def worker_tags(specs: list[str], exclude: tuple[str, ...], *, at_install: bool = False) -> str:
    """--test-tags for a post_install worker, like runbot's post_install build.

    `at_install=True` (tags mode) passes the specs through without adding -at_install.
    """
    return ",".join([*([] if at_install else ["-at_install"]), *specs, *exclude])


def at_install_tags(modules, exclude: tuple[str, ...]) -> str:
    """--test-tags for at_install tests while installing: `modules`, or all when None."""
    return ",".join([*specs_for_modules(modules or ()), "-post_install", *exclude])


def specs_for_failures(results: list[dict]) -> tuple[list[str], list[str]]:
    specs: list[str] = []
    warnings: list[str] = []
    for r in results:
        if r["module"] is None:
            warnings.append(f"cannot rerun {r['test_id']} on its own; rerun its module or do a full run")
            continue
        if not r["klass"]:  # e.g. a log error outside any test: rerun the whole module
            spec = f"/{r['module']}"
        elif r["method"] in ("setUpClass", "tearDownClass") or not r["method"]:
            spec = f"/{r['module']}:{r['klass']}"
        else:
            spec = f"/{r['module']}:{r['klass']}.{r['method']}"
        if spec not in specs:
            specs.append(spec)
    return specs, warnings


def module_for_path(path: str, tree: Path, index: dict[str, ModuleInfo]) -> str | None:
    """The client module a repo-relative path belongs to (repo root or one container deep)."""
    parts = Path(path).parts
    if not parts:
        return None
    first = parts[0]
    if first in index and index[first].path.parent == tree:
        return first
    if len(parts) >= 2 and parts[1] in index and index[parts[1]].path.parent == tree / first:
        return parts[1]
    return None


def changed_modules(paths: list[str], tree: Path, index: dict[str, ModuleInfo]) -> list[str]:
    """Modules of the client tree touched by `paths` (relative to the repo root)."""
    found: set[str] = set()
    for path in paths:
        module = module_for_path(path, tree, index)
        if module is not None:
            found.add(module)
            continue
        parts = Path(path).parts
        if len(parts) == 1 and (tree / parts[0]).is_dir():  # a submodule pointer moved
            found |= {name for name, info in index.items() if info.path.parent == tree / parts[0]}
    return sorted(found)
