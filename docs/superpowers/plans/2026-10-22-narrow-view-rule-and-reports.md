# Narrow Rule (b) for Views; Select `base:TestReports` — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a faster fast run, with one more check.
- **Narrower rule (b) for views.** A model touched only by a view change selects only the test classes that use
  that model and either open a form (`Form(`) or run a browser. Today it selects every class that mentions the model.
  Measured before (`docs/measurements/selection-classify.md`): about −10% of the selected classes on aimshee, −4% on
  sharjah, and aimshee #5 went from 241 to 111.
- **`base:TestReports`.** It renders every QWeb report, client ones included, and is selected when a client report
  changes (an `ir.actions.report` record or a report template). Today it is never selected.

**Architecture:**
- `changes._xml` records a view's model under a new `ChangeSet.view_touched` kind instead of `touched`. It records
  report changes in `ChangeSet.reports`:
  - a record of model `ir.actions.report`;
  - a `<template>`, or a view of type qweb, whose raw XML calls `web.html_container`, `web.external_layout`,
    `web.internal_layout` or `web.basic_layout`.
- `index.TestClass` gains `forms: bool`: the class body calls `Form(`. `INDEX_VERSION` + 1.
- `selector`:
  - rule (b) handles `view_touched` models that are not also in `touched`/`blast` with the narrow filter, reason
    `opens a form or runs a browser on <model>, view changed in <path>`;
  - a new rule (g): `changes.reports` and `base` in scope add `/base:TestReports`, reason `renders every report;
    changed: <first>`;
  - `changed_models` for rule (f) includes `view_touched`, as it did through `touched`.

**Tech Stack:** Python 3.12 (`ast`, `xml.etree`), pytest, `uv`.

**Spec:** roadmap row 10; `docs/backlog.md` "Selection" (narrow rule (b) for views; `base:TestReports`). Executor's
calls (autonomous, 2026-10-22).
- "A model with a client report changes" also selects TestReports in the backlog idea. That needs a model → reports
  map of the client tree, so it is deferred (backlog line kept, narrowed).

## Global Constraints
- Static analysis never imports Odoo. TDD; commit per task; stage files explicitly.
- `selection.reasons` stays a dict of spec → reasons (JSON contract unchanged; new reason texts only).

## Review Focus
1. **A model touched by both a view and Python code:** the wide rule (b) applies (the code change wins). Covered by
   `test_a_model_touched_by_code_and_view_keeps_the_wide_rule`.
2. **A `<template inherit_id="web.external_layout_standard">` change:** a report change. Covered by
   `test_report_templates_and_actions_are_report_changes`.
3. **A website `<template>`** (no layout call): a view change, not a report change. Same test.
4. **`base` not in scope** (cannot happen in practice, but the rule must check it): no `/base:TestReports`. Covered
   by `test_reports_rule_needs_base_in_scope`.

---

### Task 1: Index `forms`, changes `view_touched` and `reports`
**Files:** `src/odoo_ci/index.py`, `src/odoo_ci/changes.py`. Tests: `tests/test_index.py`, `tests/test_changes.py`.
- [ ] **Step 1: failing tests.**
  - `test_test_classes_know_whether_they_open_a_form`: one class uses `Form(self.env['sale.order'])` and another
    does not.
  - `test_a_view_change_touches_its_model_through_view_touched`: an XML form-view change for `res.partner` puts
    `res.partner` in `view_touched`, not in `touched`; `views` is unchanged.
  - `test_report_templates_and_actions_are_report_changes`: three changes.
    - An `ir.actions.report` record change gives `reports == ["<path>: <id>"]`.
    - A `<template>` calling `web.external_layout` gives a report change.
    - A `<template>` without a layout gives no report change, but it is still a view.
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3:** implement. The existing selector tests that expect a view's model in `touched` move to
  `view_touched`. Update them in this task.
- [ ] **Step 4:** unit suite green. **Step 5:** commit "changes: view_touched and report changes; index: forms".

### Task 2: Selector rules
**Files:** `src/odoo_ci/selector.py`. Test: `tests/test_selector.py`.
- [ ] **Step 1: failing tests.**
  - `test_a_view_change_selects_form_and_browser_classes_only`: for `res.partner` in `view_touched`, three classes
    use `res.partner`: one with `forms=True`, one browser, and one plain. Only the first two are selected.
  - `test_a_model_touched_by_code_and_view_keeps_the_wide_rule`.
  - `test_a_report_change_selects_base_test_reports`.
  - `test_reports_rule_needs_base_in_scope`.
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3:** implement as in Architecture.
- [ ] **Step 4:** unit suite; real-Odoo suite (background). **Step 5:** commit "Selection: narrow view rule; select
  base:TestReports on report changes".

### Task 3: Docs
- [ ] `guide.md` ("Why these tests"): the narrowed view rule and the report rule.
- [ ] `backlog.md`: remove the narrow-(b) item; narrow the TestReports item to "a model with a client report changes".
- [ ] `roadmap.md` row 10 ✓.
- [ ] Final review, handoff `docs/handoff/2026-10-22-selection-views-reports-done.md`, merge, push.
