# Traced Impact Map (roadmap rows 15–19) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** spec phase 6. Fast runs select the tests whose recorded execution reached a changed client function
("traced"), instead of every class that mentions the changed model (static rule (b)/(c)), where a trace exists. Row 15
first measures what tracing costs. The rest goes ahead only if a traced baseline costs less than **1.5×** an untraced
one (executor's go/no-go threshold, decided before measuring).

**Architecture:**
- **Tracer (row 16, spec §8):** `bootstrap.py`, standard library only.
  - When `ODOOCI_TRACE_ROOTS` (`os.pathsep`-separated client module folders) is set and `sys.monitoring` exists
    (3.12+), it registers a `PY_START` callback under its own tool id.
  - The callback records `(path relative to its root's parent, co_qualname)` for code under a root and returns
    `DISABLE` for everything, so each code object costs one call.
  - `startTest` calls `sys.monitoring.restart_events()`, so each test records its own set.
  - Hits outside any test (`setUpClass`, module setup) go into the next test that starts.
  - `stopTest` emits `{"event": "trace", "test": id, "functions": [[path, qualname], …]}`.
  - Threads (HttpCase servers) count toward the running test.
- **Store (row 17):** table `impact(run_id, path, qualname, test)`, filled from `trace` events of traced runs. `Store.impact_tests(run_id,
  functions) -> dict[(path, qualname), set[test_id]]`.
- **Traced runs (row 17):** baselines run traced when `[general] trace = true` (default true if the go/no-go
  passes). `runner._run_tests` passes the env var to workers; `run_odoo` gets `extra_env`.
- **Selection (row 18):**
  - `changes.py` records, for each changed client `.py` statement inside a function, the function as
    `(relpath, qualname)`, on both sides of the diff (`ChangeSet.functions`).
  - `selector.select_tests(..., impact=...)`: the classes of the tests that reached a changed method are added
    to the static rules (spec §5: "union of both"; a final review found that replacing rules (b)/(c), as first
    planned, dropped tests). Their reason is `ran <qualname>, changed in <path>`.
  - A function not in the map (new code, never executed) falls back to the static rules. So do XML, assets and
    fields.
  - The run looks up the impact map of its reference baseline (`scheduler.find_reference`, on the same base
    commit).
- **Measurement (row 19):** replay over aimshee PRs with a traced baseline: selected classes vs static, and whether
  the classes that failed in the PR's real full run are still selected (recall).

**Spec:** design spec §5 (traced map), §8 (tracer), phase 6; roadmap rows 15–19; `docs/backlog.md` "Selection"
(traced impact map). Executor's calls throughout (autonomous execution, 2026-10-22): the go/no-go threshold, the
function-level granularity (the spec's), and the hybrid rule above.

## Global Constraints
- `bootstrap.py` imports only the standard library at module level; the tracer is off unless the env var is set,
  and a no-op below Python 3.12.
- Static analysis never imports Odoo.
- TDD; commit per task; stage files explicitly.

## Review Focus
1. **A test calling a client function only in `setUpClass`:** its class still counts as reaching that function
   (hits carry over into the next test).
2. **A changed function never traced** (new code): it falls back to the static rule, never "nothing selected".
3. **Tours:** server-side client code reached during a tour counts toward that tour test.
4. **No trace data:** selection is exactly today's static selection.

---

### Task 0 (row 15): Measure
- [ ] Run `~/Dev/.other/odoo-ci-coverage/measure_coverage.py` with the aimshee clone as a baseline-like run. Run it
  on aimshee's client modules plus the standard modules most often selected for them (`account`, `sale`, `stock`,
  `point_of_sale`), on one worker, on an idle machine.
- [ ] After Task 1, add the `ODOOCI_TRACE_ROOTS` variant to the same script and measure it.
- [ ] Record wall times, overhead ratios and map sizes in `docs/measurements/tracing-overhead.md`. Decide go/no-go
  against 1.5×.

### Task 1 (row 16): Tracer in bootstrap
- **Tests** (`tests/test_bootstrap.py` style; read how they run bootstrap):
  - `test_traced_runs_emit_the_client_functions_each_test_reached`;
  - `test_hits_before_any_test_go_to_the_next_test`;
  - `test_no_trace_without_the_env_var`.

### Task 2 (row 17): Store and traced baselines
- **Tests:**
  - `test_trace_events_fill_the_impact_table`;
  - `test_baselines_run_traced_when_configured` (the worker env carries the roots).

### Task 3 (row 18): Hybrid selection
- **Tests:**
  - `test_changed_functions_are_recorded_on_both_sides`;
  - `test_a_traced_function_selects_the_tests_that_ran_it`;
  - `test_an_untraced_function_falls_back_to_the_static_rule`;
  - `test_without_impact_data_selection_is_unchanged`.

### Task 4 (row 19): Replay measurement, docs, roadmap, handoff.
