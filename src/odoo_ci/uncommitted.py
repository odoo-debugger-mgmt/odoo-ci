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
from .gitutil import export_ignored, tracked_files, untracked_files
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
    export_ignored: bool = False  # committed, but `git archive` leaves it out (.gitattributes)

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


REFERENCE_SUFFIXES = (".py", ".xml", ".js", ".csv", ".scss", ".css")


PATH_TOKEN = re.compile(r"(?<![\w.-])[\w.-]*(?:/[\w.-]+)+")


def _module_references(repo: Path, module: str) -> dict[str, str]:
    """The paths the module's committed text files name, relative to the module (`m/data/x.csv`,
    `/m/static/x.png`, `./data/x.csv` and `data/x.csv` all give `data/x.csv`), mapped to the first file
    naming them. Read once per module: a lookup is then a dictionary hit."""
    refs: dict[str, str] = {}
    for name in tracked_files(repo, [f"{module}/"]):
        if not name.endswith(REFERENCE_SUFFIXES):
            continue
        try:
            text = (repo / name).read_text(errors="replace")
        except OSError:
            continue
        for token in PATH_TOKEN.findall(text):
            token = token.removeprefix("./").lstrip("/")
            token = token.removeprefix(f"{module}/")
            refs.setdefault(token.rstrip("."), name)
    return refs


def _classify(repo: Path, module: str, path: str, refs) -> tuple[str, str]:
    files, globs = refs[:2]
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
    where = refs[2]().get(path.split("/", 1)[1])
    if where and where != path:
        return "tests", f"referenced in {where}"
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
    cached: dict[str, tuple] = {}

    def module_refs(module: str) -> tuple:  # manifest references and code references, once per module
        if module not in cached:
            cached[module] = (*_manifest_refs(repo, module), _lazy_references(repo, module))
        return cached[module]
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
        refs = module_refs(module)
        for path in files:
            effect, why = _classify(repo, module, path, refs)
            found.append(Uncommitted(path, path in ignored_set, effect, why))
    committed = [p for p in tracked_files(repo, [f"{m}/" for m in modules if m not in whole]) if not is_noise(p)]
    dropped = export_ignored(repo, committed)
    gone = {path[:-1] for path in dropped if path.endswith("/") and "/" not in path[:-1]}  # whole modules
    needed_by = _closure([m for m in modules if m not in whole and m not in gone], index)
    for module in sorted(gone):
        effect, why = (("install", f"module {module} is not exported (export-ignore); {needed_by[module]} depends on it")
                       if module in needed_by else
                       ("tests", f"module {module} is not exported (export-ignore): runbot neither installs nor tests it"))
        found.append(Uncommitted(f"{module}/", False, effect, why, export_ignored=True))
    for path in sorted(p for p in dropped if not p.endswith("/") and p.split("/", 1)[0] not in gone):
        effect, why = _classify(repo, path.split("/", 1)[0], path, module_refs(path.split("/", 1)[0]))
        found.append(Uncommitted(path, False, effect, why, export_ignored=True))
    return sorted(found, key=lambda f: (EFFECTS.index(f.effect), f.path))


def _lazy_references(repo: Path, module: str):
    """The module's references (`_module_references`), read on first use: most paths never need them."""
    cache: list[dict[str, str]] = []

    def get() -> dict[str, str]:
        if not cache:
            cache.append(_module_references(repo, module))
        return cache[0]
    return get


def stored_json(found: list[Uncommitted]) -> list[dict]:
    """What a run keeps: the first STORED entries, which come most important first."""
    return [f.to_json() for f in found[:STORED]]


def _item(f: Uncommitted) -> str:
    notes = [n for n in (f.why, "ignored by .gitignore" if f.ignored else "",
                         "export-ignore in .gitattributes" if f.export_ignored else "") if n]
    return f"{f.path} ({', '.join(notes)})" if notes else f.path


def uncommitted_warning(found: list[Uncommitted]) -> str | None:
    """One run warning listing `found` by effect; None when there is nothing."""
    if not found:
        return None
    n = len(found)
    exported = sum(1 for f in found if f.export_ignored)
    if not exported:
        why = f"that {'is' if n == 1 else 'are'} not committed (it tests the pushed commit)"
    elif exported == n:
        why = "that git archive leaves out (export-ignore in .gitattributes; runbot exports the commit with it)"
    else:
        why = "not committed, or that git archive leaves out (export-ignore in .gitattributes)"
    header = f"runbot will not see {_plural(n, 'path')} {why}:"
    lines = [header]
    for effect in EFFECTS:
        group = [f for f in found if f.effect == effect]
        if not group:
            continue
        text = ", ".join(_item(f) for f in group[:SHOWN])
        if len(group) > SHOWN:
            text += f", … and {len(group) - SHOWN} more"
        lines.append(f"{GROUP_TITLES[effect]}: {text}")
    fixes = []
    if exported < n:
        fixes.append("`git add` them (ignored files need `git add -f`)")
    if exported:
        fixes.append("remove `export-ignore` for the ones .gitattributes leaves out")
    lines.append(f"fix: {', and '.join(fixes)}, or test what runbot sees with `odoo-ci run --committed`")
    return "\n  ".join(lines)
