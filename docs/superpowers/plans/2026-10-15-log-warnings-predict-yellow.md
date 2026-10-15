# WARNING Lines: Predict Runbot's Yellow Build Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** odoo-ci tells the user whether their branch adds WARNING log lines, which turn runbot's build yellow. Each distinct warning becomes a `warn` result, labelled `new` or `baseline` like failures. Warnings never fail a run.

**Architecture:**
- `bootstrap.py` emits a `log_warning` event for every WARNING record.
- A per-run `runner.WarningCollector` keeps one result per distinct warning, from prepare, the workers and the at_install part, with an occurrence count. It stores them once, after the test processes end.
- The store counts `warn` results apart from failures. The scheduler labels them against the full baseline by logger and cleaned message.
- The CLI's run summary says `runbot: yellow, …` and lists the new ones.

**Tech Stack:** Python 3.12, SQLite, Typer, Rich, pytest, `uv`. The real-Odoo tests need Odoo 18 sources (`ODOOCI_TEST_*` variables).

**Spec:** the backlog item "Report WARNING lines" (`docs/backlog.md`, section "From the runbot source (2026-10-13)") and runbot's checker (`~/Dev/.other/runbot/runbot/models/build_config.py`: `_check_warning` at l.1441, `_check_error` at l.1412). The user's answers (2026-10-15) are recorded under Design decisions.

## Design decisions (agreed with the user on 2026-10-15)

- **Purpose: predict runbot's colour.** On runbot, any line matching `^<timestamp> <pid> WARNING ` turns the build `warn` (yellow), never red. The useful signal is *new* warnings: the ones the branch adds. Most client projects already log WARNINGs on their base branch. Evidence from the user's runs:
  - psae-thg-ingredients run 42: 239 WARNING lines but only 6 distinct ones;
  - psae-aimshee run 34: 263 lines, 4 distinct;
  - psae-el-etihad run 36: 14,209 copies of one Owl error.
- **Tracebacks keep failing (user's choice).** In a yellow build, runbot's `_check_error` returns `warn` before its traceback check. So on runbot, a traceback logged at INFO and a printed (`stderr`) traceback only show as yellow there.
  - odoo-ci keeps both as failures: they are real bugs, and the build turns red once the warnings are gone.
  - The run summary and the result detail say that runbot would only show them as yellow.
  - ERROR/CRITICAL lines turn runbot red either way; nothing changes for them.
- **Storage: results with status `warn` (user's choice, option A).** Each distinct warning is one row in `results`:
  - `test_id` `log:<logger>`, `level` `WARNING`;
  - `fingerprint` of the cleaned message (as for `log:` errors);
  - `label`, and a new column `occurrences`: how many times it was logged in the run;
  - `module`/`klass`/`method`/`worker`/`log_tail`/`logfile` of the first occurrence.

  JSON contract additions only:
  - a status value `warn`, `counts.warn`, a result field `occurrences`, and `level` and `occurrences` in result listings;
  - a run field `log_warnings` (`{"new": n, "baseline": n, "unlabelled": n}`, only non-zero keys), named so it does not clash with the run's `warnings` (odoo-ci's own notices).

  `labels`, `failed`, `status` and exit codes keep their meaning: they never count warnings.
- **Which records:** level ≥ WARNING and < ERROR, from any logger (runbot's regex counts every WARNING line, `py.warnings` too), with or without a traceback. Records Odoo lowered while retrying a test (levelname `_WARNING`) are skipped, as runbot's regex does (`\d+ WARNING`).
- **One row per distinct warning per run.** Warnings are deduplicated by (`log:<logger>`, fingerprint), across prepare, the workers and the at_install part. A registry load repeats field warnings in every process.
- **Labels come from full baselines only.** A warning matches the baseline when the baseline has a `warn` row with the same `test_id` and fingerprint, wherever it was logged: the test that logged it first depends on sharding.
  - A basecheck reruns failures only and cannot reproduce warnings, so warnings alone never queue a basecheck. They stay `unlabelled` until the background baseline for the run's key exists. `ensure_baseline` queues it as today.
  - Runs with only unlabelled warnings wait for that baseline like runs with unlabelled failures.
- **`RESULTS_VERSION` becomes 3.** A baseline recorded before warnings were reported has none, and would label every warning `new`. After the upgrade, the first run per project gets a basecheck and a new background baseline, as with version 2.
- **Not collected:**
  - template builds: base branch only; they are not checked for stray tracebacks either;
  - runs that stop before their tests: prepare failed, nothing to run, cancelled;
  - stray WARNING text printed outside logging.
- **Display:**
  - The run summary prints one `runbot: yellow, …` line, the new warnings (up to 10, `(logged N times)`), and a pointer `odoo-ci results N --status warn`.
  - `odoo-ci failure ID` shows a warning's detail.
  - No new command. The test count in the summary excludes warnings.
- **Parity limits, documented:**
  - a fast or module run sees only the warnings of what it runs;
  - runbot colours its at_install and post_install builds separately, while odoo-ci reports one run;
  - environment-only warnings (a missing wkhtmltopdf or Chrome) appear on the base branch too, so they are labelled `baseline`.

## Global Constraints

- TDD: write the test, watch it fail for the right reason, then the code. Bugs get a failing test first.
- Commit after each task. Messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files explicitly; never `git add -A` (`.mcp.json`, `.claude/` and the sandbox's dotfile placeholders are local).
- Never modify developer checkouts (odoo, enterprise, client repos under `~/Dev/custom`, anything under `~/odoo-dev`). The user's data under `~/.local/share/odoo-ci` is read-only evidence.
- The JSON contract `docs/cli-json.md` is stable: add fields and values, never change what an existing one means.
- `bootstrap.py` imports only the stdlib at module level. Static analysis never imports Odoo.
- Every database odoo-ci creates or drops starts with `odooci_`.
- Unit tests: `uv run --extra dev python -m pytest -q`. Plain `uv run` drops the dev extra, and the `.venv` script shebangs point at the repo's old path, so call pytest through `python -m`.
- Real-Odoo tests: prefix with `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata`.
  - Run them as a harness background task (`run_in_background`), never with `nohup … &` inside a sandboxed call: that process dies with the call.
  - The full suite takes 15–25 minutes; wait for its notification and read its output.
  - The user's daemon shares PostgreSQL. Its run ids differ from the suite's (1–23).
  - Logs in `odoo-ci-testdata/runs/<id>/` append across sessions (ids restart at 1): grep for today's timestamps.
- Check every `-k` filter against the real test names before relying on it.
- Work on a branch `log-warnings` cut from `main`. Do not push.

## Review Focus

1. **A very noisy run.** 14,209 copies of one warning give one `warn` row with `occurrences` 14209. Recording them must not write to SQLite per event: `WarningCollector.add` only touches memory. Test in Task 3 (`test_a_warning_logged_thousands_of_times_is_one_result`).
2. **The same warning from the working tree and from the base export.** `py.warnings` lines name file paths (`/home/…/psae_x/models/a.py:12: DeprecationWarning`). The fingerprint must match across the two trees, or every such warning reads `new`. Test in Task 3 (`test_a_warning_has_the_same_fingerprint_in_the_working_tree_and_the_base_export`).
3. **A WARNING record with a traceback** is a `warn` result, never a failure. A lowered `_WARNING` record is ignored. Test in Task 1 (`test_warnings_are_reported_as_log_warning_events`).
4. **Runs of the base branch** (baseline, basecheck) say `runbot: yellow (N warnings on the base branch)` and never talk about yours. Test in Task 4 (`test_base_branch_runs_count_their_warnings_without_labels`).
5. **A run JSON from an older daemon** (no `log_warnings`, results without `occurrences`/`level`) renders as before, with no `runbot:` line. Test in Task 4 (`test_a_run_without_warning_fields_renders_as_before`).

---

### Task 1: Bootstrap emits `log_warning` events

**Files:**
- Modify: `src/odoo_ci/bootstrap.py` (module docstring; `ErrorLogHandler`)
- Test: `tests/test_bootstrap.py`

**Interfaces:**
- Produces: events `{"event": "log_warning", "logger": str, "level": str, "message": str, "traceback": str|null, "test": id|null}` for records with `WARNING <= levelno < ERROR` whose levelname does not start with `_`. `log_error` events are unchanged.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_bootstrap.py`:

```python
def test_warnings_are_reported_as_log_warning_events(harness):
    result, emitter, events = harness
    logger = logging.getLogger("odoo.fields")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    handler = bootstrap.ErrorLogHandler(emitter)
    logger.addHandler(handler)
    try:
        a = Sample("test_a")
        result.startTest(a)
        logger.warning("Field %s: unknown parameter %r", "x.y", "tracking")
        try:
            raise ValueError("at warning")
        except ValueError:
            logger.warning("with traceback", exc_info=True)
        result.stopTest(a)
        lowered = logger.makeRecord(logger.name, logging.INFO, __file__, 1, "lowered", (), None)
        lowered.levelname = "_WARNING"  # what odoo.tools.misc.lower_logging does while retrying
        handler.emit(lowered)
        logger.info("just info")
        logger.error("an error")
    finally:
        logger.removeHandler(handler)

    warns = [e for e in events() if e["event"] == "log_warning"]
    assert [(e["message"], e["level"], e["test"]) for e in warns] == [
        ("Field x.y: unknown parameter 'tracking'", "WARNING", A_ID), ("with traceback", "WARNING", A_ID)]
    assert warns[0]["logger"] == "odoo.fields" and warns[0]["traceback"] is None
    assert "ValueError: at warning" in warns[1]["traceback"]
    assert [e["message"] for e in events() if e["event"] == "log_error"] == ["an error"]
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run --extra dev python -m pytest -q tests/test_bootstrap.py -k log_warning_events`
Expected: FAIL. `warns` is `[]`: the handler drops WARNING records today.

- [ ] **Step 3: Implement**

In `src/odoo_ci/bootstrap.py`, in the module docstring, after the `log_error` line pair, add:

```
  {"event": "log_warning", "logger": str, "level": str, "message": str, "traceback": str|null,
   "test": id|null}   (WARNING records: runbot turns the build yellow on any)
```

Replace `ErrorLogHandler`'s docstring and `emit` with:

```python
class ErrorLogHandler(logging.Handler):
    """Reports the log records runbot reacts to, except test results.
    - `log_error`: ERROR and CRITICAL records, and records below WARNING that carry a traceback
      (runbot fails on any `Traceback` line);
    - `log_warning`: WARNING records, with or without a traceback (runbot turns the build yellow
      and then skips its traceback check).
    Records Odoo lowered while retrying a test (`_ERROR`, `_WARNING`, see
    odoo.tools.misc.lower_logging) are ignored, as runbot does."""

    def __init__(self, emitter: Emitter):
        super().__init__(logging.INFO)
        self.emitter = emitter

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelname.startswith("_"):
            return
        has_traceback = bool(record.exc_info and record.exc_info[0] is not None)
        if record.levelno < logging.WARNING and not has_traceback:
            return
        if record.msg in IGNORED_LOG_FORMATS:
            return
        if record.msg == TEST_REPORT_FORMAT and record.args and record.args[0] in ("FAIL", "ERROR"):
            return
        try:
            message = record.getMessage()
        except Exception:  # a broken log call must not break the run
            message = str(record.msg)
        tb = "".join(traceback.format_exception(*record.exc_info)) if has_traceback else None
        warning = logging.WARNING <= record.levelno < logging.ERROR
        self.emitter.emit(event="log_warning" if warning else "log_error", logger=record.name,
                          level=record.levelname, message=message[:4000], traceback=tb,
                          test=CURRENT[0])
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q tests/test_bootstrap.py`
Expected: all pass. `test_error_log_handler_reports_stray_errors_only` and `test_error_log_handler_reports_tracebacks_logged_below_warning` still pass: they read `log_error` events only.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/bootstrap.py tests/test_bootstrap.py
git commit -m "Bootstrap reports WARNING records as log_warning events

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Store and scheduler: `warn` results, their counts and labels

**Files:**
- Modify: `src/odoo_ci/store.py` (`SCHEMA`, `MIGRATIONS`, `RESULTS_VERSION`, `RESULT_COLUMNS`, `LIST_COLUMNS`, `_with_counts`, new `warning_keys`, `runs_awaiting_labels`)
- Modify: `src/odoo_ci/daemon/scheduler.py` (new `label_warnings`; `after_run`, `_label_waiting`)
- Test: `tests/test_store.py`, `tests/test_scheduler.py`

**Interfaces:**
- Consumes: nothing new.
- Produces:
  - `results.occurrences INTEGER` (stored with `add_result({..., "occurrences": n})`);
  - `Store.results(...)` rows gain `level` and `occurrences`;
  - `Store.get_run(id)["log_warnings"]: dict[str, int]` (label → count of `warn` rows, `unlabelled` for NULL);
  - `Store.warning_keys(run_id) -> set[tuple[str, str]]` (`(test_id, fingerprint)` of `warn` rows);
  - `scheduler.label_warnings(store, run_id, base_keys: set[tuple[str, str]]) -> None`;
  - `store.RESULTS_VERSION == 3`.

- [ ] **Step 1: Write the failing store tests**

Append to `tests/test_store.py`:

```python
def warn_result(message="Field x.y: unknown parameter 'tracking'", fingerprint="f1", **extra):
    r = {"test_id": "log:odoo.fields", "status": "warn", "message": message, "fingerprint": fingerprint,
         "level": "WARNING", "occurrences": 230}
    r.update(extra)
    return r


def test_warnings_are_counted_apart_from_failures(store, tmp_path):
    pid, run_id = new_run(store, tmp_path / "repo", "fast")
    store.add_result(run_id, fail_result())
    store.add_result(run_id, warn_result())
    store.update_run(run_id, status="failed", base_sha="aaa", snapshot={"odoo": "1"})

    run = store.get_run(run_id)
    assert run["counts"] == {"fail": 1, "warn": 1}
    assert run["labels"] == {"unlabelled": 1} and run["log_warnings"] == {"unlabelled": 1}
    assert store.failing_keys(run_id) == {("odoo.addons.m.tests.t.C.test_b", "C", "test_b", None)}
    assert store.warning_keys(run_id) == {("log:odoo.fields", "f1")}
    [listed] = store.results(run_id, ["warn"])
    assert (listed["occurrences"], listed["level"]) == (230, "WARNING")


def test_runs_with_only_unlabelled_warnings_await_a_baseline(store, tmp_path):
    pid, run_id = new_run(store, tmp_path / "repo", "fast")
    w = store.add_result(run_id, warn_result())
    store.update_run(run_id, status="passed", base_sha="aaa", snapshot={"odoo": "1"})

    assert store.runs_awaiting_labels(pid, {"odoo": "1"}, "aaa") == [run_id]
    store.set_labels({w: "new"})
    assert store.runs_awaiting_labels(pid, {"odoo": "1"}, "aaa") == []
    assert store.get_run(run_id)["log_warnings"] == {"new": 1}


def test_old_databases_gain_the_occurrences_column(tmp_path):
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript(OLD_RESULTS)
    db.close()

    store = Store(path)
    pid = store.upsert_project(tmp_path, "p", "18.0")
    run_id = store.create_run(pid, "fast", {})
    result_id = store.add_result(run_id, warn_result(occurrences=3))

    assert store.result(result_id)["occurrences"] == 3


def test_a_baseline_recorded_before_warnings_were_reported_is_not_reused(store, tmp_path):
    # it has no `warn` results: reusing it would label every warning `new`
    pid, run_id = new_run(store, tmp_path / "repo", "baseline")
    store.update_run(run_id, status="passed", base_sha="aaa", snapshot={"odoo": "1"})
    assert store.find_baseline(pid, {"odoo": "1"}, "aaa")["id"] == run_id

    store._exec("UPDATE runs SET results_version = 2 WHERE id = ?", (run_id,))

    assert store.find_baseline(pid, {"odoo": "1"}, "aaa") is None
```

- [ ] **Step 2: Write the failing scheduler tests**

Append to `tests/test_scheduler.py`:

```python
def warning(store, run_id, message, fingerprint, method=None):
    return store.add_result(run_id, {"test_id": "log:odoo.fields", "module": None,
                                     "klass": "C" if method else None, "method": method,
                                     "status": "warn", "message": message, "fingerprint": fingerprint,
                                     "level": "WARNING", "occurrences": 1})


def warning_labels(store, run_id):
    return {r["message"]: r["label"] for r in store.results(run_id, ["warn"])}


def test_warnings_match_the_baseline_by_fingerprint_wherever_they_were_logged(env):
    store, pid, scheduler, _ = env
    baseline = finished(store, pid, "baseline", status="passed")
    warning(store, baseline, "known", "f1", method="test_a")
    run = finished(store, pid, "fast", status="passed")
    warning(store, run, "known", "f1", method="test_b")  # another test logged it first here
    warning(store, run, "mine", "f2")

    scheduler.after_run(run)

    assert warning_labels(store, run) == {"known": "baseline", "mine": "new"}
    assert queued(store, pid) == []


def test_warnings_alone_queue_a_baseline_but_no_basecheck(env):
    store, pid, scheduler, _ = env
    run = finished(store, pid, "fast", status="passed")
    warning(store, run, "mine", "f2")

    scheduler.after_run(run)

    assert queued(store, pid) == [("baseline", None)]  # a basecheck cannot reproduce warnings
    assert warning_labels(store, run) == {"mine": None}


def test_a_finished_baseline_labels_runs_waiting_with_warnings_only(env):
    store, pid, scheduler, _ = env
    waiting = finished(store, pid, "fast", status="passed")
    warning(store, waiting, "known", "f1")
    warning(store, waiting, "mine", "f2")
    baseline = finished(store, pid, "baseline", status="passed")
    warning(store, baseline, "known", "f1")

    scheduler.after_run(baseline)

    assert warning_labels(store, waiting) == {"known": "baseline", "mine": "new"}
```

- [ ] **Step 3: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_store.py tests/test_scheduler.py`
Expected:
- store tests fail: `sqlite3.OperationalError: table results has no column named occurrences`, or `KeyError: 'log_warnings'`;
- `test_a_baseline_recorded_before_warnings…` fails because `find_baseline` still returns the run (version 2 is still current);
- `test_warnings_match…` and `test_a_finished_baseline…` fail on labels `None`. `test_warnings_alone…` may already pass: it pins existing behaviour.

- [ ] **Step 4: Implement the store**

In `src/odoo_ci/store.py`:

1. In `SCHEMA`, table `results`, replace `    level TEXT\n);` with `    level TEXT,\n    occurrences INTEGER\n);`.
2. Replace `MIGRATIONS` and `RESULTS_VERSION` with:

```python
MIGRATIONS = [("runs", "selection_json", "TEXT"), ("results", "fingerprint", "TEXT"),
              ("results", "level", "TEXT"), ("runs", "results_version", "INTEGER"),
              ("results", "occurrences", "INTEGER")]
# What a run reports. Bump it when runs start reporting errors older runs did not (2: tracebacks
# logged at INFO; 3: WARNING records): a baseline recorded with another version is not reused
# for labels.
RESULTS_VERSION = 3
```

3. Replace `RESULT_COLUMNS` and `LIST_COLUMNS` with:

```python
RESULT_COLUMNS = ("test_id", "module", "klass", "method", "status", "duration", "message",
                  "traceback", "log_tail", "label", "worker", "logfile", "fingerprint", "level",
                  "occurrences")
LIST_COLUMNS = ("id, run_id, test_id, module, klass, method, status, duration, message, label, worker, "
                "fingerprint, level, occurrences")
```

4. In `_with_counts`, after the `run["labels"] = …` line, add:

```python
        rows = self._query("SELECT COALESCE(label, 'unlabelled') AS label, COUNT(*) AS n FROM results "
                           "WHERE run_id = ? AND status = 'warn' GROUP BY 1", (run["id"],))
        run["log_warnings"] = {r["label"]: r["n"] for r in rows}
```

5. After `failing_keys`, add:

```python
    def warning_keys(self, run_id: int) -> set[tuple[str, str]]:
        """(test_id, fingerprint) of every warning: the same warning wherever it was logged."""
        rows = self._query("SELECT test_id, fingerprint FROM results WHERE run_id = ? AND status = 'warn'",
                           (run_id,))
        return {(r["test_id"], r["fingerprint"]) for r in rows}
```

6. In `runs_awaiting_labels`, make the docstring `"""Finished non-baseline runs on this key that still have unlabelled failures or warnings."""` and the condition `AND res.status IN ('fail', 'error', 'warn')`.

- [ ] **Step 5: Implement the scheduler**

In `src/odoo_ci/daemon/scheduler.py`, after `label_against`, add:

```python
def label_warnings(store: Store, run_id: int, base_keys: set[tuple[str, str]]) -> None:
    """Label `run_id`'s unlabelled warnings: `baseline` when the base branch logged the same one
    (same logger and cleaned message, in any test: which test logs it first depends on
    sharding), `new` otherwise."""
    store.set_labels({r["id"]: "baseline" if (r["test_id"], r["fingerprint"]) in base_keys else "new"
                      for r in store.results(run_id, ["warn"], label="unlabelled")})
```

In `after_run`, replace

```python
            if baseline is not None:
                label_against(self.store, run_id, self.store.failing_keys(baseline["id"]))
```

with

```python
            if baseline is not None:
                label_against(self.store, run_id, self.store.failing_keys(baseline["id"]))
                label_warnings(self.store, run_id, self.store.warning_keys(baseline["id"]))
```

The `elif self.store.failing_keys(run_id):` branch stays: a basecheck reruns failures only, so warnings alone never queue one.

In `_label_waiting`, replace

```python
        keys = self.store.failing_keys(baseline["id"])
        for run_id in self.store.runs_awaiting_labels(baseline["project_id"], baseline["snapshot"],
                                                      baseline["base_sha"]):
            label_against(self.store, run_id, keys)
```

with

```python
        keys, warning_keys = self.store.failing_keys(baseline["id"]), self.store.warning_keys(baseline["id"])
        for run_id in self.store.runs_awaiting_labels(baseline["project_id"], baseline["snapshot"],
                                                      baseline["base_sha"]):
            label_against(self.store, run_id, keys)
            label_warnings(self.store, run_id, warning_keys)
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass. If a test elsewhere compared whole result rows from `store.results`, it now sees `level`/`occurrences` keys. Fix such a test only by adding the two keys to its expected row, and say so in the commit message.

- [ ] **Step 7: Commit**

```bash
git add src/odoo_ci/store.py src/odoo_ci/daemon/scheduler.py tests/test_store.py tests/test_scheduler.py
git commit -m "Store and label warn results apart from failures

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Runner collects one `warn` result per distinct warning

**Files:**
- Modify: `src/odoo_ci/runner.py` (new `log_warning_result`, `WarningCollector`; `_execute`, `_prepare`, `_run_tests`, `_at_install_part`)
- Modify: `tests/fixtures/addons/odooci_fixture_two/models.py` (a field with an unknown parameter)
- Test: `tests/test_runner_results.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: `log_warning` events (Task 1); `results.occurrences` (Task 2).
- Produces:
  - `runner.log_warning_result(event, worker, logfile) -> dict` (status `warn`, `occurrences` 1);
  - `runner.WarningCollector` with `add(event: dict, worker: int | None, logfile: Path) -> None` and `results() -> list[dict]`;
  - `_prepare(run_id, env, db, to_install, to_update, rdir, cancel, found)`;
  - `_run_tests(..., exclude=(), at_install=None, found: WarningCollector)` (keyword-only);
  - `_at_install_part(run_id, env, plan, exclude, worker, rdir, cancel, dbs, problems, found)`.

- [ ] **Step 1: Write the failing unit tests**

In `tests/test_runner_results.py`, make the imports:

```python
from odoo_ci.fingerprint import fingerprint
from odoo_ci.runner import WarningCollector, log_error_result, stray_traceback_results
```

Append:

```python
def warning_event(message, logger="odoo.fields", test=None, traceback=None):
    return {"event": "log_warning", "logger": logger, "level": "WARNING", "message": message,
            "traceback": traceback, "test": test}


def test_a_warning_logged_again_is_counted_not_repeated(tmp_path):
    found = WarningCollector()
    found.add(warning_event("Field a.b: unknown parameter 'tracking'"), 0, tmp_path / "worker-0.log")
    found.add(warning_event("Field a.b: unknown parameter 'tracking'"), 1, tmp_path / "worker-1.log")
    found.add(warning_event("Field a.c: unknown parameter 'stored'"), None, tmp_path / "prepare.log")
    found.add(warning_event("Field a.b: unknown parameter 'tracking'", logger="odoo.other"), 0,
              tmp_path / "worker-0.log")

    got = found.results()
    assert [(r["test_id"], r["message"], r["occurrences"], r["worker"]) for r in got] == [
        ("log:odoo.fields", "Field a.b: unknown parameter 'tracking'", 2, 0),
        ("log:odoo.fields", "Field a.c: unknown parameter 'stored'", 1, None),
        ("log:odoo.other", "Field a.b: unknown parameter 'tracking'", 1, 0)]
    assert {(r["status"], r["level"]) for r in got} == {("warn", "WARNING")}
    assert got[0]["fingerprint"] == fingerprint("Field a.b: unknown parameter 'tracking'", None)
    assert got[1]["logfile"] == str(tmp_path / "prepare.log")


def test_a_warning_names_the_test_it_was_first_logged_in(tmp_path):
    found = WarningCollector()
    found.add(warning_event("Warning Creating a new warehouse", logger="odoo.tests.form.onchange",
                            test="odoo.addons.psae_x.tests.test_wh.TestWh.test_create"), 0, tmp_path / "w.log")
    found.add(warning_event("Warning Creating a new warehouse", logger="odoo.tests.form.onchange",
                            test="odoo.addons.psae_x.tests.test_wh.TestWh.test_other"), 1, tmp_path / "w.log")

    [r] = found.results()
    assert (r["module"], r["klass"], r["method"], r["occurrences"]) == ("psae_x", "TestWh", "test_create", 2)


def test_a_warning_logged_thousands_of_times_is_one_result(tmp_path):
    found = WarningCollector()
    for i in range(14209):
        found.add(warning_event("[Owl] Unhandled error. Destroying the root component",
                                logger="odoo.addons.web.tests.test_js.WebSuite.browser"), i % 4,
                  tmp_path / "w.log")

    [r] = found.results()
    assert r["occurrences"] == 14209 and r["worker"] == 0


def test_a_warning_has_the_same_fingerprint_in_the_working_tree_and_the_base_export(tmp_path):
    branch, base = WarningCollector(), WarningCollector()
    branch.add(warning_event("/home/me/Dev/custom/psae-x/psae_x/models/a.py:12: DeprecationWarning: x",
                             logger="py.warnings"), 0, tmp_path / "w.log")
    base.add(warning_event("/home/me/.local/share/odoo-ci/trees/7f3a/psae_x/models/a.py:12: "
                           "DeprecationWarning: x", logger="py.warnings"), 0, tmp_path / "w.log")

    assert branch.results()[0]["fingerprint"] == base.results()[0]["fingerprint"]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_runner_results.py`
Expected: the module fails at import with `ImportError: cannot import name 'WarningCollector'`.

- [ ] **Step 3: Implement the collector**

In `src/odoo_ci/runner.py`, after `log_error_result`, add:

```python
def log_warning_result(event: dict, worker: int | None, logfile: Path) -> dict:
    """A WARNING record: runbot turns the build yellow (`warn`) on any, without failing it."""
    return {**log_error_result(event, worker, logfile), "status": "warn", "occurrences": 1}


class WarningCollector:
    """A run's WARNING records, one result per distinct warning (logger and cleaned message) with
    how often it was logged: every process repeats the warnings of a registry load. Shared by the
    prepare step, the workers and the at_install part; stored once they are done."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._found: dict[tuple[str, str], dict] = {}

    def add(self, event: dict, worker: int | None, logfile: Path) -> None:
        test_id = f"log:{event['logger']}"
        key = (test_id, result_fingerprint(test_id, event["message"], event.get("traceback")))
        with self._lock:
            known = self._found.get(key)
            if known is not None:
                known["occurrences"] += 1
            else:
                self._found[key] = log_warning_result(event, worker, logfile)

    def results(self) -> list[dict]:
        with self._lock:
            return list(self._found.values())
```

- [ ] **Step 4: Run the unit tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q tests/test_runner_results.py`
Expected: all pass.

- [ ] **Step 5: Write the failing real-Odoo tests**

In `tests/fixtures/addons/odooci_fixture_two/models.py`, add to `ResPartnerIndustry` after `odooci_late`:

```python

    # an unknown field parameter: Odoo logs a WARNING at every registry load (runbot: yellow)
    odooci_noisy = fields.Char(odooci_unknown=True)
```

In `tests/test_runner_odoo.py`:

- `outcomes`: make the comprehension's condition `if r["klass"] and r["status"] != "warn"`.
- `test_module_run_reports_every_outcome_and_cleans_up`: make the `log_ids` line
  `log_ids = [r["test_id"] for r in stack.store.results(run["id"], ["error"]) if r["test_id"].startswith("log:")]`.
- `at_install_results`: add `and r["status"] != "warn"` to its condition.
- `test_a_module_heavier_than_its_share_is_split_and_runs_each_test_once`: make the `ids` line
  `ids = [r["test_id"] for r in stack.store.results(second["id"]) if r["status"] != "warn"]`.
- `test_a_traceback_logged_at_info_fails_the_run_like_runbot`: make the `logged` line
  `logged = [r for r in results if r["test_id"].startswith("log:") and r["status"] == "error"]`,
  and append:

```python
    [warned] = [r for r in results if r["status"] == "warn" and r["klass"] == "TestFixtureLoggedTraceback"]
    assert (warned["message"], warned["occurrences"]) == ("deliberate traceback logged with warning", 1)
    assert "ValueError: deliberate warning traceback" in stack.store.result(warned["id"])["traceback"]
```

Append two tests:

```python
def test_warnings_are_reported_once_each_with_how_often_they_were_logged(stack):
    run = start(stack, "module", modules=["odooci_fixture", "odooci_fixture_two"])

    noisy = [r for r in stack.store.results(run["id"], ["warn"]) if "odooci_unknown" in r["message"]]
    assert len(noisy) == 1, noisy
    assert noisy[0]["test_id"] == "log:odoo.fields" and noisy[0]["level"] == "WARNING"
    assert noisy[0]["occurrences"] >= run["workers"] == 2  # every worker loads the registry
    assert run["log_warnings"] == {"unlabelled": len(stack.store.results(run["id"], ["warn"]))}


def test_warnings_never_fail_a_run(stack):
    run = start(stack, "tags", tags="/odooci_fixture_two")

    assert run["status"] == "passed", run["error"]
    assert any("odooci_unknown" in r["message"] for r in stack.store.results(run["id"], ["warn"]))
```

Check the filter: `grep -n "^def test.*\(warnings_are_reported\|warnings_never_fail\|logged_at_info\)" tests/test_runner_odoo.py` lists exactly these three tests.

Run (background): `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q -p no:cacheprovider tests/test_runner_odoo.py -k "warnings_are_reported or warnings_never_fail or logged_at_info"`
Expected: all three FAIL, because no `warn` results exist yet:
- `assert 0 == 1` / `len(noisy) == 1`;
- `assert any(...)`;
- `ValueError: not enough values to unpack` on `[warned]`.

`test_warnings_never_fail_a_run` must fail on the `any(...)` line, not on `status`. If it fails on `status`, the fixture field breaks something: debug that first (superpowers:systematic-debugging).

- [ ] **Step 6: Wire the collector into the runner**

In `src/odoo_ci/runner.py`:

1. `_execute`: make the prepare call

```python
        found = WarningCollector()
        if (to_install or to_update) and not self._prepare(run_id, env, prepared, to_install,
                                                            to_update, rdir, cancel, found):
            return "error"
```

and the `_run_tests` call's last line `exclude=exclude, at_install=at_install, found=found)`.

2. `_prepare`: add the parameter `found: WarningCollector` after `cancel: threading.Event`, and make its `on_event`:

```python
        def on_event(event: dict) -> None:
            if event["event"] == "log_error":
                errors.append(event)
            elif event["event"] == "log_warning":
                found.add(event, None, log)
```

3. `_run_tests`: make the keyword parameters `exclude: tuple[str, ...] = (), at_install: AtInstall | None = None, found: WarningCollector`. In `work`, add to `on_event`:

```python
                elif event["event"] == "log_warning":
                    found.add(event, i, log)
```

Make the at_install job's argument tuple `(run_id, env, at_install, exclude, len(shards), rdir, cancel, dbs, problems, found)`. After the threads are joined (after the `if len(jobs) == 1: … else: …` block) and before `self._check(cancel)`, add:

```python
        for result in found.results():  # one per distinct warning: prepare, workers, at_install part
            self.store.add_result(run_id, result)
```

4. `_at_install_part`: add the parameter `found: WarningCollector` after `problems: list[str]`, and to its `on_event`:

```python
            elif event["event"] == "log_warning":
                found.add(event, worker, log)
```

5. `grep -n "_prepare(\|_run_tests(\|_at_install_part" src/odoo_ci/runner.py`: every call passes `found`.

- [ ] **Step 7: Run the unit suite**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass.

- [ ] **Step 8: Run the real-Odoo tests (GREEN)**

Run (background): the command of Step 5.
Expected: `3 passed`.

- [ ] **Step 9: Commit**

```bash
git add src/odoo_ci/runner.py tests/test_runner_results.py tests/test_runner_odoo.py \
  tests/fixtures/addons/odooci_fixture_two/models.py
git commit -m "Runs report each distinct WARNING once, with how often it was logged

Runbot turns a build yellow on any WARNING line. Prepare, the workers and the at_install part
feed one collector per run; its warn results are stored after the processes end.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: CLI: `runbot: yellow`, the new warnings, and the traceback note

**Files:**
- Modify: `src/odoo_ci/ui.py` (`RESULT_STYLE`, `WARN_LABEL_MEANING`, `kind_text`, `failure_line`, new `runbot_text`, new `hidden_by_yellow`, `render_run`, `run_result`, `render_failure`)
- Modify: `src/odoo_ci/cli.py` (`_show_run`, `failure`, the `results` examples and `--status` help)
- Test: `tests/test_ui.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: run `log_warnings`, `counts.warn`; result `status` `warn`, `occurrences`, `level`, `label` (Task 2).
- Produces:
  - `ui.render_run(con, run, failures, *, now, new_warnings=())`;
  - `ui.render_failure(con, r, *, root, on_base=False, yellow=False)`;
  - `ui.runbot_text(run) -> str`;
  - `ui.hidden_by_yellow(r) -> bool`.

- [ ] **Step 1: Write the failing UI tests**

Append to `tests/test_ui.py`:

```python
WARN_NEW = {"id": 812, "run_id": 42, "test_id": "log:odoo.fields", "module": None, "klass": None,
            "method": None, "status": "warn", "duration": None,
            "message": "Field x.y: unknown parameter 'tracking'", "label": "new", "level": "WARNING",
            "occurrences": 230}
INFO_TB = {**FAIL_NEW, "id": 347, "test_id": "log:odoo.addons.mail.models.mail_render_mixin",
           "status": "error", "level": "INFO", "message": "Failed to render template"}


def test_a_run_with_warnings_says_runbot_turns_yellow_and_lists_the_new_ones():
    out = squash(render(ui.render_run, run(counts={"pass": 128, "fail": 2, "skip": 3, "warn": 6},
                                           log_warnings={"new": 1, "baseline": 5}),
                        [FAIL_NEW, FAIL_BASE], now=NOW, new_warnings=[WARN_NEW]))

    assert out[2] == "133 tests: 128 passed · 2 failed · 3 skipped"
    i = out.index("runbot: yellow, 1 new warning (yours) · 5 also on the base branch · "
                  "odoo-ci results 42 --status warn")
    assert out[i + 1] == "! 812 log:odoo.fields Field x.y: unknown parameter 'tracking' (logged 230 times)"


def test_the_runbot_line_for_known_and_unlabelled_warnings():
    assert ui.runbot_text(run(log_warnings={"baseline": 5})) == \
        "runbot: yellow, as on the base branch (5 warnings)"
    assert ui.runbot_text(run(log_warnings={"unlabelled": 3})) == \
        "runbot: yellow, 3 warnings not labelled yet"
    assert ui.runbot_text(run(log_warnings={})) == ""


def test_the_run_table_counts_new_warnings():
    assert ui.run_result(run(log_warnings={"new": 2, "baseline": 3})) == "1 new · 1 baseline · 2 new warnings"
    assert ui.run_result(run(log_warnings={"baseline": 3})) == "1 new · 1 baseline"


def test_base_branch_runs_count_their_warnings_without_labels():
    assert ui.runbot_text(run(mode="baseline", log_warnings={"unlabelled": 4})) == \
        "runbot: yellow (4 warnings on the base branch)"


def test_a_run_without_warning_fields_renders_as_before():
    old = run()  # an older daemon: no log_warnings, results without occurrences/level
    assert "log_warnings" not in old
    out = squash(render(ui.render_run, old, [FAIL_NEW, FAIL_BASE], now=NOW))
    assert not any(line.startswith(("runbot:", "note:")) for line in out)


def test_tracebacks_runbot_would_only_show_as_yellow_are_pointed_out():
    note = ("note: runbot skips its traceback check in a yellow build: 1 traceback above would "
            "show only as yellow there")
    yellow = run(counts={"pass": 1, "error": 1, "warn": 1}, labels={"new": 1}, log_warnings={"baseline": 1})
    assert note in squash(render(ui.render_run, yellow, [INFO_TB], now=NOW))
    green = run(counts={"pass": 1, "error": 1}, labels={"new": 1})
    assert note not in squash(render(ui.render_run, green, [INFO_TB], now=NOW))
    assert ui.hidden_by_yellow({**INFO_TB, "test_id": "stderr", "level": None})
    assert not ui.hidden_by_yellow({**INFO_TB, "level": "ERROR"})
    assert not ui.hidden_by_yellow(FAIL_NEW)


def test_a_warning_detail_says_what_it_means_for_runbot():
    detail = {**WARN_NEW, "traceback": None, "log_tail": None, "logfile": "/w.log", "worker": 0}
    lines = squash(render(ui.render_failure, detail, root="/repo"))
    assert lines[0] == "! warn log:odoo.fields (result 812, run 42, worker 0)"
    for text in ("yours: the base branch does not log it",
                 "WARNING logged: runbot turns the build yellow (it does not fail it)",
                 "logged 230 times"):
        assert text in lines


def test_an_info_traceback_detail_says_runbot_shows_it_only_as_yellow_in_a_yellow_build():
    note = ("runbot skips its traceback check while a build has warnings (this run has some): "
            "there it shows only as yellow")
    r = {**INFO_TB, "klass": None, "method": None}
    assert note in squash(render(ui.render_failure, r, root="/repo", yellow=True))
    assert note not in squash(render(ui.render_failure, r, root="/repo"))
```

- [ ] **Step 2: Write the failing CLI tests**

Append to `tests/test_cli.py`:

```python
def test_status_lists_the_new_warnings_runbot_would_turn_yellow_on(fake):
    fake.responses[("GET", "/runs/7")] = run_obj(counts={"pass": 3, "warn": 2},
                                                 log_warnings={"new": 1, "baseline": 1})
    fake.responses[("GET", "/runs/7/results")] = {"results": [
        {"id": 9, "run_id": 7, "test_id": "log:odoo.fields", "module": None, "klass": None, "method": None,
         "status": "warn", "duration": None, "message": "Field x.y: unknown parameter 'tracking'",
         "label": "new", "level": "WARNING", "occurrences": 3}]}

    result = runner.invoke(cli.app, ["status", "7"])

    assert result.exit_code == 0, result.output
    assert "runbot: yellow, 1 new warning (yours)" in result.output
    assert "unknown parameter 'tracking' (logged 3 times)" in result.output
    assert results_call(fake)["params"] == {"status": "warn", "label": "new"}


def test_failure_in_a_yellow_run_says_runbot_would_only_show_the_traceback_as_yellow(fake):
    fake.responses[("GET", "/results/1")] = {
        "id": 1, "run_id": 7, "test_id": "stderr", "module": None, "klass": None, "method": None,
        "status": "error", "duration": None, "message": "RuntimeError: boom", "label": "new",
        "level": None, "traceback": "Traceback (most recent call last):\nRuntimeError: boom"}
    fake.responses[("GET", "/runs/7")] = run_obj(status="failed", counts={"error": 1, "warn": 1})

    result = runner.invoke(cli.app, ["failure", "1"])

    assert result.exit_code == 0, result.output
    assert "there it shows only as yellow" in result.output
```

- [ ] **Step 3: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_ui.py tests/test_cli.py`
Expected:
- `render_run() got an unexpected keyword argument 'new_warnings'`;
- `module 'odoo_ci.ui' has no attribute 'runbot_text'` / `'hidden_by_yellow'`;
- `render_failure() got an unexpected keyword argument 'yellow'`;
- the CLI tests fail on the missing text;
- `test_a_run_without_warning_fields_renders_as_before` may pass already: it pins existing behaviour.

- [ ] **Step 4: Implement `ui.py`**

1. `RESULT_STYLE = {"pass": "green", "fail": "red", "error": "red", "skip": "yellow", "warn": "yellow"}`.

2. In `kind_text`, make the first lines of the body:

```python
    if r["status"] == "warn":
        return "WARNING logged: runbot turns the build yellow (it does not fail it)"
```

3. Replace `failure_line` with:

```python
def failure_line(r: dict, *, indent: int = 2, with_duration: bool = False) -> Text:
    """`✗ <result id>  <test>  [<duration>]  <first message line>`: enough to pick one to open.
    A warning shows `!` and how often it was logged."""
    detail = first_line(r.get("message")) or kind_text(r)
    if (r.get("occurrences") or 0) > 1:
        detail += f" (logged {r['occurrences']} times)"
    took = f"  {duration(r['duration'])}" if with_duration and r.get("duration") is not None else ""
    mark = (WARN, "yellow") if r["status"] == "warn" else (FAIL, "red")
    return Text.assemble(" " * indent, mark, f" {r['id']:>6}  ", (test_name(r), "bold"),
                         took, f"  {detail}" if detail else "")
```

4. After `labels_pending`, add:

```python
def runbot_text(run: dict) -> str:
    """How runbot colours this run's build by its WARNINGs: any one turns it yellow."""
    found = run.get("log_warnings") or {}
    total = sum(found.values())
    if not total:
        return ""
    if run["mode"] in ON_BASE:
        return f"runbot: yellow ({plural(total, 'warning')} on the base branch)"
    new, unlabelled, baseline = (found.get(key, 0) for key in ("new", "unlabelled", "baseline"))
    parts = [f"{plural(new, 'new warning')} (yours)"] if new else []
    if unlabelled:
        parts.append(f"{plural(unlabelled, 'warning')} not labelled yet")
    if baseline:
        parts.append(f"{baseline} also on the base branch" if parts
                     else f"as on the base branch ({plural(baseline, 'warning')})")
    return "runbot: yellow, " + f" {DOT} ".join(parts)


def hidden_by_yellow(r: dict) -> bool:
    """A failing traceback that runbot does not check in a yellow build: printed (`stderr`) or
    logged below WARNING. ERROR/CRITICAL lines fail it either way."""
    if r["status"] not in ("fail", "error"):
        return False
    return r["test_id"] == "stderr" or (r["test_id"].startswith("log:")
                                        and r.get("level") not in (None, "ERROR", "CRITICAL"))
```

5. `render_run`:
- signature `def render_run(con: Console, run: dict, failures: list[dict], *, now: float, new_warnings=()) -> None:`;
- replace the `elif counts:` branch with:

```python
    elif counts:
        tests = {key: n for key, n in counts.items() if key != "warn"}
        if tests:
            con.print(f"  {plural(sum(tests.values()), 'test')}: {counts_text(tests)}")
```

- just before `for warning in run.get("warnings") or []:`, add:

```python
    yellow = runbot_text(run) if status not in ("queued", "running") else ""
    if yellow:
        con.print(Text(f"  {yellow} {DOT} odoo-ci results {rid} --status warn", style="yellow"))
        for r in list(new_warnings)[:NEW_SHOWN]:
            con.print(failure_line(r, indent=4))
        hidden = [r for r in failures if hidden_by_yellow(r)]
        if hidden:
            con.print(f"  note: runbot skips its traceback check in a yellow build: "
                      f"{plural(len(hidden), 'traceback')} above would show only as yellow there")
```

6. `run_result`: replace

```python
    parts = [f"{labels[key]} {key}" for key in ("new", "unlabelled", "baseline") if labels.get(key)]
```

with

```python
    parts = [f"{labels[key]} {key}" for key in ("new", "unlabelled", "baseline") if labels.get(key)]
    new_warnings = (run.get("log_warnings") or {}).get("new")
    if new_warnings:
        parts.append(plural(new_warnings, "new warning"))
```

7. After `LABEL_MEANING`, add:

```python
WARN_LABEL_MEANING = {"new": "yours: the base branch does not log it",
                      "baseline": "not yours: the base branch logs it too",
                      None: "not labelled yet: the next baseline of the base branch labels it"}
```

8. `render_failure`:
- signature `def render_failure(con: Console, r: dict, *, root: str | None, on_base: bool = False, yellow: bool = False) -> None:`;
- replace the header's `(f"{FAIL if failed else DOT} {r['status']}", …)` mark with `FAIL if failed else WARN if r["status"] == "warn" else DOT`;
- replace

```python
    elif failed:
        con.print(f"  {LABEL_MEANING.get(r.get('label'), LABEL_MEANING[None])}")
    if kind_text(r):
        con.print(f"  {kind_text(r)}")
```

with

```python
    elif failed:
        con.print(f"  {LABEL_MEANING.get(r.get('label'), LABEL_MEANING[None])}")
    elif r["status"] == "warn" and not on_base:
        con.print(f"  {WARN_LABEL_MEANING.get(r.get('label'), WARN_LABEL_MEANING[None])}")
    if kind_text(r):
        con.print(f"  {kind_text(r)}")
    if (r.get("occurrences") or 0) > 1:
        con.print(f"  logged {r['occurrences']} times")
    if yellow and hidden_by_yellow(r):
        con.print("  runbot skips its traceback check while a build has warnings (this run has some): "
                  "there it shows only as yellow")
```

- [ ] **Step 5: Implement `cli.py`**

1. `_show_run`: replace its last line `ui.render_run(_console(), run, failures, now=time.time())` with:

```python
    new_warnings: list[dict] = []
    if (run.get("log_warnings") or {}).get("new"):
        new_warnings = _call(client, "GET", f"/runs/{run['id']}/results",
                             params={"status": "warn", "label": "new"})["results"]
    ui.render_run(_console(), run, failures, now=time.time(), new_warnings=new_warnings)
```

2. `failure`'s `human`: pass `yellow=bool((run.get("counts") or {}).get("warn"))` to `ui.render_failure`.

3. In the examples dict, make the `"results"` entry:

```python
    "results": [("odoo-ci results 42 --status fail,error", "failed and errored results only"),
                ("odoo-ci results 42 --status warn", "the WARNINGs that turn runbot's build yellow")],
```

and the `results` command's `--status` help `"e.g. fail,error or warn"`.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add src/odoo_ci/ui.py src/odoo_ci/cli.py tests/test_ui.py tests/test_cli.py
git commit -m "CLI says when runbot turns yellow, lists the new warnings, and flags hidden tracebacks

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Docs, full verification, backlog and handoff

**Files:**
- Modify: `docs/cli-json.md`, `docs/guide.md`, `skill/odoo-ci/SKILL.md`, `docs/backlog.md`
- Test: `tests/test_docs.py`
- Create: `docs/handoff/<execution date>-log-warnings-done.md`

- [ ] **Step 1: Write the failing docs test**

Append to `tests/test_docs.py`:

```python
def test_contract_and_skill_cover_warnings():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    for text in ('"log_warnings"', "`warn`", "`occurrences`"):
        assert text in contract
    skill = (ROOT / "skill" / "odoo-ci" / "SKILL.md").read_text()
    assert "log_warnings" in skill and "--status warn" in skill
```

Run: `uv run --extra dev python -m pytest -q tests/test_docs.py`
Expected: `test_contract_and_skill_cover_warnings` FAILS (`'"log_warnings"' in contract`).

- [ ] **Step 2: Write the docs**

`docs/cli-json.md`, section Run:
- in the example, make the counts line `"counts": {"pass": 40, "fail": 1, "error": 1, "skip": 2, "warn": 6},` and add after the `"labels"` line `  "log_warnings": {"new": 1, "baseline": 5},`;
- after the `labels` bullet, add:

```markdown
- `log_warnings`: the run's `warn` results (WARNING log lines, one per distinct warning) by label,
  like `labels`: `new` = the base branch does not log it, `baseline` = it does, `unlabelled` = no
  baseline yet (only a full baseline labels warnings; a basecheck cannot reproduce them). Any warning
  turns runbot's build yellow; warnings never fail a run: `status`, `labels` and exit codes ignore
  them. `{}` when there is none. `counts` has `warn` for them.
```

Section Results:
- in the example row, add `"level": null, "occurrences": null` after `"fingerprint": null`;
- make the `status` bullet `` - `status`: `pass` | `fail` | `error` | `skip` | `warn`. ``;
- after the `fingerprint` bullet, add:

```markdown
- `warn`: a WARNING log line (`test_id` `log:<logger>`, `level` `WARNING`): runbot turns the build
  yellow, never red. One result per distinct warning in the run; `klass`/`method`/`worker` say where
  it was first logged. `occurrences`: how many times it was logged in the run (prepare, workers and
  the at_install part together); null for other results. `label` and `fingerprint` as for `log:`
  errors; it matches the baseline in any test.
- `level` is also in these listings (see the detail).
```

`docs/guide.md`: after the paragraph that starts "It behaves like runbot where it matters", add:

```markdown
Runbot turns a build yellow on any WARNING log line, and then skips its traceback check. odoo-ci
reports each distinct WARNING as a `warn` result, labelled `new` or `baseline` like failures once a
baseline exists: the run summary says `runbot: yellow, …` and lists the new ones
(`odoo-ci results N --status warn` lists all). Warnings never fail a run. Tracebacks logged at INFO
and printed ones still fail it, with a note that runbot would show them only as yellow while the
build has warnings. A fast run sees only the warnings of what it runs: `--full` is the exact check.
```

`skill/odoo-ci/SKILL.md`, section "Reading results": after the `Labels:` bullet, add:

```markdown
- `log_warnings` on the run, results with `status` `warn`: WARNING lines. Runbot turns the build
  yellow, not red, and they never make `status` `failed`. List them with
  `odoo-ci results N --status warn --json`; fix the `new` ones that come from the user's modules.
```

`docs/backlog.md`: remove the bullet starting `- **Report WARNING lines.**`.

Run: `uv run --extra dev python -m pytest -q tests/test_docs.py`
Expected: pass.

- [ ] **Step 3: Unit suite and lint**

Run: `uv run --extra dev python -m pytest -q` and `uv run --extra dev ruff check --output-format concise $(git diff main --name-only -- '*.py')`
Expected: all tests pass. Ruff finds nothing new. The import-order `I001` in `src/odoo_ci/runner.py` and `tests/test_testspec.py` is already on `main`. Compare each file's count with `git show main:<file> | uv run --extra dev ruff check --output-format concise --stdin-filename <file> -`.

- [ ] **Step 4: Real-Odoo suite (18.0)**

Run as a harness background task:
`ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q -p no:cacheprovider > .superpowers/sdd/2026-10-15-log-warnings-predict-yellow/full-real.log 2>&1`
Wait for the notification and read the summary.
Expected: all pass (348 before this branch, plus 2). On any failure, use superpowers:systematic-debugging before changing code. A test that asserts an exact list of results may now see `warn` rows: filter by status, as Task 3 did, and say so in the commit.

- [ ] **Step 5: Handoff**

Write `docs/handoff/<execution date, YYYY-MM-DD>-log-warnings-done.md` in the style of `docs/handoff/2026-10-15-at-install-fresh-db-done.md`, with the sections State, Next (ranked), Lessons and Prompt for the next agent:
- what changed;
- the test counts from Steps 3–4;
- the parity limits from Design decisions;
- Next: carry over the 2026-10-15 list without its item 1 ("WARNING lines").

- [ ] **Step 6: Commit**

```bash
git add docs/cli-json.md docs/guide.md skill/odoo-ci/SKILL.md docs/backlog.md tests/test_docs.py \
  docs/handoff/<execution date>-log-warnings-done.md
git commit -m "Docs, skill, backlog and handoff: WARNING lines predict runbot's yellow build

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
