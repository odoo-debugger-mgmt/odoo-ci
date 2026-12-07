"""Static index of Odoo modules: the models each module defines or extends, and its test
classes with their tags and the model names they mention.

Built from the AST only (Odoo and client code are never imported). Standard modules are
cached per source snapshot; client modules are indexed on every run (they are few and change).
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import threading
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .manifest import ModuleInfo

INDEX_VERSION = 6
DEFAULT_TAGS = frozenset({"standard", "at_install"})
DOTTED = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
SKIP_DIRS = {"tests", "migrations", "upgrades", "static", "__pycache__"}
BROWSER_CALLS = ("start_tour(", "browser_js(")
ORM_CLASSES = {"BaseModel", "Model", "AbstractModel", "TransientModel"}


@dataclass(frozen=True)
class TestClass:
    module: str
    klass: str
    post_install: bool
    standard: bool
    browser: bool
    models: tuple[str, ...]
    forms: bool = False  # opens a form (`Form(`): what a view change can break
    calls: tuple[str, ...] = ()  # methods it calls on self/cls: a helper may open the form (form_helpers)
    tests: int = 0  # test methods, inherited ones included: a first-run weight for sharding


@dataclass(frozen=True)
class ModelDecl:
    """What one class adds to one model: its fields, its methods, the mixins it inherits."""
    model: str
    fields: tuple[str, ...]
    methods: tuple[str, ...]
    parents: tuple[str, ...]
    delegates: tuple[str, ...] = ()  # `_inherits`: models whose fields it reads through a Many2one
    stored_computes: tuple[str, ...] = ()  # compute methods of its stored fields


@dataclass(frozen=True)
class ModuleIndex:
    name: str
    models: tuple[str, ...]
    tests: tuple[TestClass, ...]
    notes: tuple[str, ...] = ()
    decls: tuple[ModelDecl, ...] = ()
    form_helpers: tuple[str, ...] = ()  # non-test methods in its tests/ that open a form (`Form(`)
    reports: tuple[str, ...] = ()  # models it declares a report on (`ir.actions.report`)
    views: tuple[tuple[str, str], ...] = ()  # (module.xmlid, model) of its views that name a model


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


def inherit_names(node: ast.ClassDef) -> list[str]:
    """The models a class lists in `_inherit`."""
    for stmt in node.body:
        if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id == "_inherit"):
            try:
                return _strings(ast.literal_eval(stmt.value))
            except (ValueError, TypeError, SyntaxError):
                return []
    return []


FIELD_CLASSES = frozenset({
    "Boolean", "Integer", "Float", "Monetary", "Char", "Text", "Html", "Date", "Datetime", "Binary", "Image",
    "Selection", "Reference", "Many2one", "Many2oneReference", "One2many", "Many2many", "Json", "Properties",
    "PropertiesDefinition", "Id"})


def imported_field_classes(tree: ast.Module) -> frozenset[str]:
    """The names a file binds to field classes: `from odoo.fields import Char` (or `Char as C`, or
    Odoo's own `from .fields import …`): only those make a bare `Char(...)` a field."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[-1].startswith("fields"):
            if any(alias.name == "*" for alias in node.names):
                names.update(FIELD_CLASSES)
            names.update(alias.asname or alias.name for alias in node.names if alias.name in FIELD_CLASSES)
    return frozenset(names)


def field_call(value, names: frozenset[str] = FIELD_CLASSES) -> ast.Call | None:
    """`fields.Char(...)`, or `Char(...)` with `Char` among `names` (the file's imports from
    odoo.fields, see imported_field_classes): a field declaration."""
    if not isinstance(value, ast.Call):
        return None
    func = value.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "fields":
        return value
    if isinstance(func, ast.Name) and func.id in names:
        return value
    return None


def class_members(node: ast.ClassDef, names: frozenset[str] = FIELD_CLASSES) -> tuple[list[str], list[str]]:
    """Field names (`x = fields.X(...)`) and method names a class body declares."""
    field_names, methods = [], []
    for stmt in node.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            methods.append(stmt.name)
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):  # 19.0 annotates: `x: Model = fields.X()`
            target = stmt.targets[0] if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 else (
                stmt.target if isinstance(stmt, ast.AnnAssign) else None)
            value = stmt.value
            if isinstance(target, ast.Name) and field_call(value, names) is not None:
                field_names.append(target.id)
    return field_names, methods


def delegated_models(node: ast.ClassDef) -> list[str]:
    """The models of a class's `_inherits = {"res.partner": "partner_id"}`."""
    for stmt in node.body:
        if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id == "_inherits"):
            try:
                value = ast.literal_eval(stmt.value)
            except (ValueError, TypeError, SyntaxError):
                return []
            return sorted(k for k in value if isinstance(k, str)) if isinstance(value, dict) else []
    return []


def stored_computes(node: ast.ClassDef, names: frozenset[str] = FIELD_CLASSES) -> list[str]:
    """Compute methods (`compute="_m"`) of the fields a class declares with `store=True`."""
    found = []
    for stmt in node.body:
        call = field_call(getattr(stmt, "value", None), names)
        if call is None:
            continue
        kw = {k.arg: k.value for k in call.keywords}
        compute, store = kw.get("compute"), kw.get("store")
        if (isinstance(compute, ast.Constant) and isinstance(compute.value, str)
                and isinstance(store, ast.Constant) and store.value is True):
            found.append(compute.value)
    return found


def _model_decls(node: ast.ClassDef, names: frozenset[str] = FIELD_CLASSES) -> list[ModelDecl]:
    field_names, methods = class_members(node, names)
    inherit = inherit_names(node)
    delegates = delegated_models(node)
    computes = tuple(sorted(set(stored_computes(node, names))))
    return [ModelDecl(model, tuple(sorted(field_names)), tuple(sorted(methods)),
                      tuple(sorted(set(inherit) - {model})), tuple(d for d in delegates if d != model), computes)
            for model in model_names(node)]


# fields the ORM's metaclass adds to every model (`_add_magic_fields`), not declared in BaseModel's body
MAGIC_FIELDS = frozenset({"id", "display_name", "create_uid", "create_date", "write_uid", "write_date"})


def orm_members(odoo_src: Path) -> frozenset[str]:
    """Names every model inherits from the ORM: overriding one is never an own addition."""
    names: set[str] = set(MAGIC_FIELDS)
    for path in [odoo_src / "odoo" / "models.py", *sorted((odoo_src / "odoo" / "orm").glob("*.py"))]:
        if not path.is_file():
            continue
        try:
            tree = ast.parse(path.read_text(errors="replace"))
        except SyntaxError:
            continue
        imported = imported_field_classes(tree)
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name in ORM_CLASSES:
                field_names, methods = class_members(node, imported)
                names.update(field_names, methods)
    return frozenset(names)


@dataclass(frozen=True)
class Members:
    """Who declares which field or method on which model: tells an override from an own addition."""
    by_model: dict[str, dict[str, frozenset[str]]]  # model -> module -> field and method names
    parents: dict[str, frozenset[str]]  # model -> mixins it inherits and models it delegates to
    orm: frozenset[str]
    computes: dict[str, dict[str, frozenset[str]]] = field(default_factory=dict)  # model -> module -> stored computes

    def stored_compute(self, model: str, name: str, module: str) -> bool:
        """Whether a stored field of `model` (or of a model it inherits) is computed by `name`, declared
        in another module or another class of this one: overriding it recomputes stored values (any
        method name). A class's own fields are decided before (changes._computed_fields)."""
        return any(name in names for current in self._lineage(model)
                   for names in self.computes.get(current, {}).values())

    def _lineage(self, model: str) -> list[str]:
        seen: list[str] = []
        todo = [model]
        while todo:
            current = todo.pop()
            if current not in seen:
                seen.append(current)
                todo.extend(self.parents.get(current, ()))
        return seen

    def defined_elsewhere(self, model: str, name: str, module: str) -> bool:
        """Whether `name` exists on `model` without `module`: in another module, a mixin, the `base`
        model or the ORM."""
        if name in self.orm:
            return True
        seen: set[str] = set()
        todo = [model, "base"]  # every model inherits the `base` model (`_inherit = 'base'` extends it)
        while todo:
            current = todo.pop()
            if current in seen:
                continue
            seen.add(current)
            if any(name in names for mod, names in self.by_model.get(current, {}).items() if mod != module):
                return True
            todo.extend(self.parents.get(current, ()))
        return False


def model_members(tests: dict[str, ModuleIndex], orm: frozenset[str]) -> Members:
    by_model: dict[str, dict[str, set[str]]] = {}
    parents: dict[str, set[str]] = {}
    computes: dict[str, dict[str, set[str]]] = {}
    for module, entry in tests.items():
        for decl in entry.decls:
            by_model.setdefault(decl.model, {}).setdefault(module, set()).update(decl.fields, decl.methods)
            parents.setdefault(decl.model, set()).update(decl.parents, decl.delegates)
            computes.setdefault(decl.model, {}).setdefault(module, set()).update(decl.stored_computes)
    return Members({model: {mod: frozenset(names) for mod, names in mods.items()}
                    for model, mods in by_model.items()},
                   {model: frozenset(p) for model, p in parents.items()}, orm,
                   {model: {mod: frozenset(names) for mod, names in mods.items()} for model, mods in computes.items()})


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
                "names": {s.name for s in node.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))
                          and s.name.startswith("test")},
                "browser": any(call in segment for call in BROWSER_CALLS),
                "forms": any(isinstance(c, ast.Call) and _base_name(c.func) == "Form" for c in ast.walk(node)),
                "calls": {c.func.attr for c in ast.walk(node) if isinstance(c, ast.Call)
                          and isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name)
                          and c.func.value.id in ("self", "cls")},
                "models": {c.value for c in ast.walk(node) if isinstance(c, ast.Constant)
                           and isinstance(c.value, str) and DOTTED.match(c.value)},
            }

    resolved: dict[str, tuple] = {}

    def resolve(name: str, seen: frozenset[str]) -> tuple:
        if name in resolved:
            return resolved[name]
        data = classes[name]
        inherited, names, browser, models = None, set(data["names"]), data["browser"], set(data["models"])
        forms, calls = data["forms"], set(data["calls"])
        for base in data["bases"]:
            if base in classes and base not in seen and base != name:
                b_tags, b_names, b_browser, b_models, b_forms, b_calls = resolve(base, seen | {name})
                if inherited is None:  # Odoo reads test_tags through the MRO: first base wins
                    inherited = b_tags
                names |= b_names
                browser, forms = browser or b_browser, forms or b_forms
                models |= b_models
                calls |= b_calls
        tags = set(inherited if inherited is not None else DEFAULT_TAGS)
        for tag in data["tags"]:
            if tag.startswith("-"):
                tags.discard(tag[1:])
            else:
                tags.add(tag)
        resolved[name] = (frozenset(tags), frozenset(names), browser, frozenset(models), forms, frozenset(calls))
        return resolved[name]

    out = []
    for name in classes:
        tags, names, browser, models, forms, calls = resolve(name, frozenset())
        if names:
            out.append(TestClass(info.name, name, "post_install" in tags, "standard" in tags,
                                 browser, tuple(sorted(models)), forms, tuple(sorted(calls)), len(names)))
    return out


def index_module(info: ModuleInfo) -> ModuleIndex:
    notes: list[str] = []
    models: set[str] = set()
    decls: list[ModelDecl] = []
    for path in sorted(info.path.rglob("*.py")):
        if SKIP_DIRS & set(path.relative_to(info.path).parts[:-1]):
            continue
        tree = _parse(path, notes)
        if tree is None:
            continue
        names = imported_field_classes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                models.update(model_names(node))
                decls += _model_decls(node, names)
    return ModuleIndex(info.name, tuple(sorted(models)), tuple(_test_classes(info, notes)), tuple(notes),
                       tuple(decls), _form_helpers(info), *_xml_facts(info))


def _xml_facts(info: ModuleInfo) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
    """From the module's data files: the models it declares a report on (`<record
    model="ir.actions.report">` with a `model` field, or the old `<report model="…"/>`), and its views
    that name a model, by full xml id (an inherited view without `model` resolves through them)."""
    found: set[str] = set()
    views: dict[str, str] = {}
    for path in sorted(info.path.rglob("*.xml")):
        if SKIP_DIRS & set(path.relative_to(info.path).parts[:-1]):
            continue
        try:
            root = ET.fromstring(path.read_bytes())
        except ET.ParseError:
            continue
        for el in root.iter():
            if el.tag == "report" and el.get("model"):
                found.add(el.get("model"))
            elif el.tag == "record" and el.get("model") in ("ir.actions.report", "ir.ui.view"):
                model = next((f.text for f in el.findall("field") if f.get("name") == "model"), None)
                if not (model and model.strip()):
                    continue
                if el.get("model") == "ir.actions.report":
                    found.add(model.strip())
                elif el.get("id"):
                    xmlid = el.get("id") if "." in el.get("id") else f"{info.name}.{el.get('id')}"
                    views[xmlid] = model.strip()
    return tuple(sorted(found)), tuple(sorted(views.items()))


def _form_helpers(info: ModuleInfo) -> tuple[str, ...]:
    """Non-test functions in any file under tests/ (imported or not: a common.py other modules'
    tests inherit from) whose body opens a form, e.g. account's `init_invoice`."""
    found: set[str] = set()
    for path in sorted((info.path / "tests").rglob("*.py")):
        tree = _parse(path, [])
        if tree is None:
            continue
        for node in ast.walk(tree):
            if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("test")
                    and any(isinstance(c, ast.Call) and _base_name(c.func) == "Form" for c in ast.walk(node))):
                found.add(node.name)
    return tuple(sorted(found))


def index_cache_dir(data_dir: Path, version: str, shas: dict[str, str]) -> Path:
    digest = hashlib.sha256(json.dumps(shas, sort_keys=True).encode()).hexdigest()[:16]
    return data_dir / "index" / f"{version}-{digest}-v{INDEX_VERSION}"


def _from_json(data: dict) -> ModuleIndex:
    return ModuleIndex(data["name"], tuple(data["models"]),
                       tuple(TestClass(**{**t, "models": tuple(t["models"]), "calls": tuple(t["calls"])})
                             for t in data["tests"]),
                       tuple(data["notes"]),
                       tuple(ModelDecl(d["model"], tuple(d["fields"]), tuple(d["methods"]), tuple(d["parents"]),
                                       tuple(d["delegates"]), tuple(d["stored_computes"]))
                             for d in data["decls"]),
                       tuple(data["form_helpers"]), tuple(data["reports"]),
                       tuple(tuple(view) for view in data["views"]))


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
            tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")  # two lanes at once
            tmp.write_text(json.dumps(asdict(index)))
            tmp.replace(path)
        out[name] = index
    return out
