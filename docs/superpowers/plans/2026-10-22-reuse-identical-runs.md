# Reuse Results for Identical Inputs — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a run whose inputs are identical to an earlier finished run of the same project copies that run's results
instead of running Odoo. A run after an amend, a no-op rebase or a second `odoo-ci run` on an unchanged tree is then
instant, as runbot does with its build fingerprints (`runbot.build.params._compute_fingerprint`).

**Architecture:**
- `runner._execute` computes an `inputs_key` once the specs are known, before `prepare`.
- It finds the latest reusable run of the project with that key (`Store.find_reusable`).
- On a hit, it copies that run's results (labels cleared) and run fields (`workers`, `selection`), adds a run warning
  naming the source run, and finishes with that run's status. The scheduler then labels as usual.
- `odoo-ci run --no-reuse` (and `"reuse": false` in the API body) always runs.

**Tech Stack:** Python 3.12, SQLite, Typer, FastAPI, pytest, `uv`.

**Spec:** roadmap row 8; `docs/backlog.md` "From the runbot source" (Reuse results for identical inputs). The user
asked for autonomous execution on 2026-10-22: the design calls below are the executor's, listed in the handoff.

## Design decisions (executor's calls)
- **`inputs_key`:** sha256 of a JSON with sorted keys, 16 hex digits:
  - `mode_family`: `"full"` for `full` (fresh head install), `"base"` otherwise (base template plus `-u`);
  - `tree`: `templates.tree_key(tree, roots, index)`, the run's tree as tested (working tree or `--committed`
    export);
  - `base_sha`;
  - `snapshot`: `snapshot.shas()`;
  - `specs`: sorted;
  - `exclude`: the per-version exclusions;
  - `at_install`: `dataclasses.asdict(at_install)` or None;
  - `results_version`: `store.RESULTS_VERSION`;
  - `code`: a hash of odoo-ci's own `*.py` files (`code_key()`), so a new odoo-ci never reuses old results;
  - `python`: the venv's python path;
  - `demo`.
- **Reusable runs:** same project and same key; `status` `passed` or `failed`; mode in `fast`, `changed`, `module`,
  `tags`, `full`; `reused_from IS NULL` is not required, since a copy of a copy is the same results. Latest first.
- **Modes that never reuse:**
  - `failed` (rerun-failed): it exists to check a fix or a flaky failure;
  - `baseline` and `basecheck`: baselines have their own reuse (`find_baseline`).
- **Copied:** every result row except `id`, `run_id`, `label` and `base_message`; then the run's `workers` and
  `selection` (fast mode stores its own selection anyway), and `status`. Log files keep pointing at the source run's
  folder: the copied `logfile` paths are the source's.
- **Visible:**
  - a run warning: `results reused from run N (same tree, sources, base commit and tests; odoo-ci run --no-reuse to
    run again)`;
  - the run's new `reused_from` field (JSON contract: a new nullable field).
- **Where the check sits:** after the template (needed for `available`/specs) and before `prepare`. The template is
  cached, so a hit costs seconds. A `--full` run computes it after `ensure_head`, cached per tree as well.

## Global Constraints
- The JSON contract only grows (`reused_from`, `reuse` in the POST body).
- TDD per step. Commit per task with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files explicitly.

## Review Focus
1. **A tree changed by one byte in a module:** no reuse. Covered by `test_inputs_key_follows_every_input`.
2. **A cancelled or errored earlier run:** never reused. Covered by `test_find_reusable_skips_unfinished_and_other_modes`.
3. **`rerun-failed` on an unchanged tree:** it runs, it does not reuse. Same test.
4. **Labels:** copied results come unlabelled and get labelled against the current baseline. Covered by
   `test_reused_results_are_unlabelled_copies`.
5. **`--no-reuse`:** always runs. Covered by `test_run_no_reuse_sends_reuse_false` (CLI) and the runner test.

---

### Task 1: Inputs key and store support
**Files:** `src/odoo_ci/runner.py` (`inputs_key`, `code_key`), `src/odoo_ci/store.py` (runs column `inputs_key`,
`reused_from`; `find_reusable`, `copy_results`). Tests: `tests/test_runner_results.py`, `tests/test_store.py`.

**Interfaces:**
- Produces:
  - `inputs_key(*, mode: str, tree_key: str, base_sha: str, snapshot: dict, specs: list[str],
    exclude: tuple[str, ...], at_install: AtInstall | None, python: str, demo: bool | None) -> str`;
  - `code_key() -> str` (cached per process);
  - `Store.find_reusable(project_id: int, key: str, before: int) -> dict | None` (runs with `id < before`);
  - `Store.copy_results(source_run: int, run_id: int) -> int` (rows copied);
  - run fields `inputs_key`, `reused_from` (in `RUN_FIELDS`).
- [ ] **Step 1: failing tests.**
  - `test_inputs_key_follows_every_input`: changing any single argument changes the key; reordering specs does not.
  - `test_find_reusable_skips_unfinished_and_other_modes`:
    - runs with the same key: a cancelled one, an errored one, a `failed`-mode one, and a passed `fast` one;
    - the passed `fast` run is found;
    - a later passed `full` run with the same key is preferred (latest);
    - `before` excludes the current run.
  - `test_reused_results_are_unlabelled_copies`: `copy_results` copies 3 results with labels and `base_message`
    set, and the copies have `label` and `base_message` None and the same message, status and fingerprint.
- [ ] **Step 2:** run them. Expected: FAIL (missing names).
- [ ] **Step 3:** implement. Migrations: `("runs", "inputs_key", "TEXT")`, `("runs", "reused_from", "INTEGER")`.
- [ ] **Step 4:** unit suite green. **Step 5:** commit "Inputs key of a run; store finds and copies reusable runs".

### Task 2: Runner reuses, CLI `--no-reuse`
**Files:** `src/odoo_ci/runner.py` (`_execute`), `src/odoo_ci/cli.py` (`run --no-reuse`), `src/odoo_ci/daemon/app.py`
(`RunCreate.reuse: bool = True`). Tests: `tests/test_cli.py`, `tests/test_runner_odoo.py`.
- [ ] **Step 1: failing tests.**
  - CLI: `test_run_no_reuse_sends_reuse_false`. The body has `"reuse": False` with `--no-reuse`; the default is True.
  - Real Odoo: `test_an_identical_second_run_reuses_the_results`.
    - Two `module` runs of `odooci_fixture_two` on the unchanged stack.
    - The second run has `reused_from == first id`, the same `{(klass, method): status}`, no `worker-*.log` in its
      folder, and the warning.
    - A third run with `reuse=False` in its args runs (it has a `worker-0.log`).
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3: implement.** In `_execute`, after `at_install` is computed and before `phase="prepare"`:
  - compute the key and store it on the run (`update_run(inputs_key=…)`);
  - if `args.get("reuse", True)` and the mode is reusable and `find_reusable` finds a source:
    - copy its results;
    - `update_run(reused_from=…, workers=…, selection=…)` (selection only when this run has none);
    - add the warning;
    - return the source's status.

  The phase order means the `prepare` database is never created.
- [ ] **Step 4:** unit suite; the new real-Odoo test alone; then the real-Odoo suite in the background.
- [ ] **Step 5:** commit "Identical runs reuse the earlier results; run --no-reuse".

### Task 3: Docs, roadmap, handoff
- [ ] Docs:
  - `guide.md` ("The daily loop": a run with the same inputs reuses results, `--no-reuse`);
  - `cli-json.md` (`reused_from`, `reuse`);
  - `skill/odoo-ci/SKILL.md` (a reused run's results are as valid as a fresh run's; use `--no-reuse` to check a
    flaky failure);
  - `backlog.md` (remove the item);
  - `roadmap.md` row 8 ✓.
- [ ] Final review, fix pass, handoff `docs/handoff/2026-10-22-reuse-done.md`, merge, push.
