"""What a diff changes, in Odoo terms: modules, models, views, access rules, assets, manifests."""
from __future__ import annotations

import ast
import csv
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .gitutil import git
from .index import model_names
from .manifest import ModuleInfo
from .testspec import changed_modules, module_for_path

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.M)
JS_IMPORT = re.compile(r"""(?:from|import)\s+["']@(\w+)/""")
BLAST_METHODS = {"create", "write", "unlink"}
ASSET_SUFFIXES = {".js", ".scss", ".css", ".xml"}
NOT_MODEL_CODE = {"tests", "migrations", "upgrades"}
PARSE_ERRORS = (SyntaxError, ValueError, ET.ParseError, csv.Error, UnicodeDecodeError)


@dataclass
class ChangeSet:
    modules: list[str] = field(default_factory=list)
    touched: dict[str, list[str]] = field(default_factory=dict)
    blast: dict[str, list[str]] = field(default_factory=dict)
    views: list[str] = field(default_factory=list)
    assets: list[str] = field(default_factory=list)
    patched: dict[str, list[str]] = field(default_factory=dict)
    added_deps: dict[str, list[str]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def add(self, kind: str, key: str, reason: str) -> None:
        bucket = getattr(self, kind).setdefault(key, [])
        if reason not in bucket:
            bucket.append(reason)


def analyse_changes(repo: Path, base_sha: str, paths: list[str], index: dict[str, ModuleInfo],
                    known_models: set[str]) -> ChangeSet:
    changes = ChangeSet()
    modules: set[str] = set()
    by_flat: dict[str, list[str]] = {}
    for model in known_models:
        by_flat.setdefault(model.replace(".", "_"), []).append(model)
    for path in paths:
        module = module_for_path(path, repo, index)
        if module is None:
            modules.update(changed_modules([path], repo, index))  # a moved submodule pointer
            continue
        modules.add(module)
        inner = (repo / path).relative_to(index[module].path).parts
        name = inner[-1] if inner else ""
        old = git(repo, "show", f"{base_sha}:{path}", check=False) or None
        new = (repo / path).read_text(errors="replace") if (repo / path).is_file() else None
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
                _python(changes, repo, base_sha, path, old, new)
            elif name == "ir.model.access.csv":
                _access(changes, path, old, new, by_flat)
            elif name.endswith(".xml"):
                _xml(changes, path, old, new, by_flat)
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
                   new: str | None) -> tuple[set[int], set[int]]:
    if old is None:
        return set(), set(range(1, len((new or "").splitlines()) + 1))
    if new is None:
        return set(range(1, len(old.splitlines()) + 1)), set()
    old_lines: set[int] = set()
    new_lines: set[int] = set()
    for m in HUNK.finditer(git(repo, "diff", "--no-ext-diff", "--no-color", "-U0", base_sha, "--", path, check=False)):
        a, b, c, d = int(m[1]), int(m[2] or 1), int(m[3]), int(m[4] or 1)
        old_lines.update(range(a, a + b))
        new_lines.update(range(c, c + d))
    return old_lines, new_lines


def _is_required_field(value: ast.expr) -> bool:
    return (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
            and isinstance(value.func.value, ast.Name) and value.func.value.id == "fields"
            and any(k.arg == "required" and isinstance(k.value, ast.Constant) and k.value.value is True
                    for k in value.keywords))


def _blast_reasons(node: ast.ClassDef, lines: set[int]) -> list[str]:
    reasons = []
    for stmt in node.body:
        if not _overlaps(stmt, lines):
            continue
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                stmt.name in BLAST_METHODS or stmt.name.startswith("_compute")):
            reasons.append(f"{stmt.name}() override")
        elif isinstance(stmt, ast.Assign) and _is_required_field(stmt.value):
            reasons.append(f"required field {getattr(stmt.targets[0], 'id', '?')}")
    return reasons


def _python(changes: ChangeSet, repo: Path, base_sha: str, path: str, old: str | None,
            new: str | None) -> None:
    old_lines, new_lines = _changed_lines(repo, base_sha, path, old, new)
    for text, lines, side in ((old, old_lines, "before"), (new, new_lines, "after")):
        if not text or not lines:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError as e:
            changes.notes.append(f"cannot parse {path} ({side} the change): {e.msg} (line {e.lineno}); "
                                 "only its module's tests are selected")
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or not _overlaps(node, lines):
                continue
            for model in model_names(node):
                changes.add("touched", model, f"{path}: class {node.name}")
                for reason in _blast_reasons(node, lines):
                    changes.add("blast", model, f"{path}: {reason} in {node.name}")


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


def _xml(changes: ChangeSet, path: str, old: str | None, new: str | None,
         by_flat: dict[str, list[str]]) -> None:
    before, after = _records(old), _records(new)
    for rid in sorted(set(before) | set(after)):
        if rid in before and rid in after and before[rid]["raw"] == after[rid]["raw"]:
            continue
        record = after.get(rid) or before[rid]
        if record["kind"] == "ir.ui.view":
            changes.views.append(f"{path}: {rid}")
            if record["fields"].get("model"):
                changes.add("touched", record["fields"]["model"], f"{path}: view {rid}")
        elif record["kind"] == "ir.rule":
            model = _model_from_ref(record["fields"].get("model_id", ""), by_flat)
            if model:
                changes.add("blast", model, f"{path}: record rule {rid}")
