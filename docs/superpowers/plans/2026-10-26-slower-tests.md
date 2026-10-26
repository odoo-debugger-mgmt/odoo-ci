# Slower tests (per-test query counts) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** List the post_install tests of a run that execute clearly more SQL queries than on the base branch, without
ever changing a run's status, labels, exit code or the pre-push hook.

**Architecture:** `bootstrap.py` reads Odoo's global query counter around each test and adds `queries` to `result`
events. The runner stores it for worker (post_install) results only. When a baseline labels a run, the scheduler
copies each passing test's baseline count into `base_queries`. The run JSON gets a computed `slower` list, which
`odoo-ci status`, the run table and the dashboard show.

**Tech Stack:** Python 3.12, SQLite (`store.py`), FastAPI daemon, Typer/Rich CLI, plain JS dashboard.

**Spec:** design B as approved in chat on 2026-10-26, evidence in `docs/measurements/query-counts.md`. The design:
capture in bootstrap (test method only, not setUpClass); store `queries` on results, passing tests included,
copied by reuse; compare against the baseline that labels the run, passing tests on both sides only; rule
`queries ≥ base × 1.1` and `queries − base ≥ 20` (constants); report a `slower` list (`test_id`, `queries`,
`base_queries`) in `odoo-ci status` and the dashboard; never blocks; JSON contract: added fields only.

## Global Constraints

- `bootstrap.py` imports only the stdlib at module level (Odoo is imported inside `main`).
- JSON contract (`docs/cli-json.md`): add fields, never change the meaning of existing ones.
- `slower` never affects `status`, `labels`, `log_warnings`, exit codes or `hook run`.
- Thresholds: ×1.1 (`SLOWER_RATIO = (11, 10)`, compared in integers) and `SLOWER_MIN_QUERIES = 20`, both required.
- Commit after each task; message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; stage files
  explicitly (never `git add -A`).
- Unit tests: `uv run --extra dev python -m pytest -q`; real Odoo: with `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0
  ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata`.

## Review Focus

1. A baseline stored before this change (no counts): `slower` is `null` (nothing compared), not `[]` (compared, none).
2. A test that fails on either side is never compared: a failing test's count says nothing about its speed.
3. A reused run copies `queries` but not `base_queries`: it is compared again against the baseline that labels it now.
4. at_install tests (the fresh-database part, `worker == run.workers`) get no count: a fast run installs fewer
   modules there than the baseline, and that case was not measured.
5. Two classes with the same name in two files of one module: the comparison matches on `test_id`, which includes
   the file, not on (module, klass, method).

---

### Task 1: bootstrap reports `queries` per test

**Files:**
- Modify: `src/odoo_ci/bootstrap.py` (docstring event list, `install_hooks`, `main`)
- Test: `tests/test_bootstrap.py`, `tests/test_bootstrap_odoo.py`

**Interfaces:**
- Produces: `install_hooks(result_cls, emitter, tracer=None, queries=None)`. `queries` is a
  `Callable[[], int] | None` that returns the current query counter. When it is given, every `result` event emitted
  from `stopTest` carries `"queries": int` (counter at stopTest minus counter at startTest). Results with no
  startTest (setUpClass errors, `_ErrorHolder`) and every event when `queries` is None carry no `queries` key.
- `main` passes `queries=lambda: odoo.sql_db.sql_counter` (the same attribute in 16.0–19.0).

- [ ] **Step 1: Write the failing tests** in `tests/test_bootstrap.py`

```python
def test_result_events_count_the_queries_of_the_test(tmp_path):
    path = tmp_path / "events.ndjson"
    counter = [100]
    result_cls = type("Result", (FakeResult,), {})
    bootstrap.install_hooks(result_cls, bootstrap.Emitter(str(path)), queries=lambda: counter[0])
    result, a = result_cls(), Sample("test_a")
    result.startTest(a)
    counter[0] += 37
    result.stopTest(a)
    ev = [json.loads(line) for line in path.read_text().splitlines() if '"result"' in line][0]
    assert ev["queries"] == 37


def test_without_a_counter_results_have_no_queries(harness):
    result, _, events = harness
    a = Sample("test_a")
    result.startTest(a)
    result.stopTest(a)
    assert "queries" not in [e for e in events() if e["event"] == "result"][0]
```

In `tests/test_bootstrap_odoo.py::test_bootstrap_reports_every_outcome_on_real_odoo`, add:
`assert isinstance(results[("TestFixtureOutcomes", "test_pass")]["queries"], int)`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_bootstrap.py -k queries`
Expected: FAIL (`install_hooks() got an unexpected keyword argument 'queries'`).

- [ ] **Step 3: Implement.** Store the start count in the `state[test_id]` entry in `startTest`, and add `queries=`
  to the `stopTest` emit only when `queries` is not None. Add `"queries": int` (optional) to the `result` line of the
  module docstring. In `main`, after `import odoo.cli`, pass the counter (`from odoo import sql_db` inside `main`).

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --extra dev python -m pytest -q tests/test_bootstrap.py`
Expected: PASS. Then the real-Odoo file:
`ODOOCI_TEST_ODOO=… ODOOCI_TEST_VENV=… ODOOCI_TEST_DATA=… uv run --extra dev python -m pytest -q tests/test_bootstrap_odoo.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/bootstrap.py tests/test_bootstrap.py tests/test_bootstrap_odoo.py
git commit -m "bootstrap: result events count the queries of each test"
```

### Task 2: store counts, compare with a base run, compute `slower`

**Files:**
- Modify: `src/odoo_ci/store.py` (`MIGRATIONS`, `RESULT_COLUMNS`, `LIST_COLUMNS`, `copy_results`, `_with_counts`,
  new constants and methods), `src/odoo_ci/runner.py` (`result_from_event`, `_at_install_part`)
- Test: `tests/test_store.py`, `tests/test_runner_results.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: `queries` on `result` events (Task 1).
- Produces:
  - results columns `queries INTEGER`, `base_queries INTEGER` (migrations), both in `RESULT_COLUMNS` and
    `LIST_COLUMNS`.
  - `SLOWER_RATIO = (11, 10)` (×1.1 as integers), `SLOWER_MIN_QUERIES = 20` in `store.py`, with a comment pointing to
    `docs/measurements/query-counts.md`.
  - `Store.set_base_queries(run_id: int, base_run_id: int) -> None`: for each `pass` result of `run_id` that has
    `queries`, sets `base_queries` to the `queries` of the `pass` result with the same `test_id` in `base_run_id`.
    It sets NULL when there is none, and it can run again (each call replaces the previous values).
  - `Store.slower(run_id: int) -> list[dict] | None`: `None` when no result of the run has `base_queries`.
    Otherwise a list of `{"test_id", "module", "klass", "method", "queries", "base_queries"}` for the results where
    `queries * 10 >= base_queries * 11` and `queries - base_queries >= SLOWER_MIN_QUERIES`, ordered by
    `queries - base_queries` descending, then `test_id`.
  - `_with_counts` adds `run["slower"] = self.slower(run["id"])`.
  - `copy_results` does not copy `base_queries` (add it to the excluded columns beside `label`, `base_message`,
    `odoo_update`); it does copy `queries`.
  - `runner.result_from_event(event, worker, logfile, *, queries: bool = True) -> dict` adds
    `"queries": event.get("queries") if queries else None`. `_at_install_part` calls it with `queries=False`.

- [ ] **Step 1: Write the failing tests** in `tests/test_store.py` (use the file's existing `store` fixture and the
  way it creates runs). Pass results go through `store.add_result` with `"queries"`:

  - `test_slower_lists_tests_with_clearly_more_queries_than_the_base_run`: base run passes `t1` at 200, `t2` at 200,
    `t3` at 100, `t4` at 300. Head passes `t1` at 220 (+20, ×1.1: listed), `t2` at 219 (+19: not listed), `t3` at
    119 (×1.19 but +19: not listed), `t4` at 329 (+29 but ×1.097: not listed). Also `t5` at 300 against 100 (listed,
    first). After `set_base_queries(head, base)`: `[s["test_id"] for s in store.slower(head)] == [t5, t1]`, and
    `store.get_run(head)["slower"][0] == {"test_id": t5, "module": …, "klass": …, "method": …, "queries": 300,
    "base_queries": 100}`.
  - `test_slower_is_none_when_the_base_run_has_no_counts`: base pass results without `queries`; head with counts →
    `store.slower(head) is None` and `get_run(head)["slower"] is None`. A run with counts compared and nothing over
    the threshold → `[]`.
  - `test_failing_tests_are_never_compared`: base `t1` fails, head `t1` passes at 500; base `t2` passes at 10, head
    `t2` fails with `queries` 500 → `slower(head) is None` (no result got `base_queries`).
  - `test_same_class_name_in_two_files_compares_by_test_id`: base `odoo.addons.m.tests.f1.C.test_x` at 100 and
    `odoo.addons.m.tests.f2.C.test_x` at 500; head the same ids at 100 and 500 → `slower(head) == []`.
  - `test_reused_results_keep_counts_but_not_base_counts`: after `set_base_queries`, `copy_results(head, other)` →
    the copy has `queries` and `base_queries is None`.

  In `tests/test_runner_results.py`: `result_from_event({...,"queries": 42}, 0, log)["queries"] == 42` and
  `result_from_event({...,"queries": 42}, 1, log, queries=False)["queries"] is None`.

  In `tests/test_runner_odoo.py::test_full_run_adds_an_at_install_part_and_workers_skip_at_install_tests`, add: every
  `pass` result with `worker < run["workers"]` has an int `queries`; every result with `worker == run["workers"]`
  has `queries is None`. Read them with `store.results(run_id, ["pass"])`, which returns `LIST_COLUMNS`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_store.py tests/test_runner_results.py -k "slower or queries or compared or test_id"`
Expected: FAIL (`AttributeError: 'Store' object has no attribute 'set_base_queries'`, missing `queries` key).

- [ ] **Step 3: Implement** the Interfaces above. `set_base_queries` is one `UPDATE … SET base_queries = (SELECT
  b.queries FROM results b WHERE b.run_id = ? AND b.status = 'pass' AND b.test_id = results.test_id AND b.queries
  IS NOT NULL LIMIT 1) WHERE run_id = ? AND status = 'pass' AND queries IS NOT NULL`. `slower` is one `SELECT`.
  Compare in integers, never floats: `200 * 1.1` is `220.00000000000003`, which would drop the boundary case `t1`.
  Keep the ratio as the pair `SLOWER_RATIO = (11, 10)` and test `queries * 10 >= base_queries * 11`.

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --extra dev python -m pytest -q tests/test_store.py tests/test_runner_results.py`
Expected: PASS. Then the real-Odoo test:
`… uv run --extra dev python -m pytest -q tests/test_runner_odoo.py -k at_install_part`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/store.py src/odoo_ci/runner.py tests/test_store.py tests/test_runner_results.py tests/test_runner_odoo.py
git commit -m "Store per-test query counts and list tests slower than on the base run"
```

### Task 3: the baseline that labels a run also compares its counts

**Files:**
- Modify: `src/odoo_ci/daemon/scheduler.py` (`Scheduler.after_run`, `Scheduler._label_waiting`)
- Test: `tests/test_scheduler.py`

**Interfaces:**
- Consumes: `Store.set_base_queries`, `Store.slower` (Task 2).
- Produces: wherever a **baseline** labels a run (the `baseline is not None` branch of `after_run`, and each run in
  `_label_waiting`), `store.set_base_queries(run_id, baseline["id"])` runs right after `label_warnings`. This
  includes a carried baseline, whose Odoo update touches nothing in scope. A basecheck never compares: it reruns
  failures only.

- [ ] **Step 1: Write the failing tests** in `tests/test_scheduler.py`. Extend the `finished` helper with an optional
  `queries: dict[str, int] | None` (method → count) that is put on the pass results it adds:

  - `test_the_labelling_baseline_compares_query_counts`: baseline passes `test_a` with 100; fast run passes
    `test_a` with 300 and fails `test_b`. After `after_run(run)`, `store.get_run(run)["slower"]` has one entry,
    `test_a` 300 vs 100. The run's `status` is still `failed` and `labels(store, run) == {"test_b": "new"}`
    (slower changes neither).
  - `test_a_baseline_finishing_later_compares_the_waiting_runs`: fast run first (no baseline: `slower is None`).
    Then a baseline on the same snapshot/base finishes and `after_run(baseline)` → the fast run's `slower` is listed.
  - `test_a_basecheck_never_compares_counts`: no baseline; fast run fails `test_b` and passes `test_a` (300); the
    basecheck from it passes `test_a` at 100 and fails `test_b` → after `after_run(check)`, the fast run's
    `slower is None`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_scheduler.py -k "compare"`
Expected: FAIL (`slower` is `None` in the first two tests).

- [ ] **Step 3: Implement** the two calls.

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --extra dev python -m pytest -q tests/test_scheduler.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/daemon/scheduler.py tests/test_scheduler.py
git commit -m "The baseline that labels a run compares its query counts"
```

### Task 4: show slower tests (CLI, dashboard, contract)

**Files:**
- Modify: `src/odoo_ci/ui.py` (`render_run`, `run_result`), `src/odoo_ci/dashboard.html` (`resultText`, `showRun`),
  `docs/cli-json.md`, `skill/odoo-ci/SKILL.md`
- Test: `tests/test_ui.py`, `tests/test_docs.py`

**Interfaces:**
- Consumes: `run["slower"]` (Task 2): `None` or a list of entries with `test_id`, `module`, `klass`, `method`,
  `queries`, `base_queries`.
- Produces (exact copy):
  - `render_run`, after the label groups (only outside `ON_BASE` modes, and not for `error` runs) when
    `run["slower"]` is non-empty:
    `  {plural(n, 'test')} ran more SQL queries than on the base branch (×1.1 and +20 or more) · odoo-ci status {rid} --json`
    then up to `NEW_SHOWN` lines, each `    {test_name(entry)}  {base_queries} → {queries} queries (+{queries − base_queries})`.
    Plain style (not red or yellow): it is information, not a colour.
  - `run_result`: append `plural(n, 'slower test')` as the last part. When there is no other part, the result is
    `"{pass} passed · {n} slower test(s)"` (` · ` is `f" {DOT} "`).
  - dashboard `resultText`: the same last part `${n} slower test${n === 1 ? "" : "s"}`, after `${counts.pass} passed`
    when nothing else is listed. `showRun`: after the label groups, an `h2` `more SQL queries than on the base branch
    ${n}` and a table with rows: test name, `${base_queries} → ${queries}`, `+${queries - base_queries}`.
  - `docs/cli-json.md`, Run: add `"slower": [{"test_id": "…", "module": "sale", "klass": "TestSale", "method":
    "test_x", "queries": 498, "base_queries": 312}]` to the sample and a bullet: `slower` (since 2026-10-26): passing
    post_install tests that ran at least ×1.1 and at least 20 more SQL queries than in the baseline that labels the
    run (passing there too, same `test_id`), biggest increase first; `[]` when compared and none; `null` when there
    is nothing to compare (no baseline yet, a baseline from before 2026-10-26, a `baseline`/`basecheck` run). It
    never changes `status`, `labels` or exit codes, and the pre-push hook ignores it. Results: add `"queries": 312,
    "base_queries": 300` to the sample and a bullet: `queries` is the test's SQL query count (post_install tests;
    `null` for the at_install part and non-test results); `base_queries` is the same test's count in the labelling
    baseline.
  - `skill/odoo-ci/SKILL.md`, "Reading results": one line: `slower` lists tests that run clearly more queries than on
    the base branch: a performance hint to check, never a failure.

- [ ] **Step 1: Write the failing tests** in `tests/test_ui.py` (use the file's existing console-capture helper):

  - `test_render_run_lists_slower_tests_after_the_labels`: a failed fast run with
    `slower=[{"test_id": "…", "module": "sale", "klass": "TestSale", "method": "test_x", "queries": 498,
    "base_queries": 312}]` → output contains `1 test ran more SQL queries than on the base branch` and
    `sale:TestSale.test_x  312 → 498 queries (+186)`.
  - `test_render_run_says_nothing_without_slower_tests`: `slower` `None` and `[]` → no `SQL queries` in the output.
  - `test_run_result_keeps_the_pass_count_beside_slower_tests`: a passed run with `counts={"pass": 40}`, no labels,
    two slower entries → `run_result(run) == "40 passed · 2 slower tests"`. A run with `labels={"new": 1}` and one
    entry → `"1 new · 1 slower test"`.

  In `tests/test_docs.py`: `test_contract_documents_slower_tests` asserts that `'"slower"'` and `'"base_queries"'` are in
  `docs/cli-json.md`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_ui.py tests/test_docs.py -k slower`
Expected: FAIL (the text is missing).

- [ ] **Step 3: Implement** the copy above in `ui.py`, `dashboard.html`, `docs/cli-json.md`, `SKILL.md`.

- [ ] **Step 4: Run the whole unit suite**

Run: `uv run --extra dev python -m pytest -q`
Expected: PASS. Open the dashboard on a run with slower tests (`odoo-ci dashboard` against a store where Task 3's
scenario ran, or a temporary store) and check the line and the section render.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/ui.py src/odoo_ci/dashboard.html docs/cli-json.md skill/odoo-ci/SKILL.md tests/test_ui.py tests/test_docs.py
git commit -m "Show tests that run more SQL queries than on the base branch"
```

### Task 5: real-Odoo check and docs

**Files:**
- Modify: `docs/backlog.md` ("From the runbot source": per-module stats done as `slower`; left: setUpClass counts,
  at_install tests, 16/17/19 not measured), `docs/superpowers/specs/2026-10-02-odoo-ci-design.md` (phase status:
  one line), a new handoff `docs/handoff/2026-10-26-slower-tests-done.md` (what changed, the executor's calls, the
  suite result, the next prompt).

- [ ] **Step 1: Run the real-Odoo suite in the background** (~30 min):
  `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0
  ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q`
  Expected: all pass, or only failures whose expectations predate this change (fix those and say so in the handoff).
- [ ] **Step 2: Write the backlog, spec and handoff updates.**
- [ ] **Step 3: Commit**

```bash
git add docs/backlog.md docs/superpowers/specs/2026-10-02-odoo-ci-design.md docs/handoff/2026-10-26-slower-tests-done.md
git commit -m "Slower tests: backlog, spec status and handoff"
```
