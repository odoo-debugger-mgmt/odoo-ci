# Carry-Over Across Odoo Updates; Flaky Browser Tests — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** spec phase 5.
1. **Carry-over (spec §9).** When the Odoo snapshot moves (a daily fetch), a base template and a baseline stay valid
   if the diff touches neither the framework nor any module in the project's scope. Today any move rebuilds the
   template (10–30 min) and waits for a new baseline.
2. **Flaky (spec §10, "Tours").** A failed browser test (tour or JS suite) is retried once on a fresh clone of the
   prepared database. A pass on retry labels the failure `flaky`, and its logged errors too (user's decision,
   2026-10-22).

**Architecture:**
- **`invalidation.py`:** `affected(cfg, version, old: dict, new: dict, scope: set[str]) -> list[str]` returns
  reasons, empty when nothing in scope moved. It runs `git diff --name-only old..new` per source repo whose sha
  changed (read-only) and maps each path:
  - odoo `addons/<m>/…`, `odoo/addons/<m>/…`, enterprise or themes `<m>/…` → module `m`, which counts when `m` is
    in scope;
  - repo docs/CI (`.github/`, `doc/`, `README*`, `LICENSE*`, `CONTRIBUTING*`, `.tx/`) → ignored;
  - anything else → framework, which always counts.

  A repo missing an object (sha not fetched) counts as affected.
- **Templates:**
  - `TemplateManager.ensure` (base kind), when no ready template exists for the key, looks for a ready base template
    of the same project whose stored `params` (version, client content key, scope, demo) are equal, and whose
    snapshot `affected(...)` says nothing for the scope;
  - such a template is reused under the new key: a new row with the same `dbname` and `carried_from` = the old key;
  - a run warning says `template carried over from Odoo <old short shas> (the update touches nothing in scope)`;
  - gc drops a database only when no other ready row uses its `dbname`.
- **Baselines:** `Scheduler.find_reference(project_id, snapshot, base_sha)` returns `find_baseline` exact, or else
  the latest finished baseline with that `base_sha` whose snapshot moved without affecting its scope. That scope is
  the modules of the baseline's `tags_spec`. Every former `find_baseline` call in the scheduler and `GET /baseline`
  goes through it. A carried baseline is shown as such (`baseline status`: `carried_from_snapshot`).
- **Flaky:**
  - Workers always clone `prepared` (also with one shard), so `prepared` stays fresh for the retry.
  - After the workers and the at_install part, `runner._retry_browser_failures` reruns the failed post_install
    browser tests (fail/error results from workers, `klass`/`method` set, `TestClass.browser` per the test index), at
    most `MAX_RETRIED = 10`, in one Odoo process on a new clone `<prepared>_retry`.
  - Retry results are not stored as results.
  - Each test that passes on retry gets label `flaky` on its result, and on the `log:` results with the same
    `(klass, method)`.
  - With more than 10 failed browser tests, none is retried, and a run warning says why (a shared cause, not
    flakiness).
  - The scheduler labels only unlabelled results, so `flaky` stays.
  - Run `status` is unchanged (a test did fail). Exit codes and the hook ignore `flaky`.

**Tech Stack:** Python 3.12, git CLI, SQLite, pytest, `uv`.

**Spec:** design spec §9 (Scheduler & invalidation), §10 (Classifier: `flaky`), "Tours" (retry once on a fresh
clone); roadmap rows 11–12; user decision 2026-10-22 ("Tours once, fresh clone"). Executor's calls are marked in
the handoff.
- "Base branch red on current Odoo" (spec §10) is deferred: it needs a run that follows an update with no client
  change. Backlog line kept.
- No background rebuild/full run on invalidation: the next run builds lazily, as today.

## Global Constraints
- Read-only git on source repos (`git diff` only). DB names start with `odooci_`.
- JSON contract grows only: label `flaky`; run warning texts; `baseline status` field `carried_from_snapshot`;
  template rows are internal.
- TDD; commit per task; stage files explicitly.

## Review Focus
1. **An update touching `stock` with `stock` in scope:** no carry-over. Touching only `l10n_mx`: carry-over. Covered
   by `test_affected_maps_paths_to_modules_and_framework` (the spec's own example).
2. **A framework change** (`odoo/models.py`): always affected. Same test.
3. **gc with a carried template:** dropping the old row must not drop the database the new row uses. Covered by
   `test_gc_keeps_a_database_another_row_uses`.
4. **A browser test that fails twice:** it stays unlabelled (normal labelling). Covered by
   `test_retry_labels_only_tests_that_pass_again`.
5. **Many failed tours** (> 10): no retry, a warning. Same test file.

---

### Task 1: `invalidation.affected`
**Files:** create `src/odoo_ci/invalidation.py`; test `tests/test_invalidation.py`.
- [ ] Failing test `test_affected_maps_paths_to_modules_and_framework`:
  - a fake odoo git repo with two commits;
  - changes in `addons/stock/models/x.py` give `["odoo: stock/models/x.py"]`-style reasons when `stock` is in
    scope, and `[]` when it is not;
  - a change in `odoo/models.py` → affected;
  - a change in `README.md` → not affected.

  Add `test_unknown_commits_count_as_affected`.
- [ ] Implement, unit suite, commit "invalidation: what an Odoo update touches in a scope".

### Task 2: Template carry-over
**Files:** `src/odoo_ci/store.py` (templates `params_json`, `carried_from`), `src/odoo_ci/templates.py` (`ensure`,
`gc`, `Template.carried_from`), `src/odoo_ci/runner.py` (the carry-over warning). Tests: `tests/test_templates.py`.
- [ ] Failing tests:
  - `test_a_template_is_carried_over_when_the_update_misses_the_scope` (`affected` monkeypatched);
  - `test_a_template_is_rebuilt_when_the_update_touches_the_scope`;
  - `test_gc_keeps_a_database_another_row_uses`.
- [ ] Implement, unit suite, commit "Templates carry over Odoo updates that miss the scope".

### Task 3: Baseline carry-over
**Files:** `src/odoo_ci/daemon/scheduler.py` (`find_reference`), `src/odoo_ci/daemon/app.py` (`/baseline`),
`src/odoo_ci/store.py` (`baselines_for_base(project_id, base_sha)`). Tests: `tests/test_scheduler.py`,
`tests/test_daemon.py`.
- [ ] Failing tests:
  - `test_a_baseline_carries_over_an_update_that_misses_its_scope`;
  - `test_a_baseline_does_not_carry_over_an_update_in_its_scope`, which also checks that `ensure_baseline` then
    queues one.
- [ ] Implement, unit suite, commit "Baselines carry over Odoo updates that miss their scope".

### Task 4: Flaky retry
**Files:** `src/odoo_ci/runner.py` (`work` always clones; `_retry_browser_failures`; `MAX_RETRIED`), `src/odoo_ci/ui.py`
(the `flaky` group, verdict, `LABEL_MEANING`), `src/odoo_ci/cli.py` (`LABELS`). Tests: `tests/test_runner_results.py`
(pure helpers), `tests/test_ui.py`, `tests/test_cli.py`, `tests/test_runner_odoo.py`.
- [ ] Failing tests:
  - `test_retry_candidates` (pure):
    - only worker fail/error results of browser classes are picked;
    - at_install-part results are not;
    - `log:` results are not picked themselves;
    - none at all above 10.
  - `test_retry_labels_only_tests_that_pass_again` (pure helper `flaky_ids(results, retried: dict[test_id,
    status]) -> list[int]`, including the `log:` results of a test that passed).
  - UI:
    - group `flaky (failed, then passed on a retry)`;
    - verdict `1 yours, 1 flaky`;
    - `failures --label flaky`.
  - Real Odoo `test_a_tour_that_fails_once_is_flaky`: a fixture HttpCase test that fails when a marker file
    is absent and creates it (fails on the first run, passes on the retry). Its result is labelled `flaky`.
- [ ] Implement, unit suite, real-Odoo suite, commit "Failed browser tests are retried once on a fresh clone: flaky".

### Task 5: Docs
- [ ] `guide.md` (labels: flaky; carry-over in "Baselines"), `cli-json.md` (label `flaky`, `carried_from_snapshot`),
  `SKILL.md` (flaky: rerun to confirm, do not fix), `backlog.md`, `roadmap.md` rows 11–12 ✓.
- [ ] Final review, handoff, merge, push.
