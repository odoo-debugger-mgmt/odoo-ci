# Selection gaps (backlog sweep 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** close the backlog's "Selection" items, the "Minors sweep 2" and "Row 10" minors, the `explain` polish
and the selection-related housekeeping, so that a fast run misses fewer tests a change can break.

**Architecture:** `changes.py` (what a diff touches), `index.py` (static index: new facts per module, so
`INDEX_VERSION` 5 → 6), `selector.py` (rules), `ui.py` (`explain`), `scripts/replay_prs.py`.

**Tech Stack:** Python 3.12 `ast`, `xml.etree`, pytest.

**Spec:** `docs/superpowers/specs/2026-10-02-odoo-ci-design.md` §5 (selection rules), §6 (classification).

## Global Constraints
- Static analysis never imports Odoo. A fast run may select more than needed, never less: when in doubt, a
  change is `touched`, not `additive`.
- `INDEX_VERSION` bumps once (5 → 6) for every new index fact in this plan.

## Review Focus
- A new client model (every line added) must stay additive where it was: no rule here may turn every new class into `touched`.
- `_inherits` chains and cycles (A delegates to B delegates to A) must terminate.
- Views whose `inherit_id` names a view of a module outside the index (not in scope): no crash, view stays model-less.
- Bare field-class names: `from odoo.fields import Date` vs `from datetime import date` vs a local `Json` class.
- Comment-only edits inside a method must stay additive only when *every* changed line of that method is blank/comment.

---

### Task 1: a model with a client report selects `base:TestReports`
**Files:** `src/odoo_ci/index.py`, `src/odoo_ci/selector.py`; tests `tests/test_index.py`, `tests/test_selector.py`.
- `ModuleIndex.reports: tuple[str, ...]`: models with an `ir.actions.report` record (`<record model="ir.actions.report">`
  with `<field name="model">`, or the old `<report model=…>`) in the module's XML (outside `tests/`, `static/`).
- Rule (g'): a model in `touched` or `blast` that a client module (in `roots`) has a report on adds `REPORTS_TEST`,
  reason `renders every report; <model> has client report(s) in <module>`.
- [ ] `test_index_lists_the_models_a_module_reports_on`, `test_a_touched_model_with_a_client_report_selects_test_reports`.

### Task 2: base classes changed with the body
**Files:** `src/odoo_ci/changes.py`; test `tests/test_changes.py`.
- A class present before and after whose `bases` differ (ast.dump) is `touched`, reason `bases of <Class> changed`,
  whatever else changed in it.
- [ ] `test_a_base_class_change_with_a_body_change_is_touched`.

### Task 3: field classification gaps
**Files:** `src/odoo_ci/changes.py`, `src/odoo_ci/index.py`; tests `tests/test_changes.py`, `tests/test_index.py`.
- Own fields named `active`, `company_id`, `name`, `currency_id`, `parent_id` (`ORM_MEANINGFUL_FIELDS`) are
  `touched` (`field active changes ORM behaviour in <Class>`).
- A `Selection` with a literal list and a constant `default` not among its keys is `blast` (`invalid default of <field>`).
- `_inherits` delegation: `ModelDecl.delegates` (the `_inherits` keys). `Members.defined_elsewhere` follows them
  like `_inherit` parents; the selector adds the delegating models of a touched/blast model to rule (b)
  (`delegates to <model> (_inherits), changed in …`).
- A method that computes a *stored* field declared in another module (any name) is `blast`:
  `ModelDecl.stored_computes` (compute method names of `store=True` fields), `Members.stored_compute(model, name,
  module) -> bool`.
- `field_call(value, names=FIELD_CLASSES)`: bare names count only when imported from `odoo.fields`
  (`imported_field_classes(tree) -> frozenset[str]`), used by `class_members` and `changes`; `_is_required_field`
  uses `field_call` (so `Char(required=True)` counts).
- `INDEX_VERSION = 6`.
- [ ] One test per bullet in `tests/test_changes.py` / `tests/test_index.py`, including a `_inherits` cycle.

### Task 4: views given only by `inherit_id`
**Files:** `src/odoo_ci/index.py`, `src/odoo_ci/changes.py`, `src/odoo_ci/runner.py`; tests `tests/test_index.py`, `tests/test_changes.py`.
- `ModuleIndex.views: tuple[tuple[str, str], ...]`: (`module.xmlid`, model) of its `ir.ui.view` records that name a
  model. `analyse_changes(..., view_models: dict[str, str] | None = None)`; `_xml` resolves a view without `model`
  through its `inherit_id` (`module.xmlid`, or `xmlid` within the same module) → `view_touched` model.
- [ ] `test_an_inherited_view_without_model_touches_its_parents_model`, `test_an_unknown_parent_view_leaves_it_model_less`.

### Task 5: line-level precision
**Files:** `src/odoo_ci/changes.py`; test `tests/test_changes.py`.
- `old` comes from `gitutil.show_file` (unstripped).
- Changed lines that are blank or comment-only are dropped before classification (inside a method too).
- Line counts use `split("\n")` (git's numbering), not `splitlines()` (form feeds).
- [ ] `test_a_comment_only_edit_inside_a_method_is_additive`, `test_a_file_starting_with_blank_lines_keeps_old_line_numbers`,
  `test_form_feed_does_not_shift_line_numbers`.

### Task 6: additive list, replay rules, explain
**Files:** `src/odoo_ci/selector.py`, `scripts/replay_prs.py`, `src/odoo_ci/ui.py`, `src/odoo_ci/runner.py`; tests `tests/test_selector.py`, `tests/test_ui.py`, `tests/test_replay.py` (if any).
- `Selection.additive` leaves out `view_touched` models; `rule_of` maps "opens a form or runs a browser" → `b'`,
  "renders every report" → `g`, "ran …" → `t`, "delegates to" → `b`.
- `explain` shows a class under every reason group it has, not only its first; the specs dropped later because
  their module is not installed are listed under `dropped` (`Selection.dropped`, stored in `selection`).
- [ ] tests; implement.

### Task 7: housekeeping and docs
- `test_overrides_of_other_modules_mixins_and_the_orm_touch`: add a super-less override.
- `docs/cli-json.md`: runs stored before 2026-10-08 have no `selection.additive`; `worker == run.workers` is the
  at_install part; `selection.dropped`.
- guide: how to see a baseline in backoff (`odoo-ci baseline status` shows the errored/cancelled latest run).
- backlog: remove done items; VIEW_WIDE_TESTS stays hard-coded (ruling); cross-module test bases → its own item.
