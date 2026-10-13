"""Odoo --test-tags specs, and mapping changed paths to modules."""
from __future__ import annotations

from pathlib import Path

from .manifest import CONTAINER_DEPTH, ModuleInfo


def specs_for_modules(modules) -> list[str]:
    return [f"/{m}" for m in modules]


def specs_without_modules(specs: list[str], modules: set[str]) -> list[str]:
    """`specs` minus those naming one of `modules` (`/m`, `/m:Class.method`); tags are kept."""
    return [s for s in specs if not (s.startswith("/") and s[1:].split(":")[0] in modules)]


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
    """The module a repo-relative path belongs to: at the repo root or in a container
    up to CONTAINER_DEPTH deep (`psae-internal/x/...`, `odoo-ps/psae-internal/x/...`)."""
    parts = Path(path).parts
    for i, name in enumerate(parts[:CONTAINER_DEPTH + 1]):
        info = index.get(name)
        if info is not None and info.path == tree.joinpath(*parts[:i + 1]):
            return name
    return None


def changed_modules(paths: list[str], tree: Path, index: dict[str, ModuleInfo]) -> list[str]:
    """Modules of the client tree touched by `paths` (relative to the repo root)."""
    found: set[str] = set()
    for path in paths:
        module = module_for_path(path, tree, index)
        if module is not None:
            found.add(module)
            continue
        if Path(path).parts and (tree / path).is_dir():  # a submodule pointer moved
            found |= {name for name, info in index.items() if tree / path in info.path.parents}
    return sorted(found)
