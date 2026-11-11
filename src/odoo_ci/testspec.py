"""Odoo --test-tags specs, and mapping changed paths to modules."""
from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

from .index import ModuleIndex
from .manifest import CONTAINER_DEPTH, ModuleInfo


TAGGABLE = re.compile(r"\w+")  # a module name Odoo's TagsSelector accepts in --test-tags


def specs_for_modules(modules) -> list[str]:
    """`/m` for each module Odoo can name in --test-tags. Another one (a folder `psae-x`) is logged as
    `Invalid tag` at every module load and selects nothing: it gets no spec (see `untaggable`, and
    `runbot_invalid_tags` for the one error runbot shows)."""
    return [f"/{m}" for m in modules if TAGGABLE.fullmatch(m)]


def runbot_invalid_tags(version: str, modules) -> list[str]:
    """The `Invalid tag` ERROR psxrunbot's post_install build logs for these client modules: from
    17.0 it names every module on the addons path (`/<module>`, runbot-builds-2026-10-21.md), and
    Odoo rejects a name that is not `\\w+`. An ERROR line makes the build red. odoo-ci reports it
    once per run (Odoo itself logs it at every module load), with Odoo's message."""
    major = re.search(r"\d+", version)
    if major is None or int(major.group()) < 17:
        return []
    return [f"Invalid tag /{m}" for m in sorted(modules) if not TAGGABLE.fullmatch(m)]


def untaggable(modules, index: Mapping[str, ModuleInfo]) -> tuple[list[str], list[str]]:
    """The modules Odoo cannot name in --test-tags, and those of them with a `tests` folder: their
    post_install tests never run in odoo-ci (runbot's post_install build names no module and runs
    them). Their at_install tests run in a full run's fresh-database part, which names no module."""
    names = sorted(m for m in modules if not TAGGABLE.fullmatch(m))
    return names, [m for m in names if m in index and (index[m].path / "tests").is_dir()]


def specs_without_modules(specs: list[str], modules: set[str]) -> list[str]:
    """`specs` minus those naming one of `modules` (`/m`, `/m:Class.method`); tags are kept."""
    return [s for s in specs if not (s.startswith("/") and s[1:].split(":")[0] in modules)]


def worker_tags(specs: list[str], exclude: tuple[str, ...]) -> str:
    """--test-tags for a post_install worker, like runbot's post_install build. In every mode:
    at_install tests only run on a fresh database (runner.at_install_plan)."""
    return ",".join(["-at_install", *specs, *exclude])


def at_install_tags(specs: list[str] | None, exclude: tuple[str, ...]) -> str:
    """--test-tags for at_install tests while installing on a fresh database: `specs`, or every
    at_install test when None."""
    return ",".join([*(specs or ()), "-post_install", *exclude])


# one --test-tags item that names a module: [tag]/module[:Class[.method]]
SPEC = re.compile(r"^\w*/(?P<module>\w+)(?::(?P<klass>\w+))?(?:\.\w+)?$")


def _items(specs: list[str]) -> list[str]:
    return [item for spec in specs for item in spec.split(",") if item]


def specs_within(specs: list[str], modules: set[str]) -> tuple[list[str], set[str]]:
    """`specs` without their inclusion items naming a module outside `modules` (`/m`, `/m:K`,
    `tag/m`), comma lists kept item by item; a spec left without inclusion items is dropped. Also
    returns the modules dropped."""
    kept, missing = [], set()
    for spec in specs:
        items = []
        for item in spec.split(","):
            m = SPEC.match(item) if item and not item.startswith("-") else None
            if m and m["module"] not in modules:
                missing.add(m["module"])
            elif item:
                items.append(item)
        if any(not item.startswith("-") for item in items):
            kept.append(",".join(items))
    return kept, missing


def spec_modules(specs: list[str]) -> set[str]:
    """The modules the inclusion items of `specs` name."""
    return {m["module"] for item in _items(specs) if not item.startswith("-")
            if (m := SPEC.match(item))}


def at_install_specs(specs: list[str], tests: Mapping[str, ModuleIndex]) -> list[str] | None:
    """The items of `specs` that can select at_install tests, for a fresh-database part.

    An item is dropped when the static index knows its module (and class) and finds only
    post_install test classes there; what the index cannot rule out is kept. Exclusions (`-…`)
    are kept but select nothing: `[]` when no inclusion item is left. None when an inclusion
    item names no module (a raw tag), or when there are only exclusions (Odoo then selects
    every `standard` test but those): any client module may hold its tests."""
    items = _items(specs)
    if items and all(item.startswith("-") for item in items):
        return None
    kept: list[str] = []
    for item in items:
        if item.startswith("-"):
            kept.append(item)
            continue
        match = SPEC.match(item)
        if match is None:
            return None
        entry = tests.get(match["module"])
        if entry is None:
            kept.append(item)
            continue
        classes = [t for t in entry.tests if match["klass"] in (None, t.klass)]
        if (match["klass"] and not classes) or any(not t.post_install for t in classes):
            kept.append(item)
    return kept if any(not item.startswith("-") for item in kept) else []


def specs_for_failures(results: list[dict]) -> tuple[list[str], list[str]]:
    specs: list[str] = []
    warnings: list[str] = []
    for r in results:
        if r["test_id"] == "precommit":  # rerun with the run itself (runner.run_precommit)
            continue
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
