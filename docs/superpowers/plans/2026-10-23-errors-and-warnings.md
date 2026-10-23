# Errors and warnings (backlog sweep 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** close the backlog's "Errors and warnings (runbot parity)" items and the two warning items of "Labels and baselines".

**Architecture:** `bootstrap.py` (inside the project venv) reports more precisely; `worker.py`/`runner.py`
turn its events into results; `fingerprint.py` makes per-run noise disappear from fingerprints.

**Tech Stack:** Python 3.12 stdlib (bootstrap), pytest.

**Spec:** `docs/superpowers/specs/2026-10-02-odoo-ci-design.md` (§ failure classification); runbot's
checks: `~/Dev/.other/runbot/runbot/models/build_config.py` `_check_log`/`_check_warning` (any
`Traceback (most recent call last):` in the step's log → ko; any WARNING log line → warn).

## Global Constraints
- `bootstrap.py` imports only the stdlib at module level; it runs on Odoo 16–19 (Python 3.10–3.12).
- JSON contract (`docs/cli-json.md`): add fields, never change meaning.
- A result that names no test keeps `test_id = "stderr"` for printed tracebacks (labels compare with stored baselines).

## Review Focus
- A thread exception or unraisable exception raised after the emitter is closed (interpreter shutdown) must still be printed, never lost or crash.
- A stray traceback both printed (`traceback.print_exc()`) and hooked must not be counted twice.
- Fingerprints of existing results (`home`, `tmp`, … roots) must not change.
- A run that stops early (install failure, nothing to run, cancel) keeps the warnings it collected, once.
- The per-logger warning cap must not hide a warning from the base comparison in a way that makes every run `new`.

---

### Task 1: stray tracebacks name their test
**Files:** `src/odoo_ci/bootstrap.py`, `src/odoo_ci/worker.py`, `src/odoo_ci/runner.py`, `src/odoo_ci/templates.py`; tests `tests/test_bootstrap.py`, `tests/test_worker.py`, `tests/test_runner_results.py`.

**Interfaces:**
- bootstrap emits `{"event": "stray", "traceback": str, "test": id|null}` from `threading.excepthook` and
  `sys.unraisablehook` (block text as Python's default hooks print it: `Exception in thread NAME:\nTraceback…` /
  `Exception ignored in: OBJ\nTraceback…`), and does not print it. After `Emitter.close()` the hooks fall back to
  the original hooks.
- `worker.stray_blocks(out: Path) -> list[tuple[str, str | None]]`: printed blocks of `out` (test None) followed
  by the `stray` events of the sibling `.events` file (`out.with_suffix(".events")`).
- `runner.stray_results(blocks: list[tuple[str, str|None]], worker, logfile)`: module/klass/method from the test
  of the first block with that fingerprint. `templates._install` keeps storing plain strings (`[b for b, _ in …]`).

- [ ] `test_thread_exception_is_an_event_with_the_running_test` (bootstrap: start a test, raise in a
  `threading.Thread`, join: one `stray` event, `test` = the test id, traceback has `Exception in thread`; nothing
  printed to stderr — capsys) and `test_unraisable_exception_is_an_event` (`sys.unraisablehook` called with an
  `UnraisableHookArgs`-like object), `test_hooks_fall_back_after_close` (emitter closed → original hook called).
- [ ] `test_stray_blocks_reads_events_next_to_the_out_file` (worker).
- [ ] `test_stray_results_name_the_test` (runner: a pair with a test id → module/klass/method set; same
  fingerprint twice → one result, "(printed 2 times)", first test kept).
- [ ] Implement; `pytest tests/test_bootstrap.py tests/test_worker.py tests/test_runner_results.py` green; commit.

### Task 2: warnings of runs that stop early
**Files:** `src/odoo_ci/runner.py`; test `tests/test_runner_results.py` (or the existing runner unit tests with fakes).
- `_execute` creates the `WarningCollector` before the head template/prepare and stores `found.results()` once in a
  `finally` (also on `RunCancelled`/early `return`); `_run_tests` stops storing them; `_head_install_failed`
  takes `found`.
- [ ] `test_warnings_are_kept_when_prepare_fails` (prepare returns False after a `log_warning` → the run has the
  `warn` result) and `test_warnings_are_kept_when_nothing_is_left_to_run`; implement; green; commit.

### Task 3: traceback block headers
**Files:** `src/odoo_ci/worker.py`; test `tests/test_worker.py`.
- Non-blank lines right after a block's exception line are the message's continuation and are `taken`, unless
  they start with `Exception in thread ` / `Exception ignored in` (a header of the next block).
- [ ] `test_continuation_line_is_not_the_next_blocks_header`, `test_header_right_after_a_block_is_kept`; implement; commit.

### Task 4: filesystem roots from the configuration
**Files:** `src/odoo_ci/fingerprint.py`, `src/odoo_ci/config.py`, `src/odoo_ci/project.py`; test `tests/test_fingerprint.py`.
- `fingerprint.add_filesystem_roots(paths: Iterable[Path]) -> None` adds each absolute path's first segment.
  `load_config` registers `data_dir`, every venv and source path, and `Path.home()`; `resolve_project` registers
  the project root.
- [ ] `test_configured_roots_strip_directories` (`/workspaces/x/odoo/a.py` → `a.py` after registering
  `/workspaces/x`; a route `/my/orders/5` unchanged); `test_load_config_registers_its_paths`; implement; commit.

### Task 5: INFO records with an unraised exception
**Files:** `src/odoo_ci/bootstrap.py`; test `tests/test_bootstrap.py`.
- Below WARNING, a record is reported only when `exc_info[2]` (a traceback) is set: Odoo prints no `Traceback`
  line otherwise, and runbot only reacts to that line.
- [ ] `test_info_with_an_unraised_exception_is_not_reported`; implement; commit.

### Task 6: long messages keep their end
**Files:** `src/odoo_ci/bootstrap.py`; test `tests/test_bootstrap.py`.
- `MAX_MESSAGE = 4000`: longer messages keep the first 2000 and last 2000 chars around `\n[… N chars …]\n`.
- [ ] `test_long_message_keeps_head_and_tail`; implement; commit.

### Task 7: warnings whose text varies per run; cap per logger
**Files:** `src/odoo_ci/fingerprint.py`, `src/odoo_ci/runner.py`; tests `tests/test_fingerprint.py`, `tests/test_runner_results.py`.
- Cleaners: `pid=123` → `pid=?`, `started='11:09:52'` → `started=?`, `descendants-or-self of 123: 2 remaining`
  → `descendants-or-self of ?: N remaining`, `pid is 123` → `pid is ?`.
- `WarningCollector`: at most `MAX_WARNINGS_PER_LOGGER = 20` distinct warnings per logger; later ones add to one
  result per logger, message `more distinct warnings from this logger`, `occurrences` counting them.
- [ ] `test_varying_chrome_and_child_process_warnings_share_a_fingerprint`; `test_distinct_warnings_are_capped_per_logger`; implement; commit.

### Task 8: docs
- backlog: remove the done items; "printed outside logging" → not needed (runbot's `_check_warning` matches
  log lines only). `docs/cli-json.md`: the `stray` event is internal; `stderr` results may now name a test.
