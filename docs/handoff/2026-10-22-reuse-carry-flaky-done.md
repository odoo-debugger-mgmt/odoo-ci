# Handoff — 2026-10-22: reuse identical runs (row 8); carry-over and flaky (rows 11–12)

## State
- Branches `reuse-runs` (row 8) and `carry-flaky` (rows 11–12, on top of it), merged to `main` after their real-Odoo
  run. Plans:
  - `docs/superpowers/plans/2026-10-22-reuse-identical-runs.md`;
  - `docs/superpowers/plans/2026-10-22-carry-over-and-flaky.md`.
- **Row 8, reuse:**
  - `runner.inputs_key` covers:
    - the database preparation: `full` / `exact` (tags) / `base`;
    - `tree_key` of the in-tree scope modules;
    - base commit, Odoo shas, sorted specs and exclusions;
    - venv path and its installed packages (`venvcheck.probe`), whether Chrome is present, demo;
    - `RESULTS_VERSION` and `code_key()`.
  - When an earlier passed/failed run of a reusable mode has the same key, its results are copied before
    `prepare`, unlabelled except `flaky`. The run gets `reused_from`, a warning and the source's status.
  - `odoo-ci run --no-reuse` (`"reuse": false`) always runs. `failed`, `baseline` and `basecheck` never reuse.
  - A venv that cannot be probed disables reuse for that run.
  - Screenshots are looked up next to the result's own log file.
  - Real-Odoo tests run unless they pass `reuse=True`.
- **Rows 11–12, carry-over (spec §9):**
  - `invalidation.affected` maps `git diff --name-only --no-renames` paths to modules or framework, ignoring
    docs and CI files; unknown commits count as affected.
  - Base templates store `params`. When nothing in scope or installed moved, a ready template carries over to new
    sources: new row, same database, `carried_from`. gc drops a database only when no ready row uses it.
  - `scheduler.find_reference` (exact baseline, else a carried one) labels runs, `ensure_baseline` uses it, and
    `GET /baseline` shows `carried_from_snapshot`.
- **Rows 11–12, flaky (user's decision, the option that read "Rerun failed tours/JS (HttpCase) once on a fresh
  clone"):**
  - workers always clone `prepared`;
  - up to 10 failed post_install browser tests (index `browser`: tours and JS suites) are retried once in one
    process on `<prepared>_retry`;
  - a pass with no logged error labels the failure, and the errors it logged, `flaky`;
  - run status is unchanged. Hook, verdict, `--label flaky`, dashboard and docs know the label.
- **Final reviews** (fresh reviewers, Opus 5.5):
  - row 8: 1 Critical (venv packages and Chrome were missing from the key) and 3 Important (tags family,
    screenshots, real-Odoo tests silently reusing), all fixed;
  - rows 11–12: 4 Important (installed modules outside scope, renames, flaky lost on reuse, retry with logged
    errors), all fixed. The fifth was JS suites in the retry: kept, per your decision.
- **Deferred minors, row 8:**
  - `_reuse` copies a fast run's selection onto other modes;
  - a reused failed run with no baseline queues another basecheck;
  - `code_key` is computed lazily (compute it at daemon start);
  - `full` reuse still pays `ensure_head` when the head template was evicted;
  - a source that "passed, nothing to run" is reused without its explanation;
  - no unit test of `_reuse`.
- **Deferred minors, rows 11–12:**
  - the carry-over hit rate is low on a busy branch (33 of 36 update days touched a core module). Ignoring
    `static/`, `tests/` and `i18n` for templates would triple it; measure on a real scope first;
  - baseline carry-over cannot see modules an update newly brings in;
  - gc counts carried rows, not databases;
  - single-worker runs always clone;
  - `stderr` results of a flaky test stay unlabelled;
  - docs still say `baseline` means "same sources";
  - `affected` has a wrong reason text when a source is missing from the config.
- **Not built:** the "base branch red on current Odoo" label (spec §10). It needs a run that follows an update
  with no client change. Backlog.
