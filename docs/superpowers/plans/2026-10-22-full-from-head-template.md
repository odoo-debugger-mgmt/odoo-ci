# `--full` From a Fresh Install of the Head Tree — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `odoo-ci run --full` runs its post_install tests on a database where the head tree's client modules
were installed from scratch (`-i <roots>`, no tests), as psxrunbot's `install_all` build does. Today it uses the base
template plus `-u <changed>` / `-i <new>`. The fresh install is cached per head-tree content, so a second `--full` of
the same tree reuses it.

**Architecture:**
- A new "head" kind of template in `templates.py`:
  - key: the content of the head tree's module folders (`tree_key`);
  - build: `-i <head roots>` on an empty database;
  - kept: its build's error/warning events and printed tracebacks, stored on the template row, so that every run
    using it reports them, the first one and later ones alike.
- `runner._execute`, in `full` mode, clones the head template instead of the base template and skips `_prepare`.
- The base template is not built for `full` runs.
- The at_install part (a fresh database per run) is unchanged.

**Tech Stack:** Python 3.12, SQLite, PostgreSQL (`createdb -T`), pytest, `uv`.

**Spec:** roadmap rows 5–6 (`docs/roadmap.md`); `docs/measurements/runbot-coverage.md` gap 3;
`docs/measurements/runbot-builds-2026-10-21.md` (psxrunbot's `install_all` → `test_post_install` restore);
`docs/backlog.md` "Runbot parity". The user's decision (2026-10-22): "Yes, always" — `--full` always matches runbot
with a fresh install of the head tree, cached per tree so reruns of the same tree reuse it. The user also asked for
autonomous execution: the other design calls below are the executor's, listed in the handoff.

## Design decisions
- **User:** `--full` always uses a fresh install of the head tree.
- **Executor's calls:**
  - **Only `full` mode** uses the head template.
    - `failed` (`rerun-failed`) keeps the base template plus `-u`. After a fix the tree has changed, so a head
      template would cost a full install for each "few minutes" rerun.
    - `baseline` already is a fresh install of its tree (the base template).
    - `fast`, `changed`, `module` and `tags` keep the base template plus `-u` (speed).
    - The guide says that a post_install failure seen only in `--full` should be confirmed with `--full`, not
      `rerun-failed`.
  - **`tree_key(tree, roots, index)`:** sha256 over the relative path and content of every file in the module
    folders of `roots`, skipping `__pycache__/`, `*.pyc` and `.git`. It covers the working tree as it is on disk,
    including uncommitted files (odoo-ci tests the checkout), or the `--committed` export.
  - **Template key:** `template_key(..., kind="head")`. The base keys must stay unchanged (existing templates stay
    valid), so `kind` enters the payload only when it is `"head"`.
  - **Templates table:** new columns `kind TEXT` (`NULL` means base) and `events_json TEXT`. The latter holds the
    build's `log_error`/`log_warning` events and its stray traceback blocks (`{"events": [...], "strays": [...],
    "log": "<path>"}`).
  - **gc:** keep `max_templates` base templates (as now) and at most `MAX_HEAD_TEMPLATES = 2` head templates, most
    recently used first.
  - **A failed head install** is not cached (`status = "failed"`). The run records what `_prepare` records on
    failure: the `log:` errors, the `stderr` results, an `install` result with "installing <roots> failed (exit N)",
    and status `error` with the same run error text. The template's events become results only through the runner.
  - **Results of a head template, on every run that uses it:**
    - `log_error` events → `log_error_result(event, None, log)`;
    - stray blocks → `stderr` results (the shared helper `stray_results(blocks, worker, logfile)`);
    - `log_warning` events → the run's `WarningCollector`.

    Runbot's `install_all` build fails on errors and printed tracebacks and turns yellow on warnings; here they
    are results, labelled against the baseline like any other.
  - **Phases:** the head build announces `phase="template"`, like the base build.

## Global Constraints
- Base template keys must not change: `template_key(version, shas, content_key, scope, demo)` returns today's value.
- Every database name starts with `odooci_`. `bootstrap.py` is untouched. Static analysis never imports Odoo.
- Never write to the client checkout: `tree_key` only reads.
- TDD per step. Commit per task with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files explicitly.
- Unit suite: `uv run --extra dev python -m pytest -q`. Real Odoo: see `CLAUDE.md`, in the background.

## Review Focus
1. **The same tree, run twice:** the second `--full` reuses the head template, builds nothing, and reports the same
   install-time `log:`/`warn`/`stderr` results as the first. Covered by
   `test_a_second_full_run_of_the_same_tree_reuses_the_head_template` (real Odoo).
2. **A head install that fails:** the run ends `error` with an `install` result, and no `ready` head template is
   left. Covered by `test_a_failing_head_install_is_an_install_error`.
3. **Editing one file in a module** changes `tree_key`; touching `__pycache__` does not. Covered by
   `test_tree_key_follows_module_files_only`.
4. **Base template keys stay stable:** covered by an exact-value assertion in `test_template_key_is_stable_and_sensitive`.
5. **gc never drops a base template to make room for head templates**, and the reverse. Covered by
   `test_gc_keeps_base_and_head_templates_apart`.

---

### Task 1: `tree_key` and the head template key

**Files:** Modify `src/odoo_ci/templates.py`. Test `tests/test_templates.py`.

**Interfaces:**
- Produces:
  - `tree_key(tree: Path, roots: list[str], index: dict[str, ModuleInfo]) -> str` (16 hex digits);
  - `template_key(version, shas, content_key, scope, demo, kind: str = "base") -> str`.

- [ ] **Step 1: failing tests.**
  - `test_tree_key_follows_module_files_only`:
    - build a tree with modules `a/` and `b/` (manifests and a `.py` each), plus a top-level `README`;
    - the key changes when `a/models.py` changes, or when a new `a/data/x.xml` appears;
    - it does not change when `a/__pycache__/m.pyc` or `README` changes;
    - it does not change when a module not in `roots` changes.
  - In `test_template_key_is_stable_and_sensitive`:
    - pin today's base value (copy it from a run of the current code before changing anything);
    - assert that `kind="head"` gives another key.
- [ ] **Step 2:** run the template tests. Expected: FAIL (`tree_key` is missing; `kind` is an unexpected keyword).
- [ ] **Step 3:** implement. Walk `index[m].path` for each `m` in sorted `roots` that is in `index`, with
  `os.walk`, sorted, skipping the excluded names.
- [ ] **Step 4:** the whole unit suite. Expected: green.
- [ ] **Step 5:** commit: "templates: tree_key and head template keys".

### Task 2: Store and gc of head templates

**Files:** Modify `src/odoo_ci/store.py` (templates schema, `MIGRATIONS`, `JSON_COLUMNS` for `events_json` →
`events`, `put_template(..., kind=None, events=None)`), `src/odoo_ci/templates.py` (`gc`). Test `tests/test_store.py`,
`tests/test_templates.py`.

**Interfaces:**
- Produces:
  - template rows carry `kind` (None or `"head"`) and `events` (dict or None);
  - `MAX_HEAD_TEMPLATES = 2` in `templates.py`.

- [ ] **Step 1: failing tests.**
  - `test_head_templates_store_their_build_events`: a `put_template` round trip with `kind` and `events`.
  - An old database gains both columns.
  - `test_gc_keeps_base_and_head_templates_apart`, with `max_templates=2`:
    - three base and three head templates;
    - gc drops the oldest base template and the oldest head template;
    - it keeps 2 + 2.
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3:** implement. gc ranks the ready templates per kind by `last_used_at`.
- [ ] **Step 4:** the whole unit suite.
- [ ] **Step 5:** commit: "Store head templates with their build events; gc per kind".

### Task 3: Building the head template

**Files:** Modify `src/odoo_ci/templates.py` (`TemplateManager.ensure_head`, a shared `_install` helper with
`_build`). Test `tests/test_templates.py`.

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class HeadTemplate: key: str; dbname: str | None; installed: list[str];
    events: dict; returncode: int | None; timed_out: bool`. `dbname` is None when the install failed.
  - `TemplateManager.ensure_head(*, project_id, env, snapshot, tree, roots, scope, index, logdir, cancel,
    on_build=None) -> HeadTemplate`.
    - A ready row whose database exists is reused: its stored `events`, no build, `last_used_at` touched.
    - Otherwise it builds:
      - `-i roots` into `odooci_tmp_<key>`, renamed to `odooci_tpl_<key>`;
      - events are collected like `_build` does, with strays from `logdir/"template.out"`;
      - `events = {"events": [...], "strays": [...], "log": str(logdir/"template.log")}`;
      - stored with `kind="head"`, then `gc()`.
    - On failure: drop tmp, store status `failed` with the events, and return `dbname=None` with the returncode.
      It does not raise `TemplateError`.
    - On cancel: raise `RunCancelled`.

- [ ] **Step 1: failing tests** (with `templates.run_odoo` monkeypatched, as in
  `test_a_template_build_reports_its_warnings_and_printed_tracebacks`):
  - `test_ensure_head_builds_once_and_keeps_its_events`: the first call builds (`on_build` called, events
    returned); the second call reuses (`on_build` not called, the same events).
  - `test_a_failing_head_install_leaves_no_ready_template`: returncode 255, so `dbname` is None, the row is
    `failed`, and a second call builds again.
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3:** implement. Factor the run_odoo-plus-event-collection part of `_build` into
  `_install(dbname, env, roots, logdir, cancel) -> tuple[WorkerResult, list[dict], list[str]]`, used by both.
- [ ] **Step 4:** the whole unit suite. Expected: green (base template tests unchanged).
- [ ] **Step 5:** commit: "TemplateManager.ensure_head: a fresh install of the head tree, cached per tree".

### Task 4: `--full` runs on the head template

**Files:** Modify `src/odoo_ci/runner.py` (`_execute`, a helper `_head_results`, and
`stray_traceback_results` split into `stray_results(blocks, worker, logfile)` plus the file wrapper). Tests:
`tests/test_runner_results.py` (unit), `tests/test_runner_odoo.py` (real Odoo).

**Interfaces:**
- Consumes: `tree_key`, `template_key(kind="head")`, `ensure_head`, `HeadTemplate` (Tasks 1–3).

- [ ] **Step 1: failing tests.**
  - Unit:
    - `test_stray_results_from_blocks_match_the_file_reader`;
    - `test_head_template_events_become_results`: a function `head_results(events: dict, found: WarningCollector)
      -> list[dict]` turns stored events into `log:` and `stderr` results and feeds warnings to `found`.
  - Real Odoo (in `test_runner_odoo.py`, using the existing fixtures):
    - `test_a_full_run_installs_the_head_tree_fresh`:
      - the client repo of the fixtures has a change that only a fresh install shows: a module whose data file
        has `noupdate="1"` and that the branch changes, so `-u` would not reload it;
      - the test that checks the new value passes in `--full` (and failed before this task);
      - the run's phase history includes `template`, and no `prepare.log` exists.
    - `test_a_second_full_run_of_the_same_tree_reuses_the_head_template`: no `template.log` in the second run's
      directory; the same `log:`/`warn` results.
    - `test_a_failing_head_install_is_an_install_error`: a branch whose module fails to install, so the run is
      `error` with an `install` result.

    Look at the existing fixtures and helpers first, and build the scenarios with them. If a scenario needs a new
    fixture repo commit, add it the way the other tests do (in their scratch clone, never in `~/Dev/custom`).
- [ ] **Step 2:** run the unit tests. Expected: FAIL. Then run the three real-Odoo tests alone. Expected: FAIL.
- [ ] **Step 3: implement.** In `_execute`, when `mode == "full"`:
  - skip the base template;
  - `installed = head.installed`; `to_install = to_update = may_install = []`; `available = set(installed)`;
  - specs from `_specs` as today;
  - `pg.clone(head.dbname, prepared)` and no `_prepare`;
  - add `head_results` to the run's results;
  - on `dbname is None`: add those results plus the `install` result, set the run's error and return `"error"`;
  - the at_install plan, sharding and labels are unchanged.
  - `base_scope` is only needed by `fast`: compute it lazily.
- [ ] **Step 4:** the unit suite, then the real-Odoo suite in the background. Expected: green.
- [ ] **Step 5:** commit: "--full runs its post_install tests on a fresh install of the head tree".

### Task 5: Docs, roadmap, handoff
- [ ] **Step 1: docs.**
  - `guide.md`: "The daily loop" and `--full` describe the fresh install of your tree. The first `--full` of a tree
    builds it (as long as a template build); later ones reuse it. `rerun-failed` uses the base template plus
    `-u`: confirm a failure seen only in `--full` with `--full`.
  - `cli-json.md`: phase `template` also covers the head template.
  - `runbot-coverage.md`: gap 3 covered (Covered 33, with the remaining difference: other modes keep `-u`).
  - `backlog.md`: remove the gap 3 item, or add a smaller one for rerun-failed.
  - `roadmap.md`: rows 5–6 ✓.
- [ ] **Step 2:** final review, fix pass, handoff `docs/handoff/2026-10-22-full-head-template-done.md`, merge, push.
