"""Files in client module folders that runbot will not see, and what they change there.

Runbot builds the pushed commit: it lists modules with `git ls-files --with-tree` and exports
the sources with `git archive` (`runbot/models/commit.py:69-136`). Untracked and ignored files do
not exist there, while odoo-ci runs Odoo on the checkout. Static reads only: manifests through
`read_manifest`, `__init__.py` files through `ast`.
"""
from __future__ import annotations

import ast
import re
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

from .errors import ScopeError
from .gitutil import untracked_files
from .manifest import MANIFEST, ModuleInfo, read_manifest

EFFECTS = ("install", "tests", "other")
GROUP_TITLES = {"install": "breaks runbot's install", "tests": "runbot's tests differ", "other": "not seen"}
SHOWN = 10  # paths per group in the warning
STORED = 100  # entries kept on the run (the warning counts them all)
NOISE_DIRS = ("__pycache__", "node_modules")
NOISE_SUFFIXES = (".pyc", ".pyo", ".swp", ".swo", "~", ".orig", ".rej")
ASSET_DIRECTIVES_WITHOUT_PATH = ("include", "remove")


@dataclass(frozen=True)
class Uncommitted:
    path: str      # relative to the repo root; an uncommitted module is "<module>/"
    ignored: bool
    effect: str    # one of EFFECTS
    why: str       # "" for "other"

    def to_json(self) -> dict:
        return asdict(self)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def is_noise(path: str) -> bool:
    """Bytecode, editor and merge leftovers, hidden files: never part of a module."""
    parts = path.split("/")
    return any(p in NOISE_DIRS or p.startswith(".") for p in parts) or path.endswith(NOISE_SUFFIXES)


def asset_matches(pattern: str, path: str) -> bool:
    """Whether an Odoo asset glob (`**` recursive, as Python's glob) matches `path`."""
    regex = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            regex.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            regex.append(".*")
            i += 2
        elif pattern[i] == "*":
            regex.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            regex.append("[^/]")
            i += 1
        else:
            regex.append(re.escape(pattern[i]))
            i += 1
    return re.fullmatch("".join(regex), path) is not None


def _closure(roots: list[str], index: dict[str, ModuleInfo]) -> dict[str, str]:
    """Every module `roots` depend on, directly or not, mapped to the root that needs it.
    Modules missing from `index` are skipped: the run reports those elsewhere."""
    needed: dict[str, str] = {}
    for root in roots:
        todo = list(index[root].depends) if root in index else []
        while todo:
            name = todo.pop()
            if name in needed:
                continue
            needed[name] = root
            if name in index:
                todo.extend(index[name].depends)
    return needed


def _relative_imports(init: Path) -> set[str]:
    """Names `from . import x` / `from .x import y` bring in; empty when the file does not parse."""
    try:
        tree = ast.parse(init.read_text(errors="replace"))
    except (OSError, SyntaxError, ValueError):
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            if node.module is None:
                names.update(alias.name for alias in node.names)
            else:
                names.add(node.module.split(".")[0])
    return names


def _manifest_refs(repo: Path, module: str) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """({path: manifest key} for `data`/`demo`, [(asset glob, bundle)]); empty when unreadable."""
    try:
        data = read_manifest(repo / module / MANIFEST)
    except (OSError, ScopeError):
        return {}, []
    files: dict[str, str] = {}
    for key in ("data", "demo"):
        for entry in data.get(key) or ():
            if isinstance(entry, str):
                files.setdefault(f"{module}/{entry.removeprefix('./')}", key)
    globs: list[tuple[str, str]] = []
    assets = data.get("assets")
    for bundle, entries in (assets.items() if isinstance(assets, dict) else ()):
        for entry in entries or ():
            if isinstance(entry, str):
                globs.append((entry.lstrip("/"), bundle))
            elif (isinstance(entry, (list, tuple)) and entry and isinstance(entry[-1], str)
                  and entry[0] not in ASSET_DIRECTIVES_WITHOUT_PATH):
                globs.append((entry[-1].lstrip("/"), bundle))
    return files, globs


def _classify(repo: Path, module: str, path: str, refs) -> tuple[str, str]:
    files, globs = refs
    if path in files:
        return "install", f"in {module}'s manifest `{files[path]}`"
    pure = PurePosixPath(path)
    in_tests = pure.parts[1:2] == ("tests",)
    if pure.suffix == ".py":
        if pure.name == "__init__.py":
            if pure.parent == PurePosixPath(module, "tests"):
                return "tests", f"Odoo loads {module}'s tests from it"
            target, importer = pure.parent.name, pure.parent.parent / "__init__.py"
        else:
            target, importer = pure.stem, pure.parent / "__init__.py"
        if importer.parent != PurePosixPath(module).parent and target in _relative_imports(repo / importer):
            return ("tests" if in_tests else "install"), f"imported by {importer}"
    for pattern, bundle in globs:
        if asset_matches(pattern, path):
            return "tests", f"in {module}'s manifest `assets` ({bundle})"
    return "other", ""


def find_uncommitted(repo: Path, roots: list[str], index: dict[str, ModuleInfo]) -> list[Uncommitted]:
    """Untracked and ignored files under the root module folders `roots` of the checkout `repo`."""
    modules = [m for m in roots if (repo / m).is_dir()]
    untracked, ignored = untracked_files(repo, [f"{m}/" for m in modules])
    ignored_set = set(ignored)
    paths = [p for p in sorted(set(untracked) | ignored_set) if not is_noise(p)]
    by_module: dict[str, list[str]] = {}
    for path in paths:
        by_module.setdefault(path.split("/", 1)[0], []).append(path)

    whole = {m for m, files in by_module.items() if f"{m}/{MANIFEST}" in files}
    needed = _closure([m for m in modules if m not in whole], index)
    found: list[Uncommitted] = []
    for module, files in by_module.items():
        if module in whole:
            manifest_ignored = f"{module}/{MANIFEST}" in ignored_set
            if module in needed:
                found.append(Uncommitted(f"{module}/", manifest_ignored, "install",
                                         f"module {module} is not committed; {needed[module]} depends on it"))
            else:
                found.append(Uncommitted(f"{module}/", manifest_ignored, "tests",
                                         f"module {module} is not committed: runbot neither installs nor tests it"))
            continue
        refs = _manifest_refs(repo, module)
        for path in files:
            effect, why = _classify(repo, module, path, refs)
            found.append(Uncommitted(path, path in ignored_set, effect, why))
    return sorted(found, key=lambda f: (EFFECTS.index(f.effect), f.path))


def stored_json(found: list[Uncommitted]) -> list[dict]:
    """What a run keeps: the first STORED entries, which come most important first."""
    return [f.to_json() for f in found[:STORED]]


def _item(f: Uncommitted) -> str:
    notes = [n for n in (f.why, "ignored by .gitignore" if f.ignored else "") if n]
    return f"{f.path} ({', '.join(notes)})" if notes else f.path


def uncommitted_warning(found: list[Uncommitted]) -> str | None:
    """One run warning listing `found` by effect; None when there is nothing."""
    if not found:
        return None
    n = len(found)
    header = (f"runbot will not see {_plural(n, 'path')} that {'is' if n == 1 else 'are'} not committed "
              "(it tests the pushed commit):")
    lines = [header]
    for effect in EFFECTS:
        group = [f for f in found if f.effect == effect]
        if not group:
            continue
        text = ", ".join(_item(f) for f in group[:SHOWN])
        if len(group) > SHOWN:
            text += f", … and {len(group) - SHOWN} more"
        lines.append(f"{GROUP_TITLES[effect]}: {text}")
    lines.append("fix: `git add` them (ignored files need `git add -f`), or test what runbot sees with "
                 "`odoo-ci run --committed`")
    return "\n  ".join(lines)
