# Daemon and labels (backlog sweep 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** close the backlog's "Labels and baselines" section: the spec's "base branch red on current Odoo"
report (§10), background runs limited to configured hours / idle time (§9), labels a basecheck can give to
results that name no module, preemption races, side effects of `GET /baseline`, and the fetcher hook's error
handling.

**Architecture:** `daemon/scheduler.py` (labels, baseline queueing), `daemon/executor.py` (queue loop),
`daemon/fetcher.py`, `daemon/app.py`, `store.py` (one new result column), `config.py` (two settings),
`ui.py`/`cli.py`/`dashboard.html` (show the new field).

**Tech Stack:** Python 3.12, SQLite, FastAPI, pytest.

**Spec:** `docs/superpowers/specs/2026-10-02-odoo-ci-design.md` §9 ("Background runs can be limited to idle time
/ configured hours"), §10 ("If it also fails in the run that followed a source update with no client change, it is
reported as **base branch red on current Odoo**").

## Global Constraints
- JSON contract (`docs/cli-json.md`): add fields, never change meaning. Labels keep their values: a failure that
  is red on the base branch since an Odoo update stays `baseline`; a new field says why.
- Defaults keep today's behaviour (background runs at any time).
- Store columns are added through `store.py`'s column list (ALTER TABLE on open).

## Review Focus
- An Odoo update *and* a base-branch commit between two baselines: no "since the Odoo update" claim (the client changed too).
- `background_hours` across midnight (`20:00-07:00`), equal bounds, invalid text → a config error naming the setting.
- A background baseline waiting for its hours must not block interactive runs, nor make the executor spin.
- A run preempted at the very moment it finished must keep its status and labels.
- `GET /baseline` for a repo never run: no project row created, no export.

---

### Task 1: "base branch red on current Odoo" (`odoo_update`)
**Files:** `src/odoo_ci/store.py`, `src/odoo_ci/daemon/scheduler.py`, `src/odoo_ci/ui.py`, `src/odoo_ci/dashboard.html`; tests `tests/test_scheduler.py`, `tests/test_store.py`, `tests/test_ui.py`.

**Interfaces:**
- results column `odoo_update TEXT` (JSON `odoo_update`: str | null), e.g. `"odoo 36ae520f → 840e84e9"`.
- `store.previous_baseline(project_id: int, base_sha: str, before_id: int, snapshot: dict) -> dict | None`:
  the latest finished baseline (passed/failed, this RESULTS_VERSION) of the same base commit, id < before_id, on
  another snapshot.
- `store.set_odoo_update(ids: dict[int, str]) -> None`.
- `scheduler.mark_odoo_breaks(store, run_id, base_run: dict) -> None`: for `run_id`'s `baseline`-labelled
  failures whose (test identity, fingerprint) the previous baseline (above) did not have, set `odoo_update` to
  `describe_update(previous.snapshot, base_run.snapshot)` (changed sources only, 8-char shas). Called after every
  `label_against` (exact or carried baseline, basecheck).
- [ ] `test_a_failure_new_on_the_base_branch_since_an_odoo_update_says_so` (baseline B1 on snapshot S1 without
  the failure, baseline B2 on S2 with it, same base_sha; run on S2 → label `baseline`, `odoo_update ==
  "odoo aaaaaaaa → bbbbbbbb"`); `test_no_odoo_update_claim_when_the_base_commit_changed_too` (B1 on another
  base_sha → null); `test_a_failure_already_red_before_the_update_has_no_odoo_update`.
- [ ] ui: `render_failures` prints `red on the base branch since the Odoo update (odoo aaaaaaaa → bbbbbbbb)` under
  such a result; the run summary's "not yours" line adds `, N since the Odoo update`. Dashboard shows the same text.
- [ ] Implement; `pytest tests/test_scheduler.py tests/test_store.py tests/test_ui.py` green; commit.

### Task 2: background runs within hours / idle time
**Files:** `src/odoo_ci/config.py`, `src/odoo_ci/store.py`, `src/odoo_ci/daemon/executor.py`, `src/odoo_ci/daemon/__main__.py`; tests `tests/test_config.py`, `tests/test_daemon.py` (executor), `tests/test_store.py`.

**Interfaces:**
- `[general] background_hours = "20:00-07:00"` (local time, `HH:MM-HH:MM`, may cross midnight; unset = any
  time) → `Config.background_hours: tuple[int, int] | None` (minutes of the day); `background_idle_minutes = 0`
  → `Config.background_idle_minutes: int`.
- `config.background_allowed(cfg, now: datetime, last_interactive: float | None) -> bool`.
- `store.next_queued(background: bool = True)`; `store.last_interactive_activity() -> float | None`
  (latest `created_at`/`finished_at` of a non-background run).
- `Executor(..., may_run_background: Callable[[], bool] = lambda: True)`: `_loop` asks the store for background
  runs only when it returns True; with nothing runnable it waits (`_wake.wait(60)`).
- [ ] `test_background_hours_cross_midnight`, `test_background_hours_must_be_hh_mm_ranges` (ConfigError naming
  `background_hours`), `test_idle_minutes_wait_after_an_interactive_run`; `test_executor_leaves_a_baseline_queued_outside_its_hours`
  (fake runner: an interactive run queued after it still runs); implement; green; commit.

### Task 3: basecheck labels for results that name no module
**Files:** `src/odoo_ci/daemon/scheduler.py`; test `tests/test_scheduler.py`.
- `label_against(..., rerun_only=True)`: a result with no module is labelled `baseline` when the basecheck has
  the same (test identity, fingerprint) (the same stray traceback or install error printed on the base branch);
  otherwise it stays unlabelled. The warning for the rest says how to get a baseline when background baselines
  are off: `… labels them (odoo-ci baseline run: background baselines are off)`.
- [ ] `test_a_basecheck_that_printed_the_same_stray_traceback_labels_it_baseline`,
  `test_the_unlabelled_warning_names_baseline_run_when_background_baselines_are_off`; implement; commit.

### Task 4: preemption races
**Files:** `src/odoo_ci/daemon/executor.py`, `src/odoo_ci/daemon/scheduler.py`; tests `tests/test_daemon.py`, `tests/test_scheduler.py`.
- After taking a background run and setting `_current`, the executor checks `has_queued_interactive()`; if one
  arrived in between, it leaves the background run queued and loops (no start).
- A preempted run is requeued only when its status is `cancelled`; one that finished goes to `on_finished`.
- `Scheduler.ensure_baseline` and `_queue` of a baseline hold a lock: two threads cannot queue two baselines.
- [ ] `test_an_interactive_run_queued_while_a_baseline_is_taken_runs_first`,
  `test_a_baseline_that_finished_as_it_was_preempted_is_not_requeued`,
  `test_two_threads_ensuring_a_baseline_queue_one`; implement; commit.

### Task 5: `GET /baseline` reads only
**Files:** `src/odoo_ci/daemon/app.py`, `src/odoo_ci/store.py`, `src/odoo_ci/sources.py`; test `tests/test_daemon.py`.
- `store.find_project(root: Path) -> dict | None` (no `last_used_at` bump); `SourceManager.current_shas(version) ->
  dict[str, str]` (rev-parse only, no export; SourceError as `current`). Unknown project → `baseline: null,
  pending: null`.
- [ ] `test_baseline_status_does_not_touch_the_project_or_export_sources`; implement; commit.

### Task 6: fetcher hook errors
**Files:** `src/odoo_ci/daemon/fetcher.py`; test `tests/test_fetcher.py` (or wherever `Fetcher.tick` is tested).
- The project's fetch result stays `ok` when `ensure_baseline` fails; that failure (any exception) is recorded as
  `baseline/<name>` and logged; `tick` always saves `last_fetch`.
- [ ] `test_a_baseline_error_does_not_hide_the_fetch_result_or_stop_the_tick`; implement; commit.

### Task 7: docs
- `docs/cli-json.md` (`odoo_update`), `docs/guide.md` (background hours, the new line), `docs/backlog.md` (remove
  the done items), config template comments if `config init` writes them.
