# Runs, sharding and templates (backlog sweep 4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** close the backlog's "at_install part", "Sharding" and "Runbot parity: modes other than --full" items,
and the run/template minors of the 2026-10-22 reviews (rows 5–6, 8, 9, 11–12).

**Architecture:** `runner.py` (run flow, at_install plan, reuse), `sharding.py`, `templates.py`,
`daemon/scheduler.py` (labels of a reused run).

**Spec:** `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`; runbot behaviour in CLAUDE.md.

## Global Constraints
- at_install tests never run on the prepared database; workers always pass `-at_install`.
- Every database odoo-ci creates or drops starts with `odooci_`.

## Review Focus
- A `--tags` spec naming a module the project lacks: no fresh install of it, no crash, a clear warning.
- `rerun-failed` of a `--full` run after the tree changed: a fresh head install of the *new* tree, not a stale one.
- First-run shards: a split from the static index must never run a class twice or drop one (the remainder `-` specs).
- Directory symlink loops in a module folder (`tree_key`).
- gc with several projects: one project's head templates must not evict another's.

---

### Task 1: exact modes install only what the project has
`at_install_plan(..., available: set[str] | None = None)`: tags/failed/basecheck keep the at_install specs of
modules in `available` only; the others are dropped with a run warning
(`/x: not installed in this project; its at_install tests are not run`).
- [ ] `test_exact_modes_skip_the_at_install_tests_of_modules_the_project_lacks`.

### Task 2: the test index of what the at_install plan needs
`runner`: `tests` loads `spec_modules(specs)` for exact modes, `to_install | may_install | to_update` otherwise.
- [ ] `test_needed_index_modules_per_mode` (pure helper `index_modules(mode, specs, to_install, may_install, to_update)`).

### Task 3: rerun-failed of a `--full` run uses the fresh install
A `failed` run whose source run is `full` prepares its database like `full`: `ensure_head` of the current tree
(cached per tree, rebuilt when it changed), no `-u`.
- [ ] Real-Odoo `test_rerun_failed_of_a_full_run_keeps_the_fresh_install` (a `noupdate` record the branch
  changes: the full run fails a test expecting the old value, its rerun fails too; before: `-u` kept the old value
  and the rerun passed).

### Task 4: first-run shard weights
- `SUITE_SECONDS = {("web", "WebSuite"): 900.0, ("web", "MobileWebSuite"): 450.0}` (parity check, aimshee) in
  `heuristic_weight`; `_leaves(module, tests, target, entry=None)` falls back to the index's post_install classes
  (heuristic weights) when the module has no per-test history; `_leaves` ignores rows whose method does not start
  with `test` (setUpClass errors).
- [ ] `test_web_suites_are_heavy_on_a_first_run_and_go_to_separate_workers`,
  `test_setupclass_rows_are_not_leaves`.

### Task 5: reused runs
- A reused run's warnings include the source's (minus its own reuse note), so "nothing to run" keeps its reason.
- `Scheduler.after_run` of a reused run with no baseline labels from the source run's finished basecheck on the same
  key instead of queueing another.
- [ ] `test_a_reused_run_keeps_the_sources_warnings` (runner unit with a fake store row) and
  `test_a_reused_run_is_labelled_by_its_sources_basecheck`.

### Task 6: templates
- gc: `max_templates` / `MAX_HEAD_TEMPLATES` count distinct databases, head templates per project; failed template
  rows older than a day are removed.
- `tree_key` follows directory symlinks (once per real directory).
- `--full` does not export the base tree it does not use.
- [ ] `test_gc_keeps_head_templates_per_project`, `test_gc_counts_databases_not_carried_rows`,
  `test_gc_removes_old_failed_rows`, `test_tree_key_follows_directory_symlinks_once`.

### Task 7: docs and backlog
- guide: a `--full` run's head-install results are yours (the fresh install of your tree); backlog cleanup with
  rulings for the items not done.
