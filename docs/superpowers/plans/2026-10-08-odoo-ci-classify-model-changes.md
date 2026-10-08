# odoo-ci: Classify Model Changes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stop rule (b) from selecting hundreds of test classes for changes no other module can reach (a new field, a new helper method), keep it for overrides, and add the standard "every model" checks to fast runs.

**Architecture:** Fast mode's rule (b) is 87–88% of every selection, because the change analysis marks a model "touched" when any line inside one of its classes changes (`docs/measurements/phase3.md`, "Wider replay"). The static index learns, per module, the fields and methods each model declaration adds, plus the names every model inherits from Odoo's ORM (`BaseModel`). The change analysis then classifies each changed statement of a model class:
- **Override:** the name is defined by another module, a mixin or the ORM. Marks the model `touched`, so rule (b) applies.
- **ORM effect:** create/write/unlink, a stored compute, a required field. Marks it `blast`, so rule (c) applies.
- **Additive:** a name only this branch's own code uses. Selects nothing beyond rule (a).

A new rule (f) selects Odoo's standard tests that scan every installed model (`TestModelDeprecations`, `TestEveryModel`) whenever a model changes, as rule (d) does for views.

**Tech Stack:** Python ≥3.12, stdlib `ast`, the existing odoo-ci stack (pytest, SQLite store, FastAPI daemon, Typer CLI). Odoo 16.0–19.0 sources read as text only.

**Spec:** `docs/superpowers/specs/2026-10-02-odoo-ci-design.md` (§4 Static index, §5 Selector). Evidence: `docs/measurements/phase3.md` (`## Replay of the Step 0 PRs`, `## Wider replay`), `docs/measurements/step0.md` (`## Replay`).

## Global Constraints

- Python ≥3.12 for odoo-ci itself. Odoo code always runs with the project's configured venv python, never odoo-ci's.
- Supported Odoo versions: 16.0–19.0.
- The tool never modifies developer checkouts: only read-only git commands, `git fetch`, and `git archive`.
- Every database odoo-ci creates or drops starts with `odooci_`.
- The static index never imports Odoo or client code: AST and text only.
- `docs/cli-json.md` is a stable contract: fields may be added, existing fields keep their meaning.
- `bootstrap.py` imports only the standard library at module level.
- Commit after every task. Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files explicitly (never `git add -A`).
- Real-Odoo tests need `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/odoo-ci-testdata`. They take ~15 min: start them with `run_in_background`, never during a timed measurement.

### Deliberate deviations from the spec (Task 4 records them in the spec)
- **§5 widening rules:** the spec lists every "compute override" as high-blast-radius. Here only a compute of a **stored** field is: a non-stored compute runs only when the field is read. It stays in rule (b), because standard `Form` tests evaluate fields a view shows.
- **§5 rule (b):** it now applies to *overrides and ORM-level changes* of a model, not to every changed line. A change that no other module can reach is "additive". It is listed in `explain`, and rule (a) still runs its module and the client modules depending on it.
- **New rule (f):** any model change selects the standard tests that check every installed model. This is the same idea as rule (d) for views, which Step 0 showed catches what (a)–(c) miss.

## Review Focus

1. **A client method named like an ORM method** (`copy`, `default_get`, `_compute_display_name`, `init`) must count as an override, even though no addon defines it. Pinned in Task 1 (`test_orm_members_reads_basemodel_and_its_subclasses`) and Task 2 (`test_overrides_of_other_modules_mixins_and_the_orm_touch`).
2. **An own helper called from an override** (the helper changes, the override that calls it does not) changes standard flows and must not be additive. Pinned in Task 2 (`test_an_own_helper_used_by_other_client_code_touches`).
3. **A new field with a stored compute, a required flag or a computed default** must never be additive. Pinned in Task 2 (`test_stored_computes_required_fields_and_computed_defaults_are_not_additive`).
4. **An index cache entry written before this plan** (no `decls`) must be rebuilt, not trusted: trusting it would make every override look additive. Pinned in Task 1 (`test_a_cache_entry_without_declarations_is_rebuilt`).
5. **A removed override** (old side of the diff) must still touch its model. Pinned in Task 2 (`test_a_removed_override_and_a_class_attribute_touch`).

## File Structure

```
src/odoo_ci/
  index.py       # + ModelDecl, ModuleIndex.decls, inherit_names, class_members, orm_members, Members, model_members (Task 1)
  changes.py     # + ChangeSet.additive, classification of changed statements with a Members context (Task 2)
  selector.py    # + Selection.additive, rule (f) MODEL_WIDE_TESTS (Task 3)
  runner.py      # wiring: members from the index and the snapshot's Odoo source (Task 4)
  cli.py         # explain lists additive changes (Task 4)
scripts/replay_selection.py   # pass members (Task 4)
scripts/replay_prs.py         # NEW: replay many merged PRs, before/after (Task 5)
docs/cli-json.md, docs/backlog.md, spec §5 (Task 4); docs/measurements/selection-classify.md (Task 5)
tests/test_index.py, tests/test_changes.py, tests/test_selector.py, tests/test_cli.py, tests/test_docs.py, tests/test_runner_odoo.py
```

---

### Task 1: Index — fields and methods per model declaration, and the ORM's names

**Files:**
- Modify: `src/odoo_ci/index.py`
- Test: `tests/test_index.py`

**Interfaces:**
- Consumes: `ModuleInfo` (`odoo_ci.manifest`), existing `model_names`, `_strings`, `_parse`, `_test_classes`, `load_index`.
- Produces (`odoo_ci.index`):
  - `INDEX_VERSION = 2`
  - `ModelDecl(model: str, fields: tuple[str, ...], methods: tuple[str, ...], parents: tuple[str, ...])` (frozen). One per (class, model) in a module; `parents` = the class's `_inherit` names other than `model` (mixins).
  - `ModuleIndex(name, models, tests, notes=(), decls: tuple[ModelDecl, ...] = ())`
  - `inherit_names(node: ast.ClassDef) -> list[str]`
  - `class_members(node: ast.ClassDef) -> tuple[list[str], list[str]]` — (field names declared as `x = fields.X(...)`, method names).
  - `orm_members(odoo_src: Path) -> frozenset[str]` — fields and methods of `BaseModel`, `Model`, `AbstractModel`, `TransientModel` in `odoo/models.py` (16.0–18.0) and `odoo/orm/*.py` (19.0).
  - `Members(by_model: dict[str, dict[str, frozenset[str]]], parents: dict[str, frozenset[str]], orm: frozenset[str])` with `defined_elsewhere(model: str, name: str, module: str) -> bool`.
  - `model_members(tests: dict[str, ModuleIndex], orm: frozenset[str]) -> Members`
  - A cache entry without `decls` is unreadable and gets rebuilt.

- [ ] **Step 1: Write the failing tests.** Append to `tests/test_index.py` (add `import json` at the top, and extend the `odoo_ci.index` import to `index_cache_dir, index_module, load_index, ModelDecl, ModuleIndex, model_members, orm_members`):

```python
DECLS = '''
from odoo import fields, models


class Order(models.Model):
    _inherit = "sale.order"

    note = fields.Char()

    def action_x(self):
        return True


class Thing(models.Model):
    _name = "acme.thing"
    _inherit = ["mail.thread"]

    def message_post(self, **kwargs):
        return super().message_post(**kwargs)
'''


def test_model_declarations_list_fields_methods_and_mixins(tmp_path):
    info = make_module(tmp_path, {"models/x.py": DECLS, "tests/__init__.py": ""})
    assert set(index_module(info).decls) == {
        ModelDecl("sale.order", ("note",), ("action_x",), ()),
        ModelDecl("acme.thing", (), ("message_post",), ("mail.thread",)),
    }


def test_orm_members_reads_basemodel_and_its_subclasses(tmp_path):
    (tmp_path / "odoo" / "orm").mkdir(parents=True)
    (tmp_path / "odoo" / "models.py").write_text(
        "from . import fields\n\n\nclass BaseModel:\n    display_name = fields.Char()\n\n"
        "    def copy(self, default=None):\n        pass\n\n\nclass Helper:\n    def not_orm(self):\n        pass\n")
    (tmp_path / "odoo" / "orm" / "models_transient.py").write_text(
        "class TransientModel(BaseModel):\n    def _transient_vacuum(self):\n        pass\n")
    assert orm_members(tmp_path) == {"display_name", "copy", "_transient_vacuum"}


def test_members_tell_overrides_from_own_names():
    tests = {
        "sale": ModuleIndex("sale", ("sale.order",), (), decls=(
            ModelDecl("sale.order", ("state",), ("action_confirm",), ("mail.thread",)),)),
        "mail": ModuleIndex("mail", ("mail.thread",), (), decls=(
            ModelDecl("mail.thread", (), ("message_post",), ()),)),
        "psae_x": ModuleIndex("psae_x", ("sale.order",), (), decls=(
            ModelDecl("sale.order", ("x_note",), ("_x_helper",), ()),)),
    }
    members = model_members(tests, frozenset({"copy"}))
    assert members.defined_elsewhere("sale.order", "action_confirm", "psae_x")
    assert members.defined_elsewhere("sale.order", "state", "psae_x")
    assert members.defined_elsewhere("sale.order", "message_post", "psae_x")  # mail.thread mixin
    assert members.defined_elsewhere("sale.order", "copy", "psae_x")  # the ORM
    assert not members.defined_elsewhere("sale.order", "_x_helper", "psae_x")  # its own
    assert members.defined_elsewhere("sale.order", "_x_helper", "sale")  # psae_x defines it


def test_a_cache_entry_without_declarations_is_rebuilt(tmp_path):
    info = make_module(tmp_path / "src", {"models/x.py": DECLS, "tests/__init__.py": ""})
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "acme.json").write_text(json.dumps({"name": "acme", "models": [], "tests": [], "notes": []}))
    loaded = load_index({"acme": info}, cache, cacheable=lambda i: True)["acme"]
    assert loaded.models == ("acme.thing", "sale.order") and len(loaded.decls) == 2
    assert load_index({"acme": info}, cache, cacheable=lambda i: True)["acme"] == loaded  # written back
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_index.py -q`
Expected: FAIL at import: `ImportError: cannot import name 'ModelDecl' from 'odoo_ci.index'`.

- [ ] **Step 3: Implement.** In `src/odoo_ci/index.py`:

Set `INDEX_VERSION = 2` and add `ORM_CLASSES = {"BaseModel", "Model", "AbstractModel", "TransientModel"}` next to the other constants.

Add before `ModuleIndex`, and give `ModuleIndex` a `decls` field:

```python
@dataclass(frozen=True)
class ModelDecl:
    """What one class adds to one model: its fields, its methods, the mixins it inherits."""
    model: str
    fields: tuple[str, ...]
    methods: tuple[str, ...]
    parents: tuple[str, ...]


@dataclass(frozen=True)
class ModuleIndex:
    name: str
    models: tuple[str, ...]
    tests: tuple[TestClass, ...]
    notes: tuple[str, ...] = ()
    decls: tuple[ModelDecl, ...] = ()
```

Add after `model_names`:

```python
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


def class_members(node: ast.ClassDef) -> tuple[list[str], list[str]]:
    """Field names (`x = fields.X(...)`) and method names a class body declares."""
    field_names, methods = [], []
    for stmt in node.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            methods.append(stmt.name)
        elif (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
              and isinstance(stmt.targets[0], ast.Name) and isinstance(stmt.value, ast.Call)
              and isinstance(stmt.value.func, ast.Attribute)
              and isinstance(stmt.value.func.value, ast.Name) and stmt.value.func.value.id == "fields"):
            field_names.append(stmt.targets[0].id)
    return field_names, methods


def _model_decls(node: ast.ClassDef) -> list[ModelDecl]:
    field_names, methods = class_members(node)
    inherit = inherit_names(node)
    return [ModelDecl(model, tuple(sorted(field_names)), tuple(sorted(methods)),
                      tuple(sorted(set(inherit) - {model})))
            for model in model_names(node)]


def orm_members(odoo_src: Path) -> frozenset[str]:
    """Names every model inherits from the ORM: overriding one is never an own addition."""
    names: set[str] = set()
    for path in [odoo_src / "odoo" / "models.py", *sorted((odoo_src / "odoo" / "orm").glob("*.py"))]:
        if not path.is_file():
            continue
        try:
            tree = ast.parse(path.read_text(errors="replace"))
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name in ORM_CLASSES:
                field_names, methods = class_members(node)
                names.update(field_names, methods)
    return frozenset(names)


@dataclass(frozen=True)
class Members:
    """Who declares which field or method on which model: tells an override from an own addition."""
    by_model: dict[str, dict[str, frozenset[str]]]  # model -> module -> field and method names
    parents: dict[str, frozenset[str]]  # model -> mixins it inherits
    orm: frozenset[str]

    def defined_elsewhere(self, model: str, name: str, module: str) -> bool:
        """Whether `name` exists on `model` without `module`: in another module, a mixin or the ORM."""
        if name in self.orm:
            return True
        seen: set[str] = set()
        todo = [model]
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
    for module, entry in tests.items():
        for decl in entry.decls:
            by_model.setdefault(decl.model, {}).setdefault(module, set()).update(decl.fields, decl.methods)
            parents.setdefault(decl.model, set()).update(decl.parents)
    return Members({model: {mod: frozenset(names) for mod, names in mods.items()}
                    for model, mods in by_model.items()},
                   {model: frozenset(p) for model, p in parents.items()}, orm)
```

In `index_module`, collect declarations next to the models:

```python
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
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                models.update(model_names(node))
                decls += _model_decls(node)
    return ModuleIndex(info.name, tuple(sorted(models)), tuple(_test_classes(info, notes)), tuple(notes),
                       tuple(decls))
```

Replace `_from_json` (a missing `decls` key raises `KeyError`, which `load_index` already treats as "rebuild"):

```python
def _from_json(data: dict) -> ModuleIndex:
    return ModuleIndex(data["name"], tuple(data["models"]),
                       tuple(TestClass(**{**t, "models": tuple(t["models"])}) for t in data["tests"]),
                       tuple(data["notes"]),
                       tuple(ModelDecl(d["model"], tuple(d["fields"]), tuple(d["methods"]), tuple(d["parents"]))
                             for d in data["decls"]))
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_index.py -q`
Expected: 10 passed (6 existing + 4 new).

- [ ] **Step 5: Check the real ORM names** (no assertion; a sanity number):

```bash
uv run python -c "
from pathlib import Path
from odoo_ci.index import orm_members
for v in ('16.0', '17.0', '18.0', '19.0'):
    names = orm_members(Path(f'/home/odoo/odoo-dev/odoo-{v}'))
    print(v, len(names), all(n in names for n in ('copy', 'default_get', '_compute_display_name', 'write')))"
```
Expected: four lines, each with about 190–200 names and `True`.

- [ ] **Step 6: Commit**

```bash
git add src/odoo_ci/index.py tests/test_index.py
git commit -m "Index: fields and methods per model declaration, and the ORM's own names

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Change analysis — classify each changed statement of a model class

**Files:**
- Modify: `src/odoo_ci/changes.py`
- Test: `tests/test_changes.py`

**Interfaces:**
- Consumes: `Members`, `model_members`, `ModelDecl`, `ModuleIndex`, `inherit_names`, `model_names` (Task 1).
- Produces:
  - `ChangeSet.additive: dict[str, list[str]]` — model → reasons for changes no other module can reach.
  - `analyse_changes(repo, base_sha, paths, index, known_models, members: Members | None = None) -> ChangeSet`. With `members=None` the behavior is Phase 3's (every overlapping class touches its models). With members, each changed statement of a model class is classified:

| statement | kind | reason text (after `"<path>: "`) |
|---|---|---|
| method `create`/`write`/`unlink` | blast | `<name>() override in <Class>` |
| method computing a stored field of this class | blast | `<name>() computes stored field <f> in <Class>` |
| `_compute*` method for a field not in this class | blast | `<name>() override in <Class>` |
| method computing a non-stored field of this class | touched | `<name>() computes field <f> in <Class>` |
| method with `@api.constrains/onchange/ondelete/autovacuum` | touched | `@api.<dec> <name>() in <Class>` |
| method defined elsewhere (other module, mixin, ORM) | touched | `<name>() override in <Class>` |
| own method referenced by client Python code (tests excluded) | touched | `<name>() used by other client code, in <Class>` |
| any other method | additive | `own method <name>() in <Class>` |
| field with `required=True` | blast | `required field <name> in <Class>` |
| field with `store=True` and `compute=` or `related=` | blast | `stored computed field <name> in <Class>` |
| field defined elsewhere | touched | `field <name> redefined in <Class>` |
| field whose `default=` is not a constant | touched | `field <name> with a computed default in <Class>` |
| any other field | additive | `own field <name> in <Class>` |
| `_name`, `_description`, a docstring | additive | `<attr> in <Class>` / `docstring in <Class>` |
| `_inherit` naming only the model itself | additive | `_inherit in <Class>` |
| `_inherit` adding mixins | touched | `<Class> inherits <mixins>` |
| any other class-level statement (`_order`, `_sql_constraints`, …) | touched | `<attr> changed in <Class>` |
| a class header change with no body statement changed | touched | `class <Class>` |

- [ ] **Step 1: Write the failing tests.** Append to `tests/test_changes.py`, and extend the imports with `from odoo_ci.index import ModelDecl, ModuleIndex, model_members`:

```python
MEMBERS = model_members({
    "sale": ModuleIndex("sale", ("sale.order",), (), decls=(
        ModelDecl("sale.order", ("name", "state"), ("action_confirm",), ("mail.thread",)),)),
    "mail": ModuleIndex("mail", ("mail.thread",), (), decls=(
        ModelDecl("mail.thread", (), ("message_post",), ()),)),
    "base": ModuleIndex("base", ("res.partner",), (), decls=(
        ModelDecl("res.partner", ("name", "email"), (), ()),)),
}, frozenset({"copy", "default_get", "create", "write", "unlink"}))


def classify(repo, base):
    index = scan_addons([repo])
    return analyse_changes(repo, base, changed_paths(repo, base), index, KNOWN, members=MEMBERS)


def test_own_fields_and_methods_are_additive(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "return True", "return False")
    changes = classify(repo, base)
    assert changes.touched == {} and changes.blast == {}
    assert changes.additive == {"sale.order": ["psae_x/models/sale.py: own method action_x() in SaleOrder"]}


def test_a_new_class_with_only_own_members_is_additive(tmp_path):
    repo, base = repo_with_module(tmp_path)
    (repo / "psae_x/models/picking.py").write_text(
        'from odoo import fields, models\n\n\nclass Picking(models.Model):\n    _inherit = "stock.picking"\n\n'
        '    x_ref = fields.Char(default="X")\n\n    def _x_label(self):\n        return self.x_ref\n')
    changes = classify(repo, base)
    assert changes.touched == {} and changes.blast == {}
    assert changes.additive == {"stock.picking": ["psae_x/models/picking.py: _inherit in Picking",
                                                  "psae_x/models/picking.py: own field x_ref in Picking",
                                                  "psae_x/models/picking.py: own method _x_label() in Picking"]}


def test_overrides_of_other_modules_mixins_and_the_orm_touch(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    def action_x(self):",
         "    def action_confirm(self):\n        return super().action_confirm()\n\n"
         "    def message_post(self, **kwargs):\n        return super().message_post(**kwargs)\n\n"
         "    def copy(self, default=None):\n        return super().copy(default)\n\n"
         "    def action_x(self):")
    changes = classify(repo, base)
    assert changes.touched == {"sale.order": ["psae_x/models/sale.py: action_confirm() override in SaleOrder",
                                              "psae_x/models/sale.py: message_post() override in SaleOrder",
                                              "psae_x/models/sale.py: copy() override in SaleOrder"]}
    assert changes.additive == {}


def test_an_own_helper_used_by_other_client_code_touches(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    (repo / "psae_x/models/sale.py").write_text(
        'from odoo import models\n\n\nclass SaleOrder(models.Model):\n    _inherit = "sale.order"\n\n'
        '    def action_confirm(self):\n        self._x_check()\n        return super().action_confirm()\n\n'
        '    def _x_check(self):\n        return True\n')
    base = commit_all(repo, "override calling a helper")
    edit(repo, "psae_x/models/sale.py", "        return True", "        return False")
    changes = classify(repo, base)
    assert changes.touched == {
        "sale.order": ["psae_x/models/sale.py: _x_check() used by other client code, in SaleOrder"]}
    assert changes.additive == {}


def test_stored_computes_required_fields_and_computed_defaults_are_not_additive(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    note_x = fields.Char()\n",
         '    note_x = fields.Char()\n'
         '    total_x = fields.Float(compute="_compute_total_x", store=True)\n'
         '    label_x = fields.Char(compute="_compute_label_x")\n'
         '    ref_x = fields.Char(required=True)\n'
         '    when_x = fields.Date(default=lambda self: fields.Date.today())\n\n'
         '    def _compute_total_x(self):\n        self.total_x = 0\n\n'
         '    def _compute_label_x(self):\n        self.label_x = ""\n')
    changes = classify(repo, base)
    p = "psae_x/models/sale.py"
    assert changes.blast == {"sale.order": [f"{p}: stored computed field total_x in SaleOrder",
                                            f"{p}: required field ref_x in SaleOrder",
                                            f"{p}: _compute_total_x() computes stored field total_x in SaleOrder"]}
    assert changes.touched == {"sale.order": [f"{p}: field when_x with a computed default in SaleOrder",
                                              f"{p}: _compute_label_x() computes field label_x in SaleOrder"]}
    assert changes.additive == {"sale.order": [f"{p}: own field label_x in SaleOrder"]}


def test_a_removed_override_and_a_class_attribute_touch(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    head = 'from odoo import models\n\n\nclass SaleOrder(models.Model):\n    _inherit = "sale.order"\n'
    (repo / "psae_x/models/sale.py").write_text(
        head + '\n    def action_confirm(self):\n        return super().action_confirm()\n')
    base = commit_all(repo, "an override")
    (repo / "psae_x/models/sale.py").write_text(head + '    _order = "date_order desc"\n')
    changes = classify(repo, base)
    assert changes.touched == {"sale.order": ["psae_x/models/sale.py: action_confirm() override in SaleOrder",
                                              "psae_x/models/sale.py: _order changed in SaleOrder"]}
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_changes.py -q`
Expected: FAIL. The 6 new tests fail with `TypeError: analyse_changes() got an unexpected keyword argument 'members'`; the 13 existing tests still pass.

- [ ] **Step 3: Implement.** In `src/odoo_ci/changes.py`:

Change the index import to `from .index import Members, inherit_names, model_names`, and add the constants:

```python
ORM_HOOK_DECORATORS = {"constrains", "onchange", "ondelete", "autovacuum"}  # called by the ORM itself
QUIET_ATTRS = {"_name", "_description"}  # declaring a model changes nothing for other modules
```

Add `additive` to `ChangeSet`, after `blast`:

```python
    additive: dict[str, list[str]] = field(default_factory=dict)
```

Add a context type after `ChangeSet`:

```python
@dataclass(frozen=True)
class ModelContext:
    """What classification needs: who declares what, and which names the client's own code uses."""
    members: Members
    references: frozenset[str]
```

Change `analyse_changes`' signature and its Python branch:

```python
def analyse_changes(repo: Path, base_sha: str, paths: list[str], index: dict[str, ModuleInfo],
                    known_models: set[str], members: Members | None = None) -> ChangeSet:
    changes = ChangeSet()
    ctx = ModelContext(members, _client_references(repo, index)) if members is not None else None
```

and inside the loop:

```python
            elif name.endswith(".py") and not NOT_MODEL_CODE & set(inner[:-1]):
                _python(changes, repo, base_sha, path, old, new, module, ctx)
```

Replace `_python`'s signature and its inner model loop:

```python
def _python(changes: ChangeSet, repo: Path, base_sha: str, path: str, old: str | None,
            new: str | None, module: str | None = None, ctx: ModelContext | None = None) -> None:
```

```python
            for model in model_names(node):
                if ctx is None:  # no index context: every changed class touches its models (Phase 3)
                    changes.add("touched", model, f"{path}: class {node.name}")
                    for reason in _blast_reasons(node, lines):
                        changes.add("blast", model, f"{path}: {reason} in {node.name}")
                    continue
                for kind, reason in _classify(node, lines, module or "", model, ctx):
                    changes.add(kind, model, f"{path}: {reason}")
```

Add the classification helpers after `_blast_reasons`:

```python
def _client_references(repo: Path, index: dict[str, ModuleInfo]) -> frozenset[str]:
    """Every name the client modules' Python uses: attributes, names, identifier strings."""
    names: set[str] = set()
    for info in index.values():
        if not info.path.is_relative_to(repo):
            continue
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


def _field_call(value) -> ast.Call | None:
    if (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
            and isinstance(value.func.value, ast.Name) and value.func.value.id == "fields"):
        return value
    return None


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


def _computed_fields(node: ast.ClassDef) -> dict[str, list[tuple[str, bool]]]:
    """compute method -> [(field, stored)] for the fields this class declares."""
    out: dict[str, list[tuple[str, bool]]] = {}
    for stmt in node.body:
        name, call = _target(stmt), _field_call(getattr(stmt, "value", None))
        if name and call is not None:
            compute = _kw(call, "compute")
            if isinstance(compute, ast.Constant) and isinstance(compute.value, str):
                out.setdefault(compute.value, []).append((name, _is_true(_kw(call, "store"))))
    return out


def _classify_field(name: str, call: ast.Call, cls: str, module: str, model: str,
                    ctx: ModelContext) -> tuple[str, str]:
    if _is_true(_kw(call, "required")):
        return "blast", f"required field {name} in {cls}"
    if _is_true(_kw(call, "store")) and (_kw(call, "compute") is not None or _kw(call, "related") is not None):
        return "blast", f"stored computed field {name} in {cls}"
    if ctx.members.defined_elsewhere(model, name, module):
        return "touched", f"field {name} redefined in {cls}"
    default = _kw(call, "default")
    if default is not None and not isinstance(default, ast.Constant):
        return "touched", f"field {name} with a computed default in {cls}"
    return "additive", f"own field {name} in {cls}"


def _classify_method(fn: ast.FunctionDef | ast.AsyncFunctionDef, cls: str, module: str, model: str,
                     ctx: ModelContext, computes: dict[str, list[tuple[str, bool]]]) -> tuple[str, str]:
    name = fn.name
    if name in BLAST_METHODS:
        return "blast", f"{name}() override in {cls}"
    computed = computes.get(name, [])
    stored = [f for f, is_stored in computed if is_stored]
    if stored:
        return "blast", f"{name}() computes stored field {', '.join(stored)} in {cls}"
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
              ctx: ModelContext) -> list[tuple[str, str]]:
    """(kind, reason) for each changed statement of a model class; kind is touched, blast or additive."""
    out: list[tuple[str, str]] = []
    computes = _computed_fields(node)
    for stmt in node.body:
        if not _overlaps(stmt, lines):
            continue
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(_classify_method(stmt, node.name, module, model, ctx, computes))
            continue
        name = _target(stmt)
        call = _field_call(getattr(stmt, "value", None))
        if name and call is not None:
            out.append(_classify_field(name, call, node.name, module, model, ctx))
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
    return out or [("touched", f"class {node.name}")]
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_changes.py -q`
Expected: 19 passed.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/changes.py tests/test_changes.py
git commit -m "Change analysis: tell overrides and ORM effects from own additions

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Selector — additive changes are explained, not selected; rule (f)

**Files:**
- Modify: `src/odoo_ci/selector.py`
- Test: `tests/test_selector.py`

**Interfaces:**
- Consumes: `ChangeSet.additive` (Task 2).
- Produces:
  - `MODEL_WIDE_TESTS: dict[str, tuple[str, ...]]`: `"16.0": ("/base:TestModelDeprecations",)`; `"17.0"`, `"18.0"`, `"19.0"`: `("/base:TestModelDeprecations", "/base:TestEveryModel")`. These are standard post_install tests in `base` that check every installed model (deprecated `name_get`/`_sql`/…, display names). `TestEveryModel` does not exist in 16.0.
  - **Rule (f):** if any model is in `touched`, `blast` or `additive`, the version's `MODEL_WIDE_TESTS` are selected (when `base` is in scope). Reason: `checks every model; changed: <first model>` plus ` (+N more)` when there are several.
  - `Selection.additive: dict[str, list[str]]` (default `{}`): `changes.additive` without the models that are also touched or high-impact. `Selection.to_json()` adds the key `"additive"`.

- [ ] **Step 1: Write the failing tests.** Rule (f) adds `base`'s two every-model checks to every selection that changes a model, so three existing tests in `tests/test_selector.py` get new expectations (the `TESTS` fixture has no such classes; a class spec counts as one class either way):
  - `test_touched_model_selects_classes_using_it_in_modules_extending_it`: `assert sel.specs == ["/base:TestEveryModel", "/base:TestModelDeprecations", "/psae_a", "/psae_b", "/sale:TestSale", "/sale_stock:TestSaleStock"]`
  - `test_high_impact_change_selects_every_class_using_the_model`: `assert sel.specs == ["/base:TestEveryModel", "/base:TestModelDeprecations", "/psae_a", "/psae_b", "/sale:TestSale", "/sale_stock:TestSaleStock", "/stock:TestPicking"]`
  - `test_new_dependency_runs_whole_and_absorbs_class_specs_with_coverage`: `assert sel.specs == ["/base:TestEveryModel", "/base:TestModelDeprecations", "/psae_a", "/psae_b", "/sale", "/sale_stock:TestSaleStock"]`, `assert (sel.selected_classes, sel.total_classes) == (7, 12)` and `assert sel.to_json()["coverage"] == 0.583` (update its comment: 5 classes + the 2 every-model checks).

Then append:

```python
def test_additive_changes_select_no_class_but_the_model_wide_checks():
    sel = select(ChangeSet(modules=["psae_a"],
                           additive={"sale.order": ["psae_a/models/sale.py: own field x in SaleOrder"]}))
    assert sel.specs == ["/base:TestEveryModel", "/base:TestModelDeprecations", "/psae_a", "/psae_b"]
    assert sel.reasons["/base:TestModelDeprecations"] == ["checks every model; changed: sale.order"]
    assert sel.to_json()["additive"] == {"sale.order": ["psae_a/models/sale.py: own field x in SaleOrder"]}


def test_model_wide_checks_follow_the_version_and_touched_models_are_not_listed_as_additive():
    changes = ChangeSet(modules=["psae_a"],
                        touched={"sale.order": ["psae_a/models/sale.py: action_confirm() override in SaleOrder"]},
                        additive={"sale.order": ["psae_a/models/sale.py: own field x in SaleOrder"],
                                  "res.partner": ["psae_a/models/partner.py: own method _x() in Partner"]})
    sel = select(changes, version="16.0")
    assert "/base:TestModelDeprecations" in sel.specs and "/base:TestEveryModel" not in sel.specs
    assert sel.reasons["/base:TestModelDeprecations"] == ["checks every model; changed: res.partner (+1 more)"]
    assert sel.additive == {"res.partner": ["psae_a/models/partner.py: own method _x() in Partner"]}
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_selector.py -q`
Expected: FAIL: 5 tests. The 3 updated ones and the first new one fail on `sel.specs` (no every-model checks yet); the second new one fails on the missing `/base:TestModelDeprecations`. `ChangeSet` already has `additive` (Task 2).

- [ ] **Step 3: Implement.** In `src/odoo_ci/selector.py`, change the dataclass import to `from dataclasses import dataclass, field`, add after `VIEW_WIDE_TESTS`:

```python
# post_install standard tests that check every installed model (rule f), per Odoo version.
MODEL_WIDE_TESTS: dict[str, tuple[str, ...]] = {
    "16.0": ("/base:TestModelDeprecations",),
    "17.0": ("/base:TestModelDeprecations", "/base:TestEveryModel"),
    "18.0": ("/base:TestModelDeprecations", "/base:TestEveryModel"),
    "19.0": ("/base:TestModelDeprecations", "/base:TestEveryModel"),
}
```

give `Selection` the new field and key:

```python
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
```

add rule (f) right after rule (d)'s block:

```python
    # (f) models: the tests that check every installed model
    changed_models = sorted(set(changes.touched) | set(changes.blast) | set(changes.additive))
    if changed_models:
        more = f" (+{len(changed_models) - 1} more)" if len(changed_models) > 1 else ""
        for spec in MODEL_WIDE_TESTS.get(version, ()):
            if spec.split(":")[0][1:] in in_scope:
                add(spec, f"checks every model; changed: {changed_models[0]}{more}")
```

and replace the final `return`:

```python
    additive = {model: why for model, why in sorted(changes.additive.items())
                if model not in changes.touched and model not in changes.blast}
    return Selection(specs, {s: reasons[s] for s in specs}, selected, total, additive)
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_selector.py -q`
Expected: 10 passed (8 existing + 2 new).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/selector.py tests/test_selector.py
git commit -m "Selector: rule (f) model-wide checks; additive changes are listed, not selected

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Wiring — runner, replay script, `explain`, docs

**Files:**
- Modify: `src/odoo_ci/runner.py` (`Runner._select`)
- Modify: `scripts/replay_selection.py`
- Modify: `src/odoo_ci/cli.py` (`explain`)
- Modify: `docs/cli-json.md`, `docs/backlog.md`, `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`
- Test: `tests/test_cli.py`, `tests/test_docs.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: `orm_members`, `model_members` (Task 1); `analyse_changes(..., members=)` (Task 2); `Selection.additive` (Task 3); `Snapshot.odoo_src` (Phase 1).
- Produces: fast runs store `selection.additive`; `odoo-ci explain` prints it under `not selected:`.

- [ ] **Step 1: Write the failing tests.**

Append to `tests/test_cli.py`:

```python
def test_explain_lists_changes_that_select_nothing(monkeypatch):
    selection = {**SELECTION, "additive": {"res.partner": ["psae_a/models/p.py: own field x in Partner"]}}
    run = run_obj(mode="fast", selection=selection, tags_spec="/psae_a")
    monkeypatch.setattr(cli, "_client", lambda: FakeClient({("GET", "/runs/7"): run}))
    result = runner.invoke(cli.app, ["explain", "7"])
    assert result.exit_code == 0, result.output
    assert "not selected" in result.output and "own field x in Partner" in result.output
```

Append to `tests/test_docs.py`:

```python
def test_contract_documents_additive_changes():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    assert '"additive"' in contract and "checks every model" in contract
```

Append to `tests/test_runner_odoo.py`:

```python
def test_fast_run_treats_own_additions_as_additive_and_runs_the_model_wide_checks(stack):
    extra = stack.repo / "odooci_fixture_two" / "partner_x.py"  # not imported: seen by static analysis only
    extra.write_text('from odoo import fields, models\n\n\nclass Partner(models.Model):\n'
                     '    _inherit = "res.partner"\n\n    x_note = fields.Char()\n\n'
                     '    def _x_label(self):\n        return self.x_note\n')
    try:
        run = start(stack, "fast")
    finally:
        extra.unlink()

    assert run["status"] == "passed", run["error"]
    additive = run["selection"]["additive"]["res.partner"]
    assert "odooci_fixture_two/partner_x.py: own field x_note in Partner" in additive
    assert "odooci_fixture_two/partner_x.py: own method _x_label() in Partner" in additive
    assert "/base:TestModelDeprecations" in run["tags_spec"]
    assert not any(r.startswith("uses ") for rs in run["selection"]["reasons"].values() for r in rs)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_cli.py tests/test_docs.py -q`
Expected: FAIL: `explain` prints no `not selected` section; the contract lacks `"additive"`.

Run (background, ~2 min with `-k`): `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/odoo-ci-testdata uv run pytest tests/test_runner_odoo.py -q -k own_additions`
Expected: FAIL with `KeyError: 'res.partner'`: the runner does not pass members yet, so nothing is additive.

- [ ] **Step 3: Runner.** In `src/odoo_ci/runner.py`, change the index import to `from .index import index_cache_dir, load_index, model_members, orm_members`, and in `_select` replace the `analyse_changes` line with:

```python
        members = model_members(tests, orm_members(snapshot.odoo_src))
        changes = analyse_changes(tree, base, changed_paths(tree, base), index, known, members=members)
```

- [ ] **Step 4: Replay script.** In `scripts/replay_selection.py`, change the index import to `from odoo_ci.index import load_index, model_members, orm_members`, and replace the `analyse_changes` line with:

```python
    members = model_members(tests, orm_members(args.odoo))
    changes = analyse_changes(args.repo, base, changed_paths(args.repo, base), index, known, members=members)
```

and after the `for note in changes.notes:` loop add:

```python
    for model, why in selection.additive.items():
        print(f"additive: {model} <- {why[0]}{f' (+{len(why) - 1} more)' if len(why) > 1 else ''}")
```

- [ ] **Step 5: `explain`.** In `src/odoo_ci/cli.py`, in `explain`'s `human`, after the `for spec in selection["specs"]:` loop:

```python
        additive = selection.get("additive") or {}
        if additive:
            typer.echo("  not selected: changes no other module can reach")
            for model, reasons in additive.items():
                typer.echo(f"  {model}")
                for reason in reasons:
                    typer.echo(f"      ← {reason}")
```

- [ ] **Step 6: Docs.**
  - `docs/cli-json.md`: in the Run example's `"selection"`, add `"additive": {"res.partner": ["psae_x/models/partner.py: own method _x_label() in Partner"]}` after `"coverage": 0.008`. Replace the `selection` bullet with:

```markdown
- `selection` (fast runs only, else `null`): every selected test-tags spec with its reasons, the
  share of the scope's post_install test classes selected, and `additive`: per model, the changes
  no other module can reach (own fields and methods), which select no test of their own. Any
  model change also selects the standard tests that check every model ("checks every model").
```

  - Spec §5: after the `As built (Phase 3)` bullet, add:

```markdown
   - As built (2026-10): a changed statement of a model class counts for rule (b) only when another module, a mixin or the ORM declares the same name, or when the ORM runs it (`@api.constrains/onchange/ondelete`, computes, computed defaults); create/write/unlink, stored computes and required fields are high-impact (c). Own fields and methods no other client code calls are *additive*: listed in `explain`, no class selected. A compute counts as high-impact only for a stored field. Rule (f): any model change selects `base`'s every-model checks (`TestModelDeprecations`, `TestEveryModel`). Measured in `docs/measurements/selection-classify.md`.
```

  - `docs/backlog.md`: remove the bullet starting `- Rule (b) is 87–88% of every selection` and the bullet starting `- Model-wide standard checks, like rule (d)`.

- [ ] **Step 7: Run tests**

Run: `uv run pytest -q`
Expected: all pass.

Run (background, ~15 min): `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/odoo-ci-testdata uv run pytest tests/test_runner_odoo.py -q`
Expected: all pass (17). The new test runs `base`'s two every-model checks for real.

- [ ] **Step 8: Commit**

```bash
git add src/odoo_ci/runner.py src/odoo_ci/cli.py scripts/replay_selection.py docs/cli-json.md docs/backlog.md \
        docs/superpowers/specs/2026-10-02-odoo-ci-design.md tests/test_cli.py tests/test_docs.py tests/test_runner_odoo.py
git commit -m "Fast runs classify model changes; explain lists what selects nothing

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Measure — the Step 0 PRs and every merged PR, before and after

**Files:**
- Create: `scripts/replay_prs.py` (measurement script, not shipped in the package)
- Create: `docs/measurements/selection-classify.md`

No product code. Every number in the measurement doc comes from output recorded in this task. Do not change the rules in this task: a miss or a surprise is a finding.

- [ ] **Step 1: Write `scripts/replay_prs.py`**

```python
"""Replay fast-mode selection over merged PRs, Phase 3 rules vs classified changes (measurement only).

usage: uv run python scripts/replay_prs.py REPO PRS_JSON OUT_TSV ODOO_SRC [ADDONS_DIR ...] [--cache DIR]
PRS_JSON: `gh pr list -R OWNER/REPO --state merged --limit 60 --json number,headRefName,headRefOid,mergeCommit,title`.
REPO must be a scratch clone with the PR heads fetched (`git fetch origin '+refs/pull/*/head:refs/pr/*'`):
the script checks out each PR head and runs `git clean -fdx` there.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from odoo_ci.changes import analyse_changes
from odoo_ci.errors import OdooCiError
from odoo_ci.gitutil import changed_paths, export_tree, merge_base
from odoo_ci.index import load_index, model_members, orm_members
from odoo_ci.manifest import scan_addons
from odoo_ci.scope import client_modules, compute_scope
from odoo_ci.selector import select_tests

BASE_BRANCHES = {"staging", "pre-production", "preproduction", "main", "master", "temp-staging",
                 "staging-backup", "production", "16.0", "17.0", "18.0", "19.0"}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def rule_of(reason: str) -> str:
    if reason.startswith(("changed in this branch", "client module depending", "newly in scope")):
        return "a"
    for prefix, rule in (("checks every view", "d"), ("checks every model", "f"), ("browser test", "e")):
        if reason.startswith(prefix):
            return rule
    return "c" if "high-impact change" in reason else "b"


def per_rule(selection, tests) -> Counter:
    count: Counter = Counter()
    for spec in selection.specs:
        if ":" in spec:
            count[rule_of(selection.reasons[spec][0])] += 1
        else:
            entry = tests.get(spec[1:])
            count[rule_of(selection.reasons[spec][0])] += sum(
                1 for t in (entry.tests if entry else ()) if t.post_install and t.standard)
    return count


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("prs", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("odoo", type=Path)
    parser.add_argument("addons", type=Path, nargs="*")
    parser.add_argument("--cache", type=Path, default=None)
    parser.add_argument("--version", default="18.0")
    args = parser.parse_args()

    std = [*args.addons, args.odoo / "addons", args.odoo / "odoo" / "addons"]
    orm = orm_members(args.odoo)
    prs = [p for p in json.loads(args.prs.read_text())
           if p["headRefName"] not in BASE_BRANCHES and p["mergeCommit"]]
    cols = ["pr", "title", "files", "total", "phase3_sel", "phase3_cov", "new_sel", "new_cov",
            "a", "b", "c", "d", "e", "f", "additive_models", "error"]
    with args.out.open("w") as out:
        out.write("\t".join(cols) + "\n")
        for pr in sorted(prs, key=lambda p: p["number"]):
            row = {"pr": pr["number"], "title": pr["title"][:50]}
            try:
                git(args.repo, "-c", "advice.detachedHead=false", "checkout", "-qf", pr["headRefOid"])
                git(args.repo, "clean", "-qfdx")
                base = merge_base(args.repo, "HEAD", pr["mergeCommit"]["oid"] + "^1")
                index = scan_addons([args.repo, *std])
                roots = client_modules(args.repo)
                scope = compute_scope(roots, index)
                tmp = Path(tempfile.mkdtemp(prefix="replay-base-"))
                try:
                    export_tree(args.repo, base, tmp)
                    base_scope = compute_scope(client_modules(tmp), scan_addons([tmp, *std]))
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
            except (subprocess.CalledProcessError, OdooCiError) as e:
                row["error"] = str(getattr(e, "stderr", "") or e).strip()[-100:]
                out.write("\t".join(str(row.get(c, "")) for c in cols) + "\n")
                continue
            tests = load_index({m: index[m] for m in scope if m in index}, args.cache,
                               cacheable=lambda info: not info.path.is_relative_to(args.repo))
            known = {m for e in tests.values() for m in e.models}
            paths = changed_paths(args.repo, base)
            before = select_tests(analyse_changes(args.repo, base, paths, index, known),
                                  tests, scope, roots, index, args.version, base_scope=base_scope)
            changes = analyse_changes(args.repo, base, paths, index, known,
                                      members=model_members(tests, orm))
            after = select_tests(changes, tests, scope, roots, index, args.version, base_scope=base_scope)
            rules = per_rule(after, tests)
            row.update(files=len(paths), total=after.total_classes,
                       phase3_sel=before.selected_classes, phase3_cov=round(before.coverage, 3),
                       new_sel=after.selected_classes, new_cov=round(after.coverage, 3),
                       additive_models=",".join(after.additive), **{r: rules[r] for r in "abcdef"})
            out.write("\t".join(str(row.get(c, "")) for c in cols) + "\n")
            print(json.dumps(row), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: The Step 0 PRs still hit 5/5.** In the scratch clones under `~/Dev/odoo-ci-phase3/repos` (made in Phase 3; never in `~/Dev/custom`):

```bash
R=$HOME/Dev/odoo-ci-phase3/repos; O18=/home/odoo/odoo-dev/odoo-18.0; E18=/home/odoo/odoo-dev/enterprise-18.0
S="uv run python scripts/replay_selection.py"
git -C $R/psae-aimshee checkout -qf 8053638 && $S $R/psae-aimshee f9713f5 18.0 $O18 $E18 --expect /base:TestInvisibleField
git -C $R/sharjah checkout -qf pr115 && $S $R/sharjah origin/pre-production 18.0 $O18 $E18 \
   --expect /planning:TestUserAccess --expect /web:MobileWebSuite --expect /sharjah_employee_update
git -C $R/sharjah checkout -qf pr116 && $S $R/sharjah 8bb6e3101d36^1 18.0 $O18 $E18 --expect /hr_appraisal:TestHrAppraisalRequestUi
```
Expected: every `--expect` line prints `HIT`. Phase 3's selections were 275/542, 33/699 and 138/778 classes. Record the new numbers and the `additive:` lines.

- [ ] **Step 3: Every merged PR, before and after.** The PR lists and clones exist from the 2026-10-08 replay (`~/Dev/odoo-ci-phase3/prs-*.json`; PR heads fetched as `refs/pr/*`):

```bash
P=$HOME/Dev/odoo-ci-phase3
uv run python scripts/replay_prs.py $P/repos/psae-aimshee $P/prs-psae-aimshee.json $P/classify-aimshee.tsv \
   /home/odoo/odoo-dev/odoo-18.0 /home/odoo/odoo-dev/enterprise-18.0 --cache $P/idxcache-v2
uv run python scripts/replay_prs.py $P/repos/sharjah-batch $P/prs-psae-sharjah-government.json $P/classify-sharjah.tsv \
   /home/odoo/odoo-dev/odoo-18.0 /home/odoo/odoo-dev/enterprise-18.0 --cache $P/idxcache-v2
```
Expected: two TSVs; the replayed PR counts match the 2026-10-08 run (20 and 32). `phase3_sel` equals that run's `new_sel` plus 2 on every PR that changes a model: the "before" selection uses today's selector, so it also gets rule (f). Then summarise per repo: the median coverage before and after, the PRs above 30% and 20% before and after, and the share of classes per rule.

- [ ] **Step 4: Look at what became additive.** For the five PRs with the biggest drop, read the `additive_models` and check the diff of one model file each (`git -C <repo> diff <base> <head> -- <file>`): does "additive" match what the code does? Note every case where it looks wrong (a helper reached through XML `t-call`, a cron, a server action, a `_inherits` delegation) as a finding.

- [ ] **Step 5: Write `docs/measurements/selection-classify.md`** with sections `## Step 0 PRs` (table: PR | expected | hit? | classes Phase 3 → now), `## Merged PRs` (table per repo: median, >30%, >20%, classes per rule, before → after), `## What became additive` (Step 4's reading), `## Findings`.

- [ ] **Step 6: Commit**

```bash
git add scripts/replay_prs.py docs/measurements/selection-classify.md
git commit -m "Measure classified model changes on the Step 0 PRs and 52 merged PRs

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

Report to the user: the hit rate on the Step 0 PRs, the coverage before → after per repo, and every case from Step 4 where "additive" looked wrong.
