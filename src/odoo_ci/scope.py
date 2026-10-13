"""Which modules a project installs (its scope) and which modules depend on others."""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from .errors import ScopeError
from .manifest import ModuleInfo, is_module, module_containers, module_info


def client_modules(tree: Path, modules: tuple[str, ...] | None = None,
                   exclude: tuple[str, ...] = ()) -> list[str]:
    """Modules runbot installs for this repo: installable modules at the repo root by default."""
    if modules is not None:
        names = list(modules)
    else:
        names = [d.name for d in sorted(tree.iterdir())
                 if d.is_dir() and is_module(d) and module_info(d).installable]
    return [n for n in names if n not in exclude]


def compute_scope(roots: Iterable[str], index: dict[str, ModuleInfo]) -> list[str]:
    """Dependency closure of `roots` plus every auto_install module it triggers."""
    scope = set(dependency_closure(roots, index))

    def add(name: str) -> None:
        scope.update(dependency_closure([name], index))

    changed = True
    while changed:
        changed = False
        for name, info in sorted(index.items()):
            if name in scope or not info.installable or not info.auto_install:
                continue
            trigger = set(info.depends) if info.auto_install is True else set(info.auto_install)
            if trigger <= scope:
                add(name)
                changed = True
    return sorted(scope)


def dependency_closure(roots: Iterable[str], index: dict[str, ModuleInfo]) -> list[str]:
    """`base`, `roots` and everything they depend on, directly or not (no auto_install)."""
    scope: set[str] = set()

    def add(name: str, chain: list[str]) -> None:
        if name in scope:
            return
        info = index.get(name)
        if info is None or not info.installable:
            raise ScopeError(f"module {name!r} (required by {' -> '.join(chain)}) "
                             "is not available or not installable")
        scope.add(name)
        for dep in info.depends:
            add(dep, [*chain, dep])

    for root in ["base", *roots]:
        add(root, [root])
    return sorted(scope)


def dependents(changed: set[str], candidates: Iterable[str],
               index: dict[str, ModuleInfo]) -> set[str]:
    """Candidates that are in `changed` or depend on one of them, directly or not."""
    memo: dict[str, bool] = {}

    def hits(name: str, seen: frozenset[str]) -> bool:
        if name in memo:
            return memo[name]
        if name in changed:
            memo[name] = True
            return True
        info = index.get(name)
        if info is None or name in seen:
            return False
        result = any(hits(dep, seen | {name}) for dep in info.depends)
        memo[name] = result
        return result

    return {c for c in candidates if hits(c, frozenset())}


def modules_to_install(roots: Iterable[str], index: dict[str, ModuleInfo],
                       installed: set[str]) -> list[str]:
    """Modules prepare passes to `-i`: what the client modules need that the template lacks.

    auto_install modules are left to Odoo, as on runbot (`-i <client modules>`): Odoo 18+
    skips country-specific ones unless a company is in one of their countries, which
    compute_scope cannot know.
    """
    return sorted(set(dependency_closure(roots, index)) - installed)


def scope_added(head_scope: Iterable[str], base_scope: Iterable[str], installed: set[str]) -> list[str]:
    """Modules the change may add to the template: an upper bound of what prepare installs.

    compute_scope over-approximates auto_install, so the scope computed at base is
    subtracted too: the template already holds Odoo's own decision for those.
    """
    return sorted(set(head_scope) - set(base_scope) - installed)


def submodule_only_deps(roots: Iterable[str], tree: Path,
                        index: dict[str, ModuleInfo]) -> list[tuple[str, str, str]]:
    """Dependencies of the scope that only a submodule of `tree` provides.

    Returns (missing module, needed by, submodule path relative to tree). Runbot does not mount client
    submodules, so its install fails on these.
    """
    provided: dict[str, tuple[str, ModuleInfo]] = {}
    for container in module_containers(tree):
        for child in sorted(container.iterdir()):
            if child.is_dir() and is_module(child) and child.name not in provided:
                provided[child.name] = (container.relative_to(tree).as_posix(), module_info(child))
    found: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    todo = list(roots)
    while todo:
        name = todo.pop(0)
        if name in seen:
            continue
        seen.add(name)
        info = index.get(name) or (provided[name][1] if name in provided else None)
        if info is None:
            continue
        for dep in info.depends:
            if dep not in index and dep in provided and (dep, name, provided[dep][0]) not in found:
                found.append((dep, name, provided[dep][0]))
            todo.append(dep)
    return found
