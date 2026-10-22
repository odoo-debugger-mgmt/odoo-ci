# Handoff — 2026-10-22: `--full` from a fresh install of the head tree (roadmap rows 5–6)

## State
- Merged to `main` together with rows 9, 10 and 13–14 (integration branch), after one combined real-Odoo run.
  Plan: `docs/superpowers/plans/2026-10-22-full-from-head-template.md`.
- **User's decision:** `--full` always runs post_install tests on a fresh install of the tree, as psxrunbot's
  `install_all` build does.
- **`templates.py`:**
  - `tree_key` hashes the files of every in-tree module in scope, roots and in-tree dependencies (submodules, a
    `modules =` subset), without bytecode;
  - `template_key(..., kind="head")` leaves base keys unchanged;
  - `TemplateManager.ensure_head` builds `-i <roots>` with no tests, cached per tree. It stores the build's
    `log_error`/`log_warning` events and printed tracebacks on the row (`events_json`);
  - gc keeps base and head templates apart (`MAX_HEAD_TEMPLATES = 2`).
- **`runner.py`:**
  - `full` mode clones the head template (no base template, no prepare);
  - `head_results` replays the stored events into every run that uses the template;
  - a failed install is an `install` result and status `error`;
  - `without_known` keeps the at_install part from reporting the same install errors again.
- **Proved by `test_a_full_run_installs_the_head_tree_fresh_and_reuses_it`:**
  - a `noupdate` record the branch changes. The old code (`-u`) failed TestFresh, which I watched; the new code
    passes it in both runs;
  - the second run builds nothing;
  - its install-time warning comes from the head replay (worker None).
- **Calls made** (executor's):
  - only `full` uses the head template; `rerun-failed` stays on base plus `-u` (guide and backlog say so);
  - a failed head install is not cached.
- **Final review** (fresh reviewer, Opus 5.5): 0 Critical, 2 Important (both fixed: the head key missed in-tree
  dependencies, so al-umnia's `submodules = true` setup would reuse a stale install; and `--full` reported install
  errors twice), 7 Minor.
- **Deferred minors:**
  - full mode still exports the unused base tree;
  - after a `--full` on new sources, the base template is built by the follow-up basecheck;
  - `MAX_HEAD_TEMPLATES` is global, not per project;
  - `tree_key` hashes dotfiles and swap files, and does not follow directory symlinks;
  - the guide does not yet say that the head install's results are the user's;
  - failed template rows are never removed;
  - typing nits (`_install` returns a bare tuple; a mutable dict in a frozen dataclass).
