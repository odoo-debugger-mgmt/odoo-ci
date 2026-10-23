"""Which tests a change can affect: the static rules of spec §5, with a reason per test."""
from __future__ import annotations

from dataclasses import dataclass, field

from .bootstrap import parse_test_id
from .changes import ChangeSet
from .index import ModuleIndex, TestClass
from .manifest import ModuleInfo
from .scope import dependents

# post_install standard tests that check every installed view (rule d), per Odoo version.
VIEW_WIDE_TESTS: dict[str, tuple[str, ...]] = {
    "18.0": ("/base:TestInvisibleField",),
    "19.0": ("/base:TestInvisibleField",),
}
# post_install standard tests that check every installed model (rule f), per Odoo version.
MODEL_WIDE_TESTS: dict[str, tuple[str, ...]] = {
    "16.0": ("/base:TestModelDeprecations",),
    "17.0": ("/base:TestModelDeprecations", "/base:TestEveryModel"),
    "18.0": ("/base:TestModelDeprecations", "/base:TestEveryModel"),
    "19.0": ("/base:TestModelDeprecations", "/base:TestEveryModel"),
}
# post_install standard tests that exercise every field of one model (rule f), every version.
MODEL_CHECKS: dict[str, tuple[str, str]] = {
    "res.config.settings": ("/base:TestResConfigExecute", "checks every settings model"),
}
JS_SUITES_MODULE = "web"  # its browser tests run every installed module's JS unit tests
REPORTS_TEST = "/base:TestReports"  # renders every installed QWeb report, client ones included


@dataclass
class Selection:
    specs: list[str]
    reasons: dict[str, list[str]]
    selected_classes: int
    total_classes: int
    additive: dict[str, list[str]] = field(default_factory=dict)

    @property
    def coverage(self) -> float:
        return self.selected_classes / self.total_classes if self.total_classes else 0.0

    def to_json(self) -> dict:
        return {"specs": self.specs, "reasons": self.reasons, "selected_classes": self.selected_classes,
                "total_classes": self.total_classes, "coverage": round(self.coverage, 3),
                "additive": self.additive}


def drop_specs(selection: dict, specs: list[str], why: str) -> dict:
    """A stored selection (`Selection.to_json()`) noting that `specs` were chosen but not run, with
    `why` (e.g. their module is not installed), under `dropped`; `specs` keeps what was chosen."""
    if not specs:
        return selection
    return {**selection, "dropped": {**selection.get("dropped", {}), **{spec: why for spec in specs}}}


def select_tests(changes: ChangeSet, tests: dict[str, ModuleIndex], scope: list[str],
                 roots: list[str], index: dict[str, ModuleInfo], version: str,
                 base_scope: list[str] | None = None, impact=None) -> Selection:
    """`base_scope`: the scope before the change; without it every added dependency counts as new.
    `impact(functions)`: the traced impact map, (path, qualname) -> test ids that reached it."""
    in_scope = set(scope)
    before = set(base_scope) if base_scope is not None else set()
    reasons: dict[str, list[str]] = {}

    def add(spec: str, reason: str) -> None:
        bucket = reasons.setdefault(spec, [])
        if reason not in bucket:
            bucket.append(reason)

    def classes(module: str) -> list[TestClass]:
        entry = tests.get(module)
        return [t for t in (entry.tests if entry else ()) if t.post_install and t.standard]

    # (a) changed modules, client modules depending on them, modules newly in scope
    changed = set(changes.modules) & in_scope
    for module in sorted(changed):
        add(f"/{module}", "changed in this branch")
    for module in sorted((dependents(changed, roots, index) & in_scope) - changed):
        add(f"/{module}", "client module depending on a changed module")
    for module, why in sorted(changes.added_deps.items()):
        if module in in_scope and module not in before:
            add(f"/{module}", f"newly in scope: {why[0]}")
    whole = {spec[1:] for spec in reasons}
    others = sorted(in_scope - whole)

    # (t) traced: the classes whose tests reached a changed method in the baseline, added to the
    # static rules (spec §5: "union of both"): they catch what a model mention does not show
    for model in sorted(set(changes.touched) | set(changes.blast)) if impact is not None else ():
        functions = changes.functions.get(model)
        if not functions:
            continue
        for (path, qualname), test_ids in sorted(impact(sorted(functions)).items()):
            for test_id in sorted(test_ids):
                parsed = parse_test_id(test_id)
                if parsed["module"] in in_scope and parsed["klass"]:
                    add(f"/{parsed['module']}:{parsed['klass']}", f"ran {qualname}, changed in {path}")

    # (b) touched models: classes using them, in modules that define or extend them
    for model, why in sorted(changes.touched.items()):
        for module in others:
            if module in tests and model in tests[module].models:
                for test in classes(module):
                    if model in test.models:
                        add(f"/{module}:{test.klass}", f"uses {model}, changed in {why[0]}")

    # (b) also: models that delegate to a changed model (`_inherits`) read its fields as their own
    delegators: dict[str, set[str]] = {}
    for entry in tests.values():
        for decl in entry.decls:
            for parent in decl.delegates:
                delegators.setdefault(parent, set()).add(decl.model)
    for model, why in sorted({**changes.touched, **changes.blast}.items()):
        children, todo = set(), list(delegators.get(model, ()))
        while todo:  # delegation chains; cycles end on `children`
            child = todo.pop()
            if child not in children and child != model:
                children.add(child)
                todo.extend(delegators.get(child, ()))
        high_impact = model in changes.blast  # as rule (c): every class using the child, anywhere
        for child in sorted(children):
            for module in others:
                if not high_impact and not (module in tests and child in tests[module].models):
                    continue
                for test in classes(module):
                    if child in test.models:
                        add(f"/{module}:{test.klass}",
                            f"delegates to {model} (_inherits); high-impact change: {why[0]}" if high_impact
                            else f"delegates to {model} (_inherits), changed in {why[0]}")

    # (b') models changed only in their views: the classes that open a form (themselves or through a
    # test helper of any module, e.g. account's init_invoice) or run a browser on them
    helpers = {name for entry in tests.values() for name in entry.form_helpers}
    for model, why in sorted(changes.view_touched.items()):
        if model in changes.touched or model in changes.blast:
            continue
        for module in others:
            if module in tests and model in tests[module].models:
                for test in classes(module):
                    if model in test.models and (test.forms or test.browser or helpers & set(test.calls)):
                        add(f"/{module}:{test.klass}",
                            f"opens a form or runs a browser on {model}, view changed in {why[0]}")

    # (c) high-impact changes: every class in the scope using the model
    for model, why in sorted(changes.blast.items()):
        for module in others:
            for test in classes(module):
                if model in test.models:
                    add(f"/{module}:{test.klass}", f"uses {model}; high-impact change: {why[0]}")

    # (d) views: the tests that check every installed view
    if changes.views:
        more = f" (+{len(changes.views) - 1} more)" if len(changes.views) > 1 else ""
        for spec in VIEW_WIDE_TESTS.get(version, ()):
            if spec.split(":")[0][1:] in in_scope:
                add(spec, f"checks every view; changed: {changes.views[0]}{more}")

    # (f) models: the tests that check every installed model
    changed_models = sorted(set(changes.touched) | set(changes.blast) | set(changes.additive)
                            | set(changes.view_touched))
    if changed_models:
        more = f" (+{len(changed_models) - 1} more)" if len(changed_models) > 1 else ""
        for spec in MODEL_WIDE_TESTS.get(version, ()):
            if spec.split(":")[0][1:] in in_scope:
                add(spec, f"checks every model; changed: {changed_models[0]}{more}")
    for model, (spec, what) in MODEL_CHECKS.items():
        why = (changes.touched.get(model) or changes.blast.get(model) or changes.additive.get(model)
               or changes.view_touched.get(model))
        if why and spec.split(":")[0][1:] in in_scope:
            add(spec, f"{what}; changed: {why[0]}")

    # (g) reports: the test that renders every report, when a report changed or a model changed that a
    # client module reports on (the report reads its fields)
    if REPORTS_TEST.split(":")[0][1:] in in_scope:
        if changes.reports:
            add(REPORTS_TEST, f"renders every report; changed: {changes.reports[0]}")
        for model in sorted(set(changes.touched) | set(changes.blast)):
            reporting = [m for m in roots if m in in_scope and m in tests and model in tests[m].reports]
            if reporting:
                add(REPORTS_TEST, f"renders every report; {model} has a client report in {', '.join(reporting)}")

    # (e) assets: browser tests of web (JS suites), the client modules and patched modules
    if changes.assets:
        targets = ({JS_SUITES_MODULE} | set(roots) | set(changes.patched)) & set(others)
        for module in sorted(targets):
            for test in classes(module):
                if test.browser:
                    add(f"/{module}:{test.klass}", f"browser test; assets changed: {changes.assets[0]}")

    specs = sorted(s for s in reasons if ":" not in s or s.split(":")[0][1:] not in whole)
    total = sum(len(classes(m)) for m in in_scope)
    selected = sum(len(classes(s[1:])) if ":" not in s else 1 for s in specs)
    additive = {model: why for model, why in sorted(changes.additive.items())
                if model not in changes.touched and model not in changes.blast and model not in changes.view_touched}
    return Selection(specs, {s: reasons[s] for s in specs}, selected, total, additive)
