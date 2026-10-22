# Handoff — 2026-10-22: narrower view rule, `base:TestReports` (roadmap row 10)

## State
- Branch `selection-views`, merged to `main` with rows 9 and 13–14 and pushed after one combined real-Odoo run.
  Plan: `docs/superpowers/plans/2026-10-22-narrow-view-rule-and-reports.md`. Executor's calls (the user asked for
  autonomous execution on 2026-10-22).
- **`changes.py`:**
  - a view's model goes to `ChangeSet.view_touched`, not `touched`;
  - `ChangeSet.reports` collects:
    - `ir.actions.report` records;
    - views or templates calling a report layout (`web.html_container`, `web.external_layout`, …);
    - views or templates inheriting a report document or layout (`REPORT_PARENT`: `*.report_*`, `*_document`,
      `*_layout*`).
- **`index.py`** (`INDEX_VERSION` 4; row 9 then takes 5):
  - `TestClass.forms` (`Form(` in the class or a same-module base);
  - `TestClass.calls` (methods called on self/cls);
  - `ModuleIndex.form_helpers` (non-test functions anywhere under `tests/`, imported or not, that open a form,
    e.g. account's `init_invoice`).
- **`selector.py`:**
  - rule (b'): a model changed only in its views selects the classes using it that open a form themselves or
    through a helper of any module, or run a browser;
  - rule (g): `/base:TestReports` on report changes (`base` in scope);
  - rule (f) and `MODEL_CHECKS` still see view-changed models.
- **`ui.py`:** `explain` groups "forms and tours on changed views" and "standard checks … (reports)".
- **Replay** (20 aimshee PRs, `~/Dev/.other/odoo-ci-phase3/repos/psae-aimshee`): 2043 selected classes on `main`,
  1868 now (−8.6%). #5 goes from 241 to 126. TestReports is now selected on the report PRs (#5, #6, #7, #9, #12, #13,
  #16).
- **Final review** (fresh reviewer, Opus 5.5): 0 Critical, 2 Important, both fixed:
  - classes opening a form through a test helper were dropped (about 12% of the narrowed classes);
  - inherited report documents were not report changes (106 of 108 in the 18.0 client repos).
- **Deferred minors:**
  - `additive` lists models whose views changed;
  - `cli-json.md` does not name the two new reason families;
  - `scripts/replay_prs.py` `rule_of` counts both new reasons as rule b;
  - `explain` groups a class by its first reason;
  - selecting TestReports "when a model with a client report changes" (backlog).
