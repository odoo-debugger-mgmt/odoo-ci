"""What a diff changes, in Odoo terms: modules, models, views, access rules, assets, manifests."""
from __future__ import annotations

import ast
import csv
import io
import re
import tokenize
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .gitutil import git, show_file
from .index import FIELD_CLASSES, Members, field_call, imported_field_classes, inherit_names, model_names
from .manifest import ModuleInfo
from .testspec import changed_modules, module_for_path

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.M)
JS_IMPORT = re.compile(r"""(?:from|import)\s+["']@(\w+)/""")
IDENTIFIER = re.compile(r"[A-Za-z_]\w*")
BLAST_METHODS = {"create", "write", "unlink"}
ASSET_SUFFIXES = {".js", ".scss", ".css", ".xml"}
NOT_MODEL_CODE = {"tests", "migrations", "upgrades"}
PARSE_ERRORS = (SyntaxError, ValueError, ET.ParseError, csv.Error, UnicodeDecodeError)
ORM_HOOK_DECORATORS = {"constrains", "onchange", "ondelete", "autovacuum"}  # called by the ORM itself
QUIET_ATTRS = {"_name", "_description"}  # declaring a model changes nothing for other modules
# fields the ORM gives a meaning to: adding one changes what every search, check or form of the model does
ORM_MEANINGFUL_FIELDS = {"active", "company_id", "name", "currency_id", "parent_id"}


@dataclass
class ChangeSet:
    modules: list[str] = field(default_factory=list)
    touched: dict[str, list[str]] = field(default_factory=dict)
    blast: dict[str, list[str]] = field(default_factory=dict)
    additive: dict[str, list[str]] = field(default_factory=dict)
    views: list[str] = field(default_factory=list)
    view_touched: dict[str, list[str]] = field(default_factory=dict)  # models changed only in their views
    reports: list[str] = field(default_factory=list)  # report actions and templates
    # per model, the client functions changed in its classes (path from the module's parent, qualname),
    # for the traced impact map
    functions: dict[str, set[tuple[str, str]]] = field(default_factory=dict)
    assets: list[str] = field(default_factory=list)
    patched: dict[str, list[str]] = field(default_factory=dict)
    added_deps: dict[str, list[str]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def add(self, kind: str, key: str, reason: str) -> None:
        bucket = getattr(self, kind).setdefault(key, [])
        if reason not in bucket:
            bucket.append(reason)


@dataclass(frozen=True)
class ModelContext:
    """What classification needs: who declares what, and which names the client's own code uses."""
    members: Members
    references: frozenset[str]


def analyse_changes(repo: Path, base_sha: str, paths: list[str], index: dict[str, ModuleInfo],
                    known_models: set[str], members: Members | None = None, *,
                    tree: Path | None = None, head: str | None = None,
                    view_models: dict[str, str] | None = None) -> ChangeSet:
    """`tree`: where the new files and the indexed client modules are (default: the checkout
    `repo`); `head`: the commit they come from (default: the working tree); `view_models`: model of
    each indexed view by full xml id, for inherited views that do not name their model."""
    tree = repo if tree is None else tree
    changes = ChangeSet()
    ctx = ModelContext(members, _client_references(tree, index)) if members is not None else None
    modules: set[str] = set()
    by_flat: dict[str, list[str]] = {}
    for model in known_models:
        by_flat.setdefault(model.replace(".", "_"), []).append(model)
    for path in paths:
        module = module_for_path(path, tree, index)
        if module is None:
            modules.update(changed_modules([path], tree, index))  # a moved submodule pointer
            continue
        modules.add(module)
        inner = (tree / path).relative_to(index[module].path).parts
        name = inner[-1] if inner else ""
        old = show_file(repo, base_sha, path) or None  # unstripped: leading blank lines keep line numbers
        new = (tree / path).read_text(errors="replace") if (tree / path).is_file() else None
        try:
            if inner and inner[0] == "static":
                if PurePosixPath(name).suffix in ASSET_SUFFIXES:
                    changes.assets.append(path)
                    for imported in sorted(set(JS_IMPORT.findall(new or ""))):
                        if imported != module:
                            changes.add("patched", imported, f"{path} imports @{imported}")
            elif name == "__manifest__.py":
                _manifest(changes, path, old, new)
            elif name.endswith(".py") and not NOT_MODEL_CODE & set(inner[:-1]):
                _python(changes, repo, base_sha, path, old, new, module, ctx, head=head,
                        traced_path="/".join((module, *inner)))
            elif name == "ir.model.access.csv":
                _access(changes, path, old, new, by_flat)
            elif name.endswith(".xml"):
                _xml(changes, path, old, new, by_flat, module, view_models or {})
        except PARSE_ERRORS as e:
            changes.notes.append(f"could not analyse {path}: {e}; only its module's tests are selected")
    changes.modules = sorted(modules)
    return changes


def _span(node: ast.AST) -> tuple[int, int]:
    start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
    return start, node.end_lineno or node.lineno


def _overlaps(node: ast.AST, lines: set[int]) -> bool:
    start, end = _span(node)
    return any(start <= line <= end for line in lines)


def _changed_lines(repo: Path, base_sha: str, path: str, old: str | None,
                   new: str | None, head: str | None = None) -> tuple[set[int], set[int]]:
    if old is None:
        return set(), set(range(1, len(_lines(new or "")) + 1))
    if new is None:
        return set(range(1, len(_lines(old)) + 1)), set()
    old_lines: set[int] = set()
    new_lines: set[int] = set()
    revs = (base_sha, head) if head else (base_sha,)
    for m in HUNK.finditer(git(repo, "diff", "--no-ext-diff", "--no-color", "-U0", *revs, "--", path, check=False)):
        a, b, c, d = int(m[1]), int(m[2] or 1), int(m[3]), int(m[4] or 1)
        old_lines.update(range(a, a + b))
        new_lines.update(range(c, c + d))
    return old_lines, new_lines


def _lines(text: str) -> list[str]:
    """Lines as git and the parser number them: `str.splitlines` also splits on form feeds."""
    lines = text.split("\n")
    return lines[:-1] if lines and lines[-1] == "" else lines


def _code_lines(text: str) -> set[int] | None:
    """Lines holding code: every line a token other than a comment or a line break covers (a string
    spanning lines covers each). None when the text does not tokenize: then every line counts."""
    lines: set[int] = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type not in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                                tokenize.DEDENT, tokenize.ENDMARKER):
                lines.update(range(tok.start[0], tok.end[0] + 1))
    except (tokenize.TokenError, SyntaxError):
        return None
    return lines


def _is_code(code: set[int] | None, line: int) -> bool:
    """Whether a changed line holds code (not blank, not only a comment)."""
    return code is None or line in code


def _is_required_field(value: ast.expr, names: frozenset[str] = FIELD_CLASSES) -> bool:
    call = field_call(value, names)
    return call is not None and any(k.arg == "required" and isinstance(k.value, ast.Constant)
                                    and k.value.value is True for k in call.keywords)


def _blast_reasons(node: ast.ClassDef, lines: set[int], names: frozenset[str] = FIELD_CLASSES) -> list[str]:
    reasons = []
    for stmt in node.body:
        if not _overlaps(stmt, lines):
            continue
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                stmt.name in BLAST_METHODS or stmt.name.startswith("_compute")):
            reasons.append(f"{stmt.name}() override")
        elif isinstance(stmt, ast.Assign) and _is_required_field(stmt.value, names):
            reasons.append(f"required field {getattr(stmt.targets[0], 'id', '?')}")
    return reasons


def _client_references(repo: Path, index: dict[str, ModuleInfo]) -> frozenset[str]:
    """Every name the client modules use: in Python (attributes, names, identifier strings) and in
    QWeb expressions (`t-*` attributes), which standard reports run when a client template extends them."""
    names: set[str] = set()
    for info in index.values():
        if not info.path.is_relative_to(repo):
            continue
        for path in info.path.rglob("*.xml"):
            if (NOT_MODEL_CODE | {"static"}) & set(path.relative_to(info.path).parts[:-1]):
                continue
            try:
                root = ET.fromstring(path.read_bytes())
            except ET.ParseError:
                continue
            for el in root.iter():
                for attr, value in el.attrib.items():
                    if attr.startswith("t-"):
                        names.update(IDENTIFIER.findall(value))
        for path in info.path.rglob("*.py"):
            if NOT_MODEL_CODE & set(path.relative_to(info.path).parts[:-1]):
                continue
            try:
                tree = ast.parse(path.read_text(errors="replace"))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute):
                    names.add(node.attr)
                elif isinstance(node, ast.Name):
                    names.add(node.id)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.isidentifier():
                    names.add(node.value)
    return frozenset(names)


def _target(stmt: ast.stmt) -> str | None:
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
        return stmt.targets[0].id
    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
        return stmt.target.id
    return None


def _field_call(value, names: frozenset[str] = FIELD_CLASSES) -> ast.Call | None:
    return field_call(value, names)


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _is_true(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _decorators(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    out = set()
    for deco in fn.decorator_list:
        func = deco.func if isinstance(deco, ast.Call) else deco
        if isinstance(func, ast.Attribute):
            out.add(func.attr)
        elif isinstance(func, ast.Name):
            out.add(func.id)
    return out


def _computed_fields(node: ast.ClassDef, names: frozenset[str] = FIELD_CLASSES) -> dict[str, list[tuple[str, bool | None]]]:
    """compute method -> [(field, store)] for the fields this class declares; store is None when
    the declaration does not say (a redefined field keeps the store of its first definition)."""
    out: dict[str, list[tuple[str, bool | None]]] = {}
    for stmt in node.body:
        name, call = _target(stmt), _field_call(getattr(stmt, "value", None), names)
        if name and call is not None:
            compute = _kw(call, "compute")
            if isinstance(compute, ast.Constant) and isinstance(compute.value, str):
                store = _kw(call, "store")
                out.setdefault(compute.value, []).append(
                    (name, store.value if isinstance(store, ast.Constant) and isinstance(store.value, bool)
                     else None))
    return out


def _invalid_selection_default(call: ast.Call) -> object | None:
    """The constant default of a `Selection([...], default=...)` that is not one of its keys (every
    create without a value then fails), else None."""
    if _base(call.func) != "Selection":
        return None
    selection = call.args[0] if call.args else _kw(call, "selection")
    default = _kw(call, "default")
    if not isinstance(default, ast.Constant) or default.value in (None, False):
        return None
    try:
        keys = {key for key, _label in ast.literal_eval(selection)}
    except (ValueError, TypeError, SyntaxError):
        return None  # a method name or a computed list: not checked
    return default.value if default.value not in keys else None


def _base(func: ast.expr) -> str:
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def _classify_field(name: str, call: ast.Call, cls: str, module: str, model: str,
                    ctx: ModelContext, existed: bool) -> tuple[str, str]:
    if _is_true(_kw(call, "required")):
        return "blast", f"required field {name} in {cls}"
    if _is_true(_kw(call, "store")) and (_kw(call, "compute") is not None or _kw(call, "related") is not None):
        return "blast", f"stored computed field {name} in {cls}"
    invalid = _invalid_selection_default(call)
    if invalid is not None:
        return "blast", f"invalid default {invalid!r} of {name} in {cls}"
    if ctx.members.defined_elsewhere(model, name, module):
        return "touched", f"field {name} redefined in {cls}"
    if name in ORM_MEANINGFUL_FIELDS:
        return "touched", f"field {name} changes ORM behaviour in {cls}"
    if existed and name in ctx.references:  # changed or removed under code that reads it
        return "touched", f"field {name} used by other client code, in {cls}"
    default = _kw(call, "default")
    if default is not None and not isinstance(default, ast.Constant):
        return "touched", f"field {name} with a computed default in {cls}"
    return "additive", f"own field {name} in {cls}"


def _classify_method(fn: ast.FunctionDef | ast.AsyncFunctionDef, cls: str, module: str, model: str,
                     ctx: ModelContext, computes: dict[str, list[tuple[str, bool | None]]]) -> tuple[str, str]:
    name = fn.name
    if name in BLAST_METHODS:
        return "blast", f"{name}() override in {cls}"
    computed = computes.get(name, [])
    stored = [f for f, store in computed if store is True]
    if stored:
        return "blast", f"{name}() computes stored field {', '.join(stored)} in {cls}"
    redefined = [f for f, store in computed if store is None and ctx.members.defined_elsewhere(model, f, module)]
    if redefined:  # possibly stored by its first definition
        return "blast", f"{name}() computes redefined field {', '.join(redefined)} in {cls}"
    if not computed and ctx.members.stored_compute(model, name, module):
        return "blast", f"{name}() computes a stored field declared elsewhere, in {cls}"
    if name.startswith("_compute") and not computed:
        return "blast", f"{name}() override in {cls}"  # computes a field declared elsewhere
    if computed:
        return "touched", f"{name}() computes field {', '.join(f for f, _ in computed)} in {cls}"
    hooks = _decorators(fn) & ORM_HOOK_DECORATORS
    if hooks:
        return "touched", f"@api.{sorted(hooks)[0]} {name}() in {cls}"
    if ctx.members.defined_elsewhere(model, name, module):
        return "touched", f"{name}() override in {cls}"
    if name in ctx.references:
        return "touched", f"{name}() used by other client code, in {cls}"
    return "additive", f"own method {name}() in {cls}"


def _classify(node: ast.ClassDef, lines: set[int], module: str, model: str,
              ctx: ModelContext, existed: bool, source: list[str] | None = None,
              names: frozenset[str] = FIELD_CLASSES) -> list[tuple[str, str]]:
    """(kind, reason) for each changed statement of a model class; kind is touched, blast or additive.
    `existed`: the class is the one before the change (its changed statements were changed or removed)."""
    out: list[tuple[str, str]] = []
    computes = _computed_fields(node, names)
    code_lines = _code_lines("\n".join(source)) if source is not None else None
    code = {line for line in lines if _is_code(code_lines, line)}  # a comment edited inside a method changes nothing
    for stmt in node.body:
        if not _overlaps(stmt, code):
            continue
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(_classify_method(stmt, node.name, module, model, ctx, computes))
            continue
        name = _target(stmt)
        call = _field_call(getattr(stmt, "value", None), names)
        if name and call is not None:
            out.append(_classify_field(name, call, node.name, module, model, ctx, existed))
        elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            out.append(("additive", f"docstring in {node.name}"))
        elif name in QUIET_ATTRS:
            out.append(("additive", f"{name} in {node.name}"))
        elif name == "_inherit":
            mixins = sorted(set(inherit_names(node)) - {model})
            out.append(("touched", f"{node.name} inherits {', '.join(mixins)}") if mixins
                       else ("additive", f"_inherit in {node.name}"))
        else:
            out.append(("touched", f"{name or 'class body'} changed in {node.name}"))
    if not out and source is not None:  # changed lines between statements: blank or comment lines?
        start, end = _span(node)
        between = [line for line in lines if start < line <= end and 0 < line <= len(source)]
        if between and not any(_is_code(code_lines, line) for line in between):
            return [("additive", f"comments or blank lines in {node.name}")]
    return out or [("touched", f"class {node.name}")]


def _python(changes: ChangeSet, repo: Path, base_sha: str, path: str, old: str | None,
            new: str | None, module: str | None = None, ctx: ModelContext | None = None, *,
            head: str | None = None, traced_path: str | None = None) -> None:
    old_lines, new_lines = _changed_lines(repo, base_sha, path, old, new, head)
    trees: dict[str, ast.Module | None] = {}
    for text, lines, side in ((old, old_lines, "before"), (new, new_lines, "after")):
        trees[side] = None
        if not text:
            continue
        try:
            trees[side] = ast.parse(text)
        except SyntaxError as e:
            if lines:
                changes.notes.append(f"cannot parse {path} ({side} the change): {e.msg} (line {e.lineno}); "
                                     "only its module's tests are selected")
    rebased: set[str] = set()
    if ctx is not None and trees["before"] is not None and trees["after"] is not None:
        _retargeted(trees["before"], trees["after"], old_lines, new_lines)
        rebased = _rebased(trees["before"], trees["after"])
    for tree, lines, side in ((trees["before"], old_lines, "before"), (trees["after"], new_lines, "after")):
        if tree is None or not lines:
            continue
        names = imported_field_classes(tree)
        qualnames = _class_qualnames(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or not _overlaps(node, lines):
                continue
            for model in model_names(node):
                if ctx is None:  # no index context: every changed class touches its models (Phase 3)
                    changes.add("touched", model, f"{path}: class {node.name}")
                    for reason in _blast_reasons(node, lines, names):
                        changes.add("blast", model, f"{path}: {reason} in {node.name}")
                    continue
                source = _lines(old if side == "before" else new or "")
                classified = _classify(node, lines, module or "", model, ctx, side == "before", source, names)
                if node.name in rebased:  # its bases changed: the class header says more than "class X"
                    changes.add("touched", model, f"{path}: bases of {node.name} changed")
                    classified = [c for c in classified if c != ("touched", f"class {node.name}")]
                for kind, reason in classified:
                    changes.add(kind, model, f"{path}: {reason}")
                _record_functions(changes, node, lines, model, traced_path or path, qualnames[node],
                                  every=node.name in rebased)


def _class_qualnames(tree: ast.Module) -> dict[ast.ClassDef, str]:
    """Each class's `__qualname__` (`Outer.Inner`, `f.<locals>.C`): how the tracer names its methods."""
    names: dict[ast.ClassDef, str] = {}

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                names[child] = f"{prefix}{child.name}"
                visit(child, f"{names[child]}.")
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, f"{prefix}{child.name}.<locals>.")
            else:
                visit(child, prefix)
    visit(tree, "")
    return names


def _record_functions(changes: ChangeSet, node: ast.ClassDef, lines: set[int], model: str, path: str,
                      qualname: str | None = None, every: bool = False) -> None:
    """The class's changed methods (all of them when the class itself changed: `every`), as the
    tracer names them (`Class.method`, `Outer.Class.method`)."""
    for stmt in node.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and (every or _overlaps(stmt, lines)):
            changes.functions.setdefault(model, set()).add((path, f"{qualname or node.name}.{stmt.name}"))


def _retargeted(old_tree: ast.Module, new_tree: ast.Module, old_lines: set[int], new_lines: set[int]) -> None:
    """A class whose models change (`_name`/`_inherit` edited) leaves its old models and joins new ones
    with every statement: count the whole class as changed, on both sides."""
    before = {n.name: n for n in ast.walk(old_tree) if isinstance(n, ast.ClassDef)}
    after = {n.name: n for n in ast.walk(new_tree) if isinstance(n, ast.ClassDef)}
    for name in before.keys() & after.keys():
        old_cls, new_cls = before[name], after[name]
        if model_names(old_cls) != model_names(new_cls):
            for node, lines in ((old_cls, old_lines), (new_cls, new_lines)):
                start, end = _span(node)
                lines.update(range(start, end + 1))


def _rebased(old_tree: ast.Module, new_tree: ast.Module) -> set[str]:
    """Classes present on both sides whose base classes changed (`models.Model` → `models.AbstractModel`,
    an added mixin class): whatever else changed in them, the class itself changed."""
    before = {n.name: n for n in ast.walk(old_tree) if isinstance(n, ast.ClassDef)}
    after = {n.name: n for n in ast.walk(new_tree) if isinstance(n, ast.ClassDef)}
    return {name for name in before.keys() & after.keys()
            if [ast.dump(b) for b in before[name].bases] != [ast.dump(b) for b in after[name].bases]}


def _depends(text: str | None) -> set[str]:
    if not text:
        return set()
    data = ast.literal_eval(text)
    return set(data.get("depends") or ()) if isinstance(data, dict) else set()


def _manifest(changes: ChangeSet, path: str, old: str | None, new: str | None) -> None:
    for dep in sorted(_depends(new) - _depends(old)):
        changes.add("added_deps", dep, f"{path} now depends on {dep}")


def _model_from_ref(ref: str, by_flat: dict[str, list[str]]) -> str | None:
    name = ref.rsplit(".", 1)[-1]
    if not name.startswith("model_"):
        return None
    candidates = by_flat.get(name[len("model_"):], [])
    return candidates[0] if len(candidates) == 1 else None


def _rows(text: str | None) -> set[tuple]:
    if not text:
        return set()
    return {tuple(sorted((k, v) for k, v in row.items() if k)) for row in csv.DictReader(io.StringIO(text))}


def _access(changes: ChangeSet, path: str, old: str | None, new: str | None,
            by_flat: dict[str, list[str]]) -> None:
    for row in sorted(_rows(old) ^ _rows(new)):
        data = dict(row)
        model = _model_from_ref(data.get("model_id:id", ""), by_flat)
        if model:
            changes.add("blast", model, f"{path}: access rule {data.get('id', '?')}")


def _records(text: str | None) -> dict[str, dict]:
    if not text:
        return {}
    root = ET.fromstring(text.encode())
    out: dict[str, dict] = {}
    for el in root.iter():
        if el.tag not in ("record", "template"):
            continue
        rid = el.get("id") or f"<{el.tag} #{len(out)}>"
        if el.tag == "template":
            kind, fields_ = "ir.ui.view", {"inherit_id": el.get("inherit_id", "")}
        else:
            kind = el.get("model", "")
            fields_ = {f.get("name"): (f.text or "").strip() or f.get("ref") or "" for f in el.findall("field")}
        out[rid] = {"kind": kind, "fields": fields_, "raw": ET.tostring(el)}
    return out


# templates calling one of these render a report (QWeb PDF/HTML)
REPORT_LAYOUTS = tuple(name.encode() for name in ("web.html_container", "web.external_layout",
                                                  "web.internal_layout", "web.basic_layout"))


# an inherited view of one of these renders a report: a standard report document
# (`account.report_invoice_document`, `sale.report_saleorder_document`) or a layout
REPORT_PARENT = re.compile(r"(?:^|\.)(?:report_\w*|\w+_document|(?:external|internal|basic)_layout\w*|html_container)$")


def _xml(changes: ChangeSet, path: str, old: str | None, new: str | None,
         by_flat: dict[str, list[str]], module: str = "", view_models: dict[str, str] | None = None) -> None:
    before, after = _records(old), _records(new)
    for rid in sorted(set(before) | set(after)):
        if rid in before and rid in after and before[rid]["raw"] == after[rid]["raw"]:
            continue
        record = after.get(rid) or before[rid]
        if record["kind"] == "ir.ui.view":
            changes.views.append(f"{path}: {rid}")
            parent = record["fields"].get("inherit_id", "")
            parent = parent if "." in parent or not parent else f"{module}.{parent}"
            model = record["fields"].get("model") or (view_models or {}).get(parent)
            if model:
                changes.add("view_touched", model, f"{path}: view {rid}")
            if (any(layout in record["raw"] for layout in REPORT_LAYOUTS)
                    or REPORT_PARENT.search(record["fields"].get("inherit_id", ""))):
                changes.reports.append(f"{path}: {rid}")
        elif record["kind"] == "ir.actions.report":
            changes.reports.append(f"{path}: {rid}")
        elif record["kind"] == "ir.rule":
            model = _model_from_ref(record["fields"].get("model_id", ""), by_flat)
            if model:
                changes.add("blast", model, f"{path}: record rule {rid}")
