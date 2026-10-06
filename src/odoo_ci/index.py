"""Static index of Odoo modules: the models each module defines or extends, and its test
classes with their tags and the model names they mention.

Built from the AST only (Odoo and client code are never imported). Standard modules are
cached per source snapshot; client modules are indexed on every run (they are few and change).
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from .manifest import ModuleInfo

INDEX_VERSION = 1
DEFAULT_TAGS = frozenset({"standard", "at_install"})
DOTTED = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
SKIP_DIRS = {"tests", "migrations", "upgrades", "static", "__pycache__"}
BROWSER_CALLS = ("start_tour(", "browser_js(")


@dataclass(frozen=True)
class TestClass:
    module: str
    klass: str
    post_install: bool
    standard: bool
    browser: bool
    models: tuple[str, ...]


@dataclass(frozen=True)
class ModuleIndex:
    name: str
    models: tuple[str, ...]
    tests: tuple[TestClass, ...]
    notes: tuple[str, ...] = ()


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [v for v in value if isinstance(v, str)]
    return []


def model_names(node: ast.ClassDef) -> list[str]:
    """Models a class defines (`_name`) or, when it has no `_name`, extends (`_inherit`)."""
    name, inherit = None, []
    for stmt in node.body:
        if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)):
            continue
        try:
            value = ast.literal_eval(stmt.value)
        except (ValueError, TypeError, SyntaxError):
            continue
        if stmt.targets[0].id == "_name" and isinstance(value, str):
            name = value
        elif stmt.targets[0].id == "_inherit":
            inherit = _strings(value)
    return [name] if name else inherit


def _parse(path: Path, notes: list[str]) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(errors="replace"), filename=str(path))
    except SyntaxError as e:
        notes.append(f"cannot parse {path}: {e.msg} (line {e.lineno})")
        return None


def _test_files(package: Path) -> list[Path]:
    """Files Odoo would load: what tests/__init__.py imports with `from . import …`."""
    init = package / "__init__.py"
    if not init.is_file():
        return []
    try:
        tree = ast.parse(init.read_text(errors="replace"))
    except SyntaxError:
        return []
    files: list[Path] = []
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom) or node.level != 1:
            continue
        targets = [node.module] if node.module else [alias.name for alias in node.names]
        for target in targets:
            path = package.joinpath(*target.split("."))
            if path.is_dir():
                files += _test_files(path)
            elif path.with_suffix(".py").is_file():
                files.append(path.with_suffix(".py"))
    return list(dict.fromkeys(files))


def _base_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _decorator_tags(node: ast.ClassDef) -> list[str]:
    tags: list[str] = []
    for deco in node.decorator_list:
        if isinstance(deco, ast.Call) and _base_name(deco.func) == "tagged":
            tags += [a.value for a in deco.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    return tags


def _test_classes(info: ModuleInfo, notes: list[str]) -> list[TestClass]:
    classes: dict[str, dict] = {}
    for path in _test_files(info.path / "tests"):
        tree = _parse(path, notes)
        if tree is None:
            continue
        source = path.read_text(errors="replace")
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            segment = ast.get_source_segment(source, node) or ""
            classes[node.name] = {
                "bases": [_base_name(b) for b in node.bases],
                "tags": _decorator_tags(node),
                "has_tests": any(isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))
                                 and s.name.startswith("test") for s in node.body),
                "browser": any(call in segment for call in BROWSER_CALLS),
                "models": {c.value for c in ast.walk(node) if isinstance(c, ast.Constant)
                           and isinstance(c.value, str) and DOTTED.match(c.value)},
            }

    resolved: dict[str, tuple] = {}

    def resolve(name: str, seen: frozenset[str]) -> tuple:
        if name in resolved:
            return resolved[name]
        data = classes[name]
        inherited, has_tests, browser, models = None, data["has_tests"], data["browser"], set(data["models"])
        for base in data["bases"]:
            if base in classes and base not in seen and base != name:
                b_tags, b_tests, b_browser, b_models = resolve(base, seen | {name})
                if inherited is None:  # Odoo reads test_tags through the MRO: first base wins
                    inherited = b_tags
                has_tests, browser = has_tests or b_tests, browser or b_browser
                models |= b_models
        tags = set(inherited if inherited is not None else DEFAULT_TAGS)
        for tag in data["tags"]:
            if tag.startswith("-"):
                tags.discard(tag[1:])
            else:
                tags.add(tag)
        resolved[name] = (frozenset(tags), has_tests, browser, frozenset(models))
        return resolved[name]

    out = []
    for name in classes:
        tags, has_tests, browser, models = resolve(name, frozenset())
        if has_tests:
            out.append(TestClass(info.name, name, "post_install" in tags, "standard" in tags,
                                 browser, tuple(sorted(models))))
    return out


def index_module(info: ModuleInfo) -> ModuleIndex:
    notes: list[str] = []
    models: set[str] = set()
    for path in sorted(info.path.rglob("*.py")):
        if SKIP_DIRS & set(path.relative_to(info.path).parts[:-1]):
            continue
        tree = _parse(path, notes)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                models.update(model_names(node))
    return ModuleIndex(info.name, tuple(sorted(models)), tuple(_test_classes(info, notes)), tuple(notes))


def index_cache_dir(data_dir: Path, version: str, shas: dict[str, str]) -> Path:
    digest = hashlib.sha256(json.dumps(shas, sort_keys=True).encode()).hexdigest()[:16]
    return data_dir / "index" / f"{version}-{digest}-v{INDEX_VERSION}"


def _from_json(data: dict) -> ModuleIndex:
    return ModuleIndex(data["name"], tuple(data["models"]),
                       tuple(TestClass(**{**t, "models": tuple(t["models"])}) for t in data["tests"]),
                       tuple(data["notes"]))


def load_index(modules: dict[str, ModuleInfo], cache_dir: Path | None,
               cacheable: Callable[[ModuleInfo], bool]) -> dict[str, ModuleIndex]:
    out: dict[str, ModuleIndex] = {}
    for name, info in modules.items():
        path = cache_dir / f"{name}.json" if cache_dir is not None and cacheable(info) else None
        if path is not None and path.exists():
            try:
                out[name] = _from_json(json.loads(path.read_text()))
                continue
            except (ValueError, KeyError, TypeError):
                pass  # unreadable cache entry: rebuild it
        index = index_module(info)
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(asdict(index)))
            tmp.replace(path)
        out[name] = index
    return out
