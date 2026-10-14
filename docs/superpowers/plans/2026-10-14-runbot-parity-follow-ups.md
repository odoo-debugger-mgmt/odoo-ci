# Runbot Parity Follow-ups Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** close three gaps the runbot error parity work left:
- tracebacks logged at INFO fail runbot builds but pass in odoo-ci;
- `stderr` results lose the line printed before the traceback, split chained tracebacks whose message spans lines, and `odoo-ci failure` does not name the file they came from;
- the fingerprint path cleaner strips URL routes and relative paths, so different errors share a fingerprint.

**Architecture:**
- `bootstrap.py` `ErrorLogHandler` also reports records below WARNING that carry a traceback. Their level is stored in a new `level` column of `results`, and `odoo-ci failure` explains them.
- `worker.stray_tracebacks` keeps the line before `Traceback`, and looks past multi-line exception messages for a chained traceback. `ui.render_failure` names the result's file when it has no log tail.
- `fingerprint.clean` strips directories only from filesystem paths: a path that starts a token and whose first directory is a filesystem root (`/home`, `/tmp`, …). Asset bundle ids in `/web/assets/<id>/` URLs get their own cleaner. Stored fingerprints are recomputed when the store opens, so a cleaner change never turns known errors `new`.

**Tech Stack:** Python 3.12, SQLite (`store.py`), pytest, `uv`. The real-Odoo tests need Odoo 18 sources (`ODOOCI_TEST_*` variables).

**Spec:** No separate design doc. The binding requirements are three items in `docs/backlog.md`, section "From the runbot source (2026-10-13)":
- **Tracebacks on INFO/WARNING log records fail runbot builds.**
- **`stderr` result polish**
- **Fingerprint path cleaner over-merges**

Also `docs/handoff/2026-10-13-parity-done-next.md`, "Next" item 1.

Evidence: `~/Dev/.other/runbot`, a clone of `odoo/runbot` (branch 19.0 at `1fc0440c`), and Odoo 18 at `~/odoo-dev/odoo-18.0`. Read-only.

## Design decisions (made while planning; the user reviews them with the plan)

- **Only tracebacks logged below WARNING fail; WARNING ones do not.** This corrects the backlog item. Runbot's evidence:
  - Builds run Odoo with `--log-db` and `--log-db-level 25` (`runbot/models/build.py` `_cmd`). Every record at 25 or above, logged from a thread that has a database (all test code), goes to runbot's `ir_logging`.
  - `runbot/models/ir_logging.py` `create` sets the build to `warn` on a WARNING row.
  - `build_config.py` `_check_error` then stops before the traceback check: "don't check traceback for build in warning since the traceback could come from a warning message" (runbot commit `916c1724`, Dec 2025).

  So `_logger.warning(..., exc_info=True)` makes a build yellow, never red. `_logger.info(..., exc_info=True)` stays out of `ir_logging` and leaves a `Traceback` line, so it makes the build red. That includes mail's "Failed to render template", which is INFO in Odoo 18 (23 `info`/`debug` calls with `exc_info` outside tests). `ErrorLogHandler` reports a record when it is ERROR or above (as now), or when it is below WARNING and carries an exception (`exc_info[0]` set). WARNING records are left to the "WARNING lines" item (handoff "Next" item 2).
- **Runbot's "already yellow" exception is documented, not modelled.** On runbot, an INFO traceback or a stray traceback only makes the build yellow when the build already has a WARNING line. odoo-ci keeps reporting both as failures:
  - it does not track warnings yet;
  - a later fix of the warning would turn that build red;
  - psxrunbot may run a runbot older than `916c1724`.

  `docs/guide.md` says so in one sentence.
- **Records Odoo lowered while retrying a test are ignored.** `odoo.tools.misc.lower_logging` renames them `_ERROR`/`_WARNING`, and runbot ignores tracebacks after such a line (`is_lower_level`). Retries are off unless `ODOO_TEST_FAILURE_RETRIES` is set. The handler's level drops to INFO, so these records would now reach it, and it skips any `levelname` starting with `_`.
- **The record's level is stored.** `results` gains a `level` column, set for `log:` results (`ERROR`, `CRITICAL`, `INFO`, or `RUNBOT`: Odoo's level 25 is named that). `odoo-ci failure` explains a low-level one as "traceback logged at INFO outside an assertion: runbot fails on any traceback". `level` is also in the JSON result detail. This is add-only, so the contract allows it. The alternative was a suffix on `message`. It was rejected because the message would no longer be what Odoo logged.
- **A failed template build names its first ERROR, not an INFO traceback.** `templates.py` used the first `log_error` event's message. It now uses the first ERROR/CRITICAL one (`install_error`).
- **The line before a stray traceback is kept in `traceback`, out of `message` and the fingerprint.** It is the line runbot's own regex takes (`^(?:.+\n)?Traceback…`): any non-blank line that is not part of an earlier block. The fingerprint is computed from the exception line (`last_line`), as now, so it does not change: thread names and addresses in "Exception in thread Thread-7 (_run):" or "Exception ignored in: <function … at 0x…>" vary between runs.
- **A multi-line exception message joins a chain, but does not end a block.** Lines after the exception line, up to a blank line, are skipped when looking for "The above exception was the direct cause…". When a chain follows, they end up inside the block. The last exception of a block still ends at its first line, as on runbot: nothing marks where a final multi-line message stops in `*.out`, and `last_line` must stay the exception line.
- **`odoo-ci failure` shows the result's file when there is no log tail**, as a dim `--- <path> ---` line. For `stderr` results that path is the worker's `*.out` file, as `docs/guide.md` already promises.
- **Path cleaner: filesystem roots, not "any `/a/b/`".** A path loses its directories only when:
  - it starts a token: it is at the start of the text, or after whitespace, `"`, `'`, `(`, `[`, `<` or `=`;
  - its first directory is a filesystem root: `home`, `tmp`, `usr`, `opt`, `srv`, `var`, `data`, `mnt`, `root`, `run`, `nix`, `Users` or `private`.

  Routes (`GET /my/orders/5`), relative paths (`psae_x/data/a.xml`) and URL paths (`http://host:port/web/…`) keep their directories. An alternative, "the last segment has a file extension", was rejected: `res.users`, `res.partner` and the like look like extensions. Asset bundle ids change with any JS change (`/web/assets/1a2b/…`, Odoo 16: `/web/assets/12-1a2b/…`). The old cleaner hid them by accident; a dedicated cleaner now replaces them with `?`.
- **Stored fingerprints are recomputed when the store opens.** Without this, a baseline stored with the old cleaner would label its own browser and route errors `new` until the next baseline. `fingerprint.result_fingerprint(test_id, message, traceback)` is the one formula, used by the runner and by `Store.refresh_fingerprints`. A `stderr` message carries "(printed N times)", so its fingerprint comes from its traceback's exception line. Only rows with a fingerprint are touched: test failures and pre-fingerprint rows stay NULL. On the user's database this is one pass over `results` at daemon start.
- **Not in scope:** reporting WARNING lines (handoff "Next" item 2), attributing stray tracebacks to a test, stray tracebacks during template builds, labels after a basecheck. Those stay in the backlog.
- **JSON contract (`docs/cli-json.md`, add-only).** In the result detail, results gain `level`. `log:` results now also cover tracebacks logged at INFO. A `stderr` result's `traceback` may start with the line printed before it.

## Global Constraints

- TDD: write the test, watch it fail for the right reason, then the code. Bugs get a failing test first.
- Commit after each task. Messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files explicitly; never `git add -A` (`.mcp.json`, `.claude/` are local).
- Never modify developer checkouts (odoo, enterprise, client repos under `~/Dev/custom`, anything under `~/odoo-dev`).
- The JSON contract `docs/cli-json.md` is stable: add fields and values, never change what an existing one means.
- `bootstrap.py` imports only the stdlib at module level. Static analysis never imports Odoo.
- Every database odoo-ci creates or drops starts with `odooci_`.
- Unit tests: `uv run --extra dev python -m pytest -q`. Plain `uv run` drops the dev extra, and the `.venv` script shebangs point at the repo's old path, so call pytest through `python -m`.
- Real-Odoo tests: prefix with `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata`. The full suite takes about 20 minutes: run it in the background, wait for it, and read its output before claiming anything. The user's own odoo-ci daemon may share the PostgreSQL. Check `pg_stat_activity` before blaming the branch for a database collision.
- Check every `-k` filter against the real test names before relying on it: a filter that matches nothing "passes".
- Work on a branch `runbot-parity-follow-ups` cut from `main`. Do not push.

## Review Focus

1. **A record with `exc_info` but no exception** (`exc_info=(None, None, None)`, e.g. `_logger.info(..., exc_info=sys.exc_info())` outside an `except`) is not reported: no `Traceback` line is printed. Test in Task 1 (`test_error_log_handler_reports_tracebacks_logged_below_warning`).
2. **A record Odoo lowered while retrying a test** (`levelname` `_ERROR`, levelno INFO, with a traceback) is not reported, though the handler now listens at INFO. Test in Task 1 (same test).
3. **A traceback at the very top of `*.out`, or right after another block's exception line**, has no "line before". The previous exception line must not be taken as the next block's header. Test in Task 3 (`test_a_traceback_at_the_start_or_right_after_another_has_no_line_before`).
4. **Paths that start a token after `'`, `(`, `=` or `"`** (Python reprs, `Errno` messages, `key=value` logs) lose their directories. The same path inside a URL (`http://…/web/…`) or a route does not. Tests in Task 4.
5. **A stored `stderr` result whose message ends with "(printed N times)"** gets the same fingerprint after the refresh as a fresh one: the count is not part of it. Test in Task 5 (`test_a_stored_result_fingerprint_ignores_the_repeat_count_of_a_stray_traceback`, `test_stored_fingerprints_follow_the_current_cleaners`).

---

### Task 1: Tracebacks logged below WARNING are reported

**Files:**
- Modify: `src/odoo_ci/bootstrap.py` (`ErrorLogHandler`)
- Modify: `src/odoo_ci/templates.py` (`_build`, new `install_error`)
- Modify: `tests/fixtures/addons/odooci_fixture/tests/test_fixture.py` (new class `TestFixtureLoggedTraceback`)
- Test: `tests/test_bootstrap.py`, `tests/test_templates.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `log_error` events now also come for records below WARNING that carry an exception; their `level` is the record's `levelname` (`INFO`, `RUNBOT`). `templates.install_error(events: list[dict]) -> str`.

- [ ] **Step 1: Write the failing unit tests**

Append to `tests/test_bootstrap.py`:

```python
def test_error_log_handler_reports_tracebacks_logged_below_warning(harness):
    result, emitter, events = harness
    logger = logging.getLogger("odoo.addons.mail.models.mail_render_mixin")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    handler = bootstrap.ErrorLogHandler(emitter)
    logger.addHandler(handler)
    try:
        logger.info("no traceback")
        logger.info("no exception to show", exc_info=(None, None, None))
        for level in (logging.INFO, 25, logging.WARNING):  # 25: Odoo's RUNBOT level
            try:
                raise ValueError(f"at {level}")
            except ValueError:
                logger.log(level, "Failed to render template: %s", level, exc_info=True)
        try:
            raise KeyError("retried")
        except KeyError:
            lowered = logger.makeRecord(logger.name, logging.INFO, __file__, 1, "lowered", (),
                                        sys.exc_info())
        lowered.levelname = "_ERROR"  # what odoo.tools.misc.lower_logging does while retrying
        handler.emit(lowered)  # lower_logging calls emit directly
    finally:
        logger.removeHandler(handler)

    logs = [e for e in events() if e["event"] == "log_error"]
    assert [e["message"] for e in logs] == ["Failed to render template: 20",
                                            "Failed to render template: 25"]
    assert logs[0]["level"] == "INFO" and "ValueError: at 20" in logs[0]["traceback"]
```

Append to `tests/test_templates.py` (and add `install_error` to the `from odoo_ci.templates import …` line):

```python
def test_a_failed_install_names_its_first_error_not_an_info_traceback():
    events = [{"event": "log_error", "level": "INFO", "message": "Failed to render template: x"},
              {"event": "log_error", "level": "ERROR", "message": "inconsistent states\nmore"},
              {"event": "log_error", "level": "CRITICAL", "message": "later"}]

    assert install_error(events) == "inconsistent states"
    assert install_error(events[:1]) == "no error was logged"
    assert install_error([]) == "no error was logged"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_bootstrap.py tests/test_templates.py -k "below_warning or info_traceback"`
Expected: the bootstrap test FAILS (`[] == [...]`: the handler ignores INFO records). The templates test errors at import (`cannot import name 'install_error'`).

- [ ] **Step 3: Implement**

In `src/odoo_ci/bootstrap.py`, replace the class `ErrorLogHandler` header and the start of `emit` (everything up to `try: message = record.getMessage()`):

```python
class ErrorLogHandler(logging.Handler):
    """Reports the log records runbot fails a build on, except test results: ERROR and CRITICAL
    ones, and records below WARNING that carry a traceback (runbot fails on any `Traceback` line;
    a WARNING makes the build yellow and skips that check). Records Odoo lowered while retrying a
    test (`_ERROR`, see odoo.tools.misc.lower_logging) are ignored, as runbot does."""

    def __init__(self, emitter: Emitter):
        super().__init__(logging.INFO)
        self.emitter = emitter

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelname.startswith("_"):
            return
        has_traceback = bool(record.exc_info and record.exc_info[0] is not None)
        if record.levelno < logging.ERROR and (record.levelno >= logging.WARNING or not has_traceback):
            return
        if record.msg in IGNORED_LOG_FORMATS:
            return
        if record.msg == TEST_REPORT_FORMAT and record.args and record.args[0] in ("FAIL", "ERROR"):
            return
```

and in the rest of `emit`, replace

```python
        tb = None
        if record.exc_info and record.exc_info[0] is not None:
            tb = "".join(traceback.format_exception(*record.exc_info))
```

with

```python
        tb = "".join(traceback.format_exception(*record.exc_info)) if has_traceback else None
```

Update the module docstring's `log_error` line to say what `level` can be:

```
  {"event": "log_error", "logger": str, "level": str, "message": str, "traceback": str|null,
   "test": id|null}   (ERROR/CRITICAL records, and records below WARNING with a traceback)
```

In `src/odoo_ci/templates.py`, add after the `Template` dataclass:

```python
def install_error(events: list[dict]) -> str:
    """First line of the first ERROR/CRITICAL `log_error` event: what made an install fail.
    Tracebacks logged at INFO are reported too (bootstrap.ErrorLogHandler) but rarely say why."""
    for ev in events:
        if ev["level"] in ("ERROR", "CRITICAL"):
            return ev["message"].partition("\n")[0]
    return "no error was logged"
```

and in `_build` replace

```python
            first = errors[0]["message"].splitlines()[0] if errors else "no error was logged"
```

with

```python
            first = install_error(errors)
```

- [ ] **Step 4: Run the unit tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q tests/test_bootstrap.py tests/test_templates.py`
Expected: PASS (the real-Odoo tests in `test_templates.py` skip without `ODOOCI_TEST_*`).

- [ ] **Step 5: Write the real-Odoo test**

Append to `tests/fixtures/addons/odooci_fixture/tests/test_fixture.py`:

```python
@tagged("-standard", "odooci_logged_tb", "post_install", "-at_install")
class TestFixtureLoggedTraceback(TransactionCase):
    """Only runs when asked for with --test-tags odooci_logged_tb: tracebacks logged below ERROR.
    Runbot fails on the INFO one (any `Traceback` line); the WARNING one makes the build yellow."""

    def test_logs_tracebacks(self):
        for log in (_logger.info, _logger.warning):
            try:
                raise ValueError(f"deliberate {log.__name__} traceback")
            except ValueError:
                log("deliberate traceback logged with %s", log.__name__, exc_info=True)
```

Append to `tests/test_runner_odoo.py` after `test_a_traceback_printed_outside_logging_fails_the_run_like_runbot`:

```python
def test_a_traceback_logged_at_info_fails_the_run_like_runbot(stack):
    run = start(stack, "tags", tags="odooci_logged_tb")

    results = stack.store.results(run["id"])
    logged = [r for r in results if r["test_id"].startswith("log:")]
    assert run["status"] == "failed", run["error"]
    assert [(r["status"], r["message"], r["klass"]) for r in logged] == \
        [("error", "deliberate traceback logged with info", "TestFixtureLoggedTraceback")]
    assert "ValueError: deliberate info traceback" in stack.store.result(logged[0]["id"])["traceback"]
    assert [r["status"] for r in results if r["method"] == "test_logs_tracebacks"
            and not r["test_id"].startswith("log:")] == ["pass"]
```

- [ ] **Step 6: Run the real-Odoo test**

Check the filter first: `grep -n "def test_a_traceback_logged_at_info" tests/test_runner_odoo.py` must print one line.
Run (background; a few minutes when the template is cached): `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q tests/test_runner_odoo.py -k logged_at_info`
Expected: `1 passed`. (Its failing state was shown at unit level in Step 2; the real test proves the handler sees Odoo's records and that the WARNING one stays out.)

- [ ] **Step 7: Commit**

```bash
git add src/odoo_ci/bootstrap.py src/odoo_ci/templates.py tests/test_bootstrap.py tests/test_templates.py \
  tests/fixtures/addons/odooci_fixture/tests/test_fixture.py tests/test_runner_odoo.py
git commit -m "Tracebacks logged below WARNING are failures, like on runbot

Runbot fails a build on any Traceback line; a WARNING record makes the build yellow first,
which skips that check, so only INFO-level tracebacks (mail's 'Failed to render template')
turn it red. Records Odoo lowered while retrying a test are ignored, as runbot does.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Results keep the log level, and `odoo-ci failure` explains INFO tracebacks

**Files:**
- Modify: `src/odoo_ci/store.py` (`SCHEMA` results table, `MIGRATIONS`, `RESULT_COLUMNS`)
- Modify: `src/odoo_ci/runner.py` (`log_error_result`)
- Modify: `src/odoo_ci/ui.py` (`kind_text`)
- Modify: `docs/cli-json.md`, `docs/guide.md`
- Test: `tests/test_store.py`, `tests/test_runner_results.py`, `tests/test_ui.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: `log_error` events with `level` (Task 1).
- Produces: result rows with `level` (`str | None`), returned by `Store.result(id)` (`SELECT *`), not by `Store.results` (light listing).

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_store.py`:

```python
def test_old_databases_gain_the_level_column(tmp_path):
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript(OLD_RESULTS)
    db.close()

    store = Store(path)
    pid = store.upsert_project(tmp_path, "p", "18.0")
    run_id = store.create_run(pid, "fast", {})
    result_id = store.add_result(run_id, {"test_id": "log:x", "status": "error", "level": "INFO"})

    assert store.result(result_id)["level"] == "INFO"
```

Append to `tests/test_runner_results.py`:

```python
def test_log_errors_keep_the_level_they_were_logged_at(tmp_path):
    event = {"event": "log_error", "logger": "odoo.addons.mail.models.mail_render_mixin",
             "level": "INFO", "message": "Failed to render template: x",
             "traceback": "Traceback ...\nValueError: boom", "test": None}

    assert log_error_result(event, 0, tmp_path / "w.log")["level"] == "INFO"
```

In `tests/test_ui.py`, at the end of `test_one_failure_says_whose_it_is_and_how_to_rerun_it`, append:

```python
    info = {**log, "level": "INFO", "message": "Failed to render template: x"}
    assert "traceback logged at INFO outside an assertion: runbot fails on any traceback" in \
        render(ui.render_failure, info, root=None)
    assert ui.kind_text({**log, "level": "ERROR"}) == "error logged outside an assertion"
```

At the end of `test_a_traceback_logged_at_info_fails_the_run_like_runbot` in `tests/test_runner_odoo.py`, append:

```python
    assert stack.store.result(logged[0]["id"])["level"] == "INFO"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_store.py tests/test_runner_results.py tests/test_ui.py -k "level or whose_it_is"`
Expected: FAIL. `KeyError: 'level'` / `None == 'INFO'` for store and runner. The UI test fails because the INFO text is missing.

- [ ] **Step 3: Implement**

`src/odoo_ci/store.py`:
- in `SCHEMA`'s `results` table, after `fingerprint TEXT`, add `level TEXT`: change `    fingerprint TEXT\n);` to `    fingerprint TEXT,\n    level TEXT\n);`;
- `MIGRATIONS = [("runs", "selection_json", "TEXT"), ("results", "fingerprint", "TEXT"), ("results", "level", "TEXT")]`;
- append `"level"` to `RESULT_COLUMNS`. Leave `LIST_COLUMNS` alone.

`src/odoo_ci/runner.py` `log_error_result`: add `"level": event.get("level"),` to the returned dict, after `"fingerprint": …`. Update its docstring:

```python
    """A log record runbot fails on (ERROR, or a traceback logged below WARNING) outside an
    assertion; klass/method name the test running at the time."""
```

`src/odoo_ci/ui.py` `kind_text`, replace the `log:` branch:

```python
    if r["test_id"].startswith("log:"):
        if r.get("level") and r["level"] not in ("ERROR", "CRITICAL"):
            return (f"traceback logged at {r['level']} outside an assertion: "
                    "runbot fails on any traceback")
        return "error logged outside an assertion"
```

`docs/cli-json.md`:
- in the `test_id` paragraph, replace "`log:<logger>`: an ERROR log line outside an assertion (`klass`/`method`: the test running at the time, if any)." with "`log:<logger>`: an ERROR log line outside an assertion, or a traceback logged below WARNING (runbot fails on any `Traceback` line) (`klass`/`method`: the test running at the time, if any).";
- in "Result detail", replace "All result fields plus `traceback`, `log_tail` (last lines of the worker log), `logfile` and `screenshots` (PNG paths, tours only)." with "All result fields plus `traceback`, `log_tail` (last lines of the worker log), `logfile`, `level` (for `log:` results: the record's level, `ERROR`/`CRITICAL`, or `INFO`/`RUNBOT` for a traceback logged below WARNING; null otherwise) and `screenshots` (PNG paths, tours only).".

`docs/guide.md`, replace the `log:` bullet with:

```markdown
- **`log:` results** are errors logged outside an assertion, and tracebacks logged at INFO (mail's
  "Failed to render template"). Runbot fails on them too. `odoo-ci failure <id>` names the test
  they happened in and the command to rerun it.
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass (real-Odoo tests skip).

- [ ] **Step 5: Run the real-Odoo test**

Run (background): `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q tests/test_runner_odoo.py -k logged_at_info`
Expected: `1 passed`.

- [ ] **Step 6: Commit**

```bash
git add src/odoo_ci/store.py src/odoo_ci/runner.py src/odoo_ci/ui.py docs/cli-json.md docs/guide.md \
  tests/test_store.py tests/test_runner_results.py tests/test_ui.py tests/test_runner_odoo.py
git commit -m "Results keep the log level; odoo-ci failure explains tracebacks logged at INFO

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: `stderr` results keep the line before the traceback, join chains past multi-line messages, and name their file

**Files:**
- Modify: `src/odoo_ci/worker.py` (`stray_tracebacks`)
- Modify: `src/odoo_ci/ui.py` (`render_failure`)
- Modify: `docs/cli-json.md`, `docs/guide.md`
- Test: `tests/test_worker.py`, `tests/test_runner_results.py`, `tests/test_ui.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `stray_tracebacks(path) -> list[str]`: same signature. A block may now start with the line printed before `Traceback`, and may contain lines of multi-line exception messages inside a chain. Its last non-blank line is still the final exception line.

- [ ] **Step 1: Write the failing tests**

In `tests/test_worker.py`, change the last two assertions of `test_stray_tracebacks_are_found_with_chained_ones_kept_together` to:

```python
    assert [b.splitlines()[-1] for b in blocks] == ["RuntimeError: first", "ValueError: second"]
    assert [b.splitlines()[0] for b in blocks] == ["Exception in thread Thread-1 (_boom):",
                                                   "some other output"]
    assert "KeyError: 'x'" in blocks[1]
    assert stray_tracebacks(tmp_path / "missing.out") == []
```

and append:

```python
CHAINED_DETAIL = """Exception in thread odoo.service.cron.cron0:
Traceback (most recent call last):
  File "/odoo/odoo/sql_db.py", line 354, in execute
    res = self._obj.execute(query, params)
psycopg2.errors.UniqueViolation: duplicate key value violates unique constraint "res_partner_ref_uniq"
DETAIL:  Key (ref)=(A1) already exists.


The above exception was the direct cause of the following exception:

Traceback (most recent call last):
  File "/odoo/odoo/models.py", line 9, in create
odoo.exceptions.ValidationError: The operation cannot be completed
DETAIL:  Key (ref)=(A1) already exists.
next output
"""


def test_a_chain_whose_message_spans_lines_stays_one_traceback(tmp_path):
    out = tmp_path / "worker-0.out"
    out.write_text(CHAINED_DETAIL)

    [block] = stray_tracebacks(out)

    lines = block.splitlines()
    assert lines[0] == "Exception in thread odoo.service.cron.cron0:"
    assert lines[-1] == "odoo.exceptions.ValidationError: The operation cannot be completed"
    assert "DETAIL:  Key (ref)=(A1) already exists." in lines[:-1]


def test_a_traceback_at_the_start_or_right_after_another_has_no_line_before(tmp_path):
    out = tmp_path / "worker-0.out"
    tb = 'Traceback (most recent call last):\n  File "/a.py", line {n}, in f\nKeyError: {n}\n'
    out.write_text(tb.format(n=1) + tb.format(n=2))

    blocks = stray_tracebacks(out)

    assert [b.splitlines()[0] for b in blocks] == ["Traceback (most recent call last):"] * 2
    assert [b.splitlines()[-1] for b in blocks] == ["KeyError: 1", "KeyError: 2"]
```

Append to `tests/test_runner_results.py`:

```python
def test_the_line_before_a_stray_traceback_is_kept_out_of_its_message_and_fingerprint(tmp_path):
    tb = 'Traceback (most recent call last):\n  File "/t.py", line 1, in run\nRuntimeError: boom\n'
    a, b = tmp_path / "a.out", tmp_path / "b.out"
    a.write_text("Exception in thread Thread-1 (_run):\n" + tb)
    b.write_text("Exception in thread Thread-7 (_run):\n" + tb)

    [ra], [rb] = stray_traceback_results(a, 0), stray_traceback_results(b, 0)

    assert ra["traceback"].startswith("Exception in thread Thread-1 (_run):\nTraceback")
    assert ra["message"] == "RuntimeError: boom" and ra["fingerprint"] == rb["fingerprint"]
```

Append to `tests/test_ui.py`:

```python
def test_a_stray_traceback_detail_names_the_file_it_was_printed_in():
    stray = {"id": 7, "run_id": 42, "test_id": "stderr", "module": None, "klass": None,
             "method": None, "status": "error", "duration": None, "message": "RuntimeError: boom",
             "label": "new", "worker": 1, "logfile": "/runs/42/worker-1.out", "log_tail": None,
             "traceback": "Exception in thread Thread-1 (_run):\n"
                          "Traceback (most recent call last):\nRuntimeError: boom"}

    out = render(ui.render_failure, stray, root=None)

    assert "Exception in thread Thread-1 (_run):" in out
    assert out.splitlines()[-1] == "--- /runs/42/worker-1.out ---"
```

In `tests/test_runner_odoo.py`, `test_a_traceback_printed_outside_logging_fails_the_run_like_runbot`, append:

```python
    assert stack.store.result(stray[0]["id"])["traceback"].startswith("Exception in thread ")
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_worker.py tests/test_runner_results.py tests/test_ui.py -k "stray or chain or line_before or printed_in"`
Expected, all FAIL:
- the first-line assertions get `Traceback (most recent call last):`;
- `[block] = …` gets two blocks (`too many values to unpack`);
- the UI test's last line is the traceback's last line, not the path.

The "at the start or right after another" test already PASSES: it pins behaviour the change must keep.

- [ ] **Step 3: Implement**

In `src/odoo_ci/worker.py`, replace `stray_tracebacks` with:

```python
def stray_tracebacks(path: Path) -> list[str]:
    """Traceback blocks in an Odoo process's stdout/stderr file. Odoo logs to --logfile, so these
    were printed without logging (a dying thread, an exception in __del__); runbot fails a build
    on any traceback in its output. A block runs from `Traceback (most recent call last):` over
    the indented lines to the exception line. It starts with the line before when that line is
    not blank and not part of an earlier block ("Exception in thread …", "Exception ignored in:
    …": where it came from). Chained tracebacks stay in one block, also when an exception
    message spans lines (psycopg2's `DETAIL:`)."""
    try:
        lines = path.read_text(errors="replace").splitlines()
    except FileNotFoundError:
        return []
    blocks: list[str] = []
    i = taken = 0  # lines before `taken` belong to an earlier block
    while i < len(lines):
        if lines[i].strip() != TRACEBACK:
            i += 1
            continue
        start = i - 1 if i > taken and lines[i - 1].strip() else i
        while True:
            i += 1
            while i < len(lines) and lines[i].startswith((" ", "\t")):
                i += 1
            end = min(i + 1, len(lines))  # include the exception line
            j = end
            while j < len(lines) and lines[j].strip() and lines[j].strip() not in (TRACEBACK, *CHAINED):
                j += 1  # the rest of a message that spans lines
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].strip() in CHAINED:
                k = j + 1
                while k < len(lines) and not lines[k].strip():
                    k += 1
                if k < len(lines) and lines[k].strip() == TRACEBACK:
                    i = k
                    continue
            break
        blocks.append("\n".join(lines[start:end]))
        i = taken = end
    return blocks
```

In `src/odoo_ci/ui.py` `render_failure`, after the `if r.get("log_tail"): …` block, add:

```python
    elif r.get("logfile"):
        con.print()
        con.print(Text(f"--- {r['logfile']} ---", style="dim"))
```

`docs/cli-json.md`, in the `stderr` sentence of the `test_id` paragraph, after "`logfile` is the worker's stdout/stderr file;", insert: "`traceback` starts with the line printed before it (\"Exception in thread …\") when there is one;".

`docs/guide.md`, the `stderr` bullet: replace "`odoo-ci failure <id>` shows the traceback and the worker output file." with "`odoo-ci failure <id>` shows the traceback, the line printed before it (\"Exception in thread …\") and the worker output file. On runbot, a traceback (printed, or logged at INFO) in a build already yellow from a WARNING line only keeps it yellow; odoo-ci reports it either way."

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Run the real-Odoo stray test**

Check the filter: `grep -n "def test_a_traceback_printed_outside_logging" tests/test_runner_odoo.py` prints one line.
Run (background): `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q tests/test_runner_odoo.py -k printed_outside_logging`
Expected: `1 passed`.

- [ ] **Step 6: Commit**

```bash
git add src/odoo_ci/worker.py src/odoo_ci/ui.py docs/cli-json.md docs/guide.md tests/test_worker.py \
  tests/test_runner_results.py tests/test_ui.py tests/test_runner_odoo.py
git commit -m "stderr results keep the line before the traceback, join chains past DETAIL lines, name their file

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: The fingerprint path cleaner strips filesystem paths only

**Files:**
- Modify: `src/odoo_ci/fingerprint.py` (`CLEANERS`, `clean`, module docstring)
- Test: `tests/test_fingerprint.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `clean(text) -> str` and `fingerprint(message, traceback) -> str`: same signatures, new path rules (see Design decisions).

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_fingerprint.py`:

```python
def test_request_routes_relative_paths_and_urls_keep_their_directories():
    assert fingerprint("GET /my/orders/5 failed") != fingerprint("GET /shop/cart/5 failed")
    assert fingerprint("bad request on /web/image/res.partner/3/avatar_128") != \
        fingerprint("bad request on /web/image/res.users/3/avatar_128")
    assert fingerprint("cannot load psae_x/data/a.xml") != fingerprint("cannot load psae_y/data/a.xml")
    assert clean("GET /my/orders/5 failed") == "GET /my/orders/5 failed"
    assert clean("see http://localhost:8069/odoo/sales/5") == "see http://localhost:P/odoo/sales/5"


def test_filesystem_paths_lose_their_directories_wherever_a_token_starts():
    for text, expected in [
        ("No such file or directory: '/tmp/odooci-1/a.pdf'", "No such file or directory: 'a.pdf'"),
        ('File "/home/u/src/abc/odoo/models.py"', 'File "models.py"'),
        ("PosixPath('/opt/odoo/addons/web/x.js')", "PosixPath('x.js')"),
        ("path=/srv/data/filestore/odooci_run_1/ab/abcd", "path=abcd"),
        ("loading /Users/me/odoo/a.xml", "loading a.xml"),
        ("[/var/lib/odoo/sessions/x]", "[x]"),
    ]:
        assert clean(text) == expected, text


def test_asset_bundle_ids_in_urls_are_cleaned():
    for unique in ("1a2b3c4", "12-1a2b3c4", "debug"):  # 17+, 16, debug assets
        assert clean(f"GET /web/assets/{unique}/web.assets_tests.min.js") == \
            "GET /web/assets/?/web.assets_tests.min.js"
```

In `test_clean_and_last_line`, the fake path `/x/y/z.py` is not under a filesystem root any more. Change its first line to:

```python
    assert clean(' File "/home/y/z.py", line 7 ') == 'File "z.py", line N'
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_fingerprint.py`
Expected: FAIL.
- Routes: `clean("GET /my/orders/5 failed")` gives `"GET 5 failed"`.
- URL: `http://localhost:Psales/5`-like output.
- Assets: the old cleaner strips the whole path, giving `GET web.assets_tests.min.js`.
- The filesystem-path cases and `test_same_error_…` already pass. They pin behaviour the change must keep.

- [ ] **Step 3: Implement**

In `src/odoo_ci/fingerprint.py`, replace the module docstring and `CLEANERS`/`clean`:

```python
"""Fingerprints of error messages: the same error on the base branch has the same fingerprint.

Like runbot's build errors (runbot/models/build_error.py `_parse_logs`): a hash of the message
after removing what differs between two runs of the same code (line numbers, addresses, the
directories of filesystem paths, odoo-ci database names, worker HTTP ports, asset bundle ids and
positions in JS bundles). Record ids, URL routes and relative paths are kept: merging two
different errors would hide a regression.
"""
from __future__ import annotations

import hashlib
import re

FILESYSTEM_ROOTS = {"home", "tmp", "usr", "opt", "srv", "var", "data", "mnt", "root", "run", "nix",
                    "Users", "private"}
SEGMENT = r"[^/\s\"':,()\[\]<>]+"
# a path that starts a token: at the start, or after whitespace, a quote, a bracket or `=`
TOKEN_PATH = re.compile(rf"(?<![^\s\"'(\[<=])((?:/{SEGMENT})+)/({SEGMENT})")


def _strip_directories(match: re.Match) -> str:
    """`/home/u/x.py` -> `x.py`; routes (`/my/orders/5`) are not under a filesystem root."""
    directories, name = match.groups()
    return name if directories.split("/")[1] in FILESYSTEM_ROOTS else match.group(0)


CLEANERS = (
    (TOKEN_PATH, _strip_directories),
    (re.compile(r"(/web/assets/)[^/\s\"']+/"), r"\1?/"),  # bundle ids change with any JS change
    (re.compile(r"\bline \d+"), "line N"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "0x?"),
    (re.compile(r"\bodooci_\w+"), "odooci_?"),
    (re.compile(r"\b(127\.0\.0\.1|localhost):\d+"), r"\1:P"),  # each worker has its own HTTP port
    (re.compile(r"(\.js):\d+(?::\d+)?"), r"\1:N"),  # positions in a JS bundle move with any JS change
)


def clean(text: str) -> str:
    for pattern, replacement in CLEANERS:
        text = pattern.sub(replacement, text)
    return text.strip()
```

(`re.sub` accepts a function as the replacement, so the loop stays as it is.)

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q tests/test_fingerprint.py tests/test_runner_results.py tests/test_scheduler.py`
Expected: PASS, including the existing `test_browser_errors_from_other_worker_ports_and_bundle_positions_have_one_fingerprint` (bundles `1a2b` and `9f8e` now meet through the asset cleaner).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/fingerprint.py tests/test_fingerprint.py
git commit -m "Fingerprints strip directories of filesystem paths only, not routes or relative paths

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Stored fingerprints follow the current cleaners

**Files:**
- Modify: `src/odoo_ci/fingerprint.py` (new `result_fingerprint`)
- Modify: `src/odoo_ci/runner.py` (`log_error_result`, `stray_traceback_results` use it)
- Modify: `src/odoo_ci/store.py` (new `refresh_fingerprints`, called from `__init__`)
- Test: `tests/test_fingerprint.py`, `tests/test_store.py`

**Interfaces:**
- Consumes: `fingerprint`, `last_line` (`fingerprint.py`).
- Produces: `result_fingerprint(test_id: str, message: str | None, traceback: str | None) -> str`; `Store.refresh_fingerprints() -> int` (number of rows changed).

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_fingerprint.py` (and add `result_fingerprint` to its import line):

```python
def test_a_stored_result_fingerprint_ignores_the_repeat_count_of_a_stray_traceback():
    tb = 'Traceback (most recent call last):\n  File "/home/a.py", line 1, in f\nRuntimeError: boom'
    assert result_fingerprint("stderr", "RuntimeError: boom (printed 3 times)", tb) == \
        fingerprint("RuntimeError: boom", tb)
    assert result_fingerprint("log:odoo.x", "boom", tb) == fingerprint("boom", tb)
```

Append to `tests/test_store.py` (add `from odoo_ci.fingerprint import fingerprint` to the imports):

```python
def test_stored_fingerprints_follow_the_current_cleaners(tmp_path):
    path = tmp_path / "s.sqlite"
    store = Store(path)
    _, run_id = new_run(store, tmp_path / "repo")
    tb = "Traceback (most recent call last):\nRuntimeError: boom"
    log = store.add_result(run_id, fail_result("log:odoo.http", message="GET /my/orders/5 failed",
                                               traceback=None, fingerprint="stale1"))
    stray = store.add_result(run_id, fail_result("stderr", message="RuntimeError: boom (printed 2 times)",
                                                 traceback=tb, fingerprint="stale2"))
    test = store.add_result(run_id, fail_result())  # a test failure has no fingerprint

    Store(path)  # what the daemon does when it starts

    assert store.result(log)["fingerprint"] == fingerprint("GET /my/orders/5 failed")
    assert store.result(stray)["fingerprint"] == fingerprint("RuntimeError: boom", tb)
    assert store.result(test)["fingerprint"] is None
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_fingerprint.py tests/test_store.py -k "repeat_count or current_cleaners"`
Expected: FAIL. The first test fails on `ImportError: cannot import name 'result_fingerprint'` (the whole file errors at import). The store test gets `'stale1' == '…'`.

- [ ] **Step 3: Implement**

Append to `src/odoo_ci/fingerprint.py`:

```python
def result_fingerprint(test_id: str, message: str | None, traceback: str | None) -> str:
    """The fingerprint of a `log:` or `stderr` result. A `stderr` message carries a repeat count
    ("(printed 2 times)"), so its fingerprint comes from the traceback's exception line."""
    if test_id == "stderr":
        return fingerprint(last_line(traceback), traceback)
    return fingerprint(message, traceback)
```

In `src/odoo_ci/runner.py`:
- import `result_fingerprint` from `.fingerprint` alongside what it imports there now (`fingerprint`, `last_line`; drop any name that becomes unused);
- in `log_error_result`, compute the test id once and use it:

```python
    test_id = f"log:{event['logger']}"
    return {"test_id": test_id, ...,
            "fingerprint": result_fingerprint(test_id, event["message"], event.get("traceback")),
            "level": event.get("level")}
```

(keep every other key as it is);
- in `stray_traceback_results`, replace `fp = fingerprint(exception, block)` with `fp = result_fingerprint("stderr", None, block)`.

In `src/odoo_ci/store.py`, import `from .fingerprint import result_fingerprint`. At the end of `Store.__init__`, after the migrations loop (outside the `with`), add `self.refresh_fingerprints()`. Add the method after `failing_keys`:

```python
    def refresh_fingerprints(self) -> int:
        """Recompute stored fingerprints with the current cleaners, so that a cleaner change does
        not label known errors `new`. Rows without one (test failures, rows stored before
        fingerprints existed) stay NULL. Returns how many changed."""
        with self._lock:
            rows = self._db.execute("SELECT id, test_id, message, traceback, fingerprint FROM results "
                                    "WHERE fingerprint IS NOT NULL").fetchall()
            changed = [(fp, r["id"]) for r in rows
                       if (fp := result_fingerprint(r["test_id"], r["message"], r["traceback"]))
                       != r["fingerprint"]]
            self._db.executemany("UPDATE results SET fingerprint = ? WHERE id = ?", changed)
        return len(changed)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass (`test_old_databases_gain_the_fingerprint_column` too: its row's fingerprint `f1` gets recomputed only when the store is opened again, which it is not).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/fingerprint.py src/odoo_ci/runner.py src/odoo_ci/store.py tests/test_fingerprint.py \
  tests/test_store.py
git commit -m "Stored fingerprints are recomputed when the store opens, so cleaner changes keep labels

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Full verification, backlog and handoff

**Files:**
- Modify: `docs/backlog.md`
- Create: `docs/handoff/2026-10-14-parity-follow-ups-done.md`

- [ ] **Step 1: Unit suite and lint**

Run: `uv run --extra dev python -m pytest -q` and `uv run --extra dev ruff check src tests`
Expected: all tests pass; ruff reports nothing in the files this branch touched (`git diff main --name-only`).

- [ ] **Step 2: Real-Odoo suite (18.0), in the background**

Check `pg_stat_activity` for the user's daemon first (`psql -d postgres -c "select datname from pg_stat_activity where datname like 'odooci_%'"`). Then run in the background:
`ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q`
Wait for it (about 20 minutes) and read the whole summary.
Expected: all pass. `test_module_run_reports_every_outcome_and_cleans_up` is the one that would show a spurious INFO traceback in an ordinary run: it pins the run's `log:` results to exactly one. Any failure: use superpowers:systematic-debugging before changing code.

- [ ] **Step 3: Backlog**

In `docs/backlog.md`, section "From the runbot source (2026-10-13)":
- remove the items **Tracebacks on INFO/WARNING log records fail runbot builds.**, **`stderr` result polish** and **Fingerprint path cleaner over-merges** (done);
- add to the **Report WARNING lines.** item: "A WARNING row in runbot's log database (`--log-db-level 25`) turns the build `warn` (`ir_logging.create`). `_check_error` then skips its traceback check, so tracebacks logged at WARNING never fail a build, and INFO or printed tracebacks in a yellow build stay yellow (runbot `916c1724`, Dec 2025). Labelling warnings should say that."
- add a new item: "**Log level parity.** Runbot runs Odoo with `--log-level=test` (`build_config.py`); odoo-ci uses `info`. Check what `test` adds in 16–19 and whether a traceback logged at DEBUG under `odoo.tests` can then fail a runbot build. (2026-10-14)"

- [ ] **Step 4: Handoff**

Write `docs/handoff/2026-10-14-parity-follow-ups-done.md` in the style of `docs/handoff/2026-10-13-parity-done-next.md`, with the sections State, Next (ranked), Lessons and Prompt for the next agent:
- what merged;
- test counts from Steps 1–2;
- the corrected runbot finding (WARNING tracebacks do not fail);
- Next, starting from the old list without item 1: WARNING lines (agree a short design first), venv check, excluded-tests refresh, result reuse.

- [ ] **Step 5: Commit**

```bash
git add docs/backlog.md docs/handoff/2026-10-14-parity-follow-ups-done.md
git commit -m "Backlog and handoff after the runbot parity follow-ups

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Added during execution (user request, 2026-10-14): timestamps and dates in fingerprints

Bug report on `psae-thg-ingredients` runs 39–41: an `odoo.sql_db` "bad query" log error embeds
`create_date` (`'2026-10-14 13:44:15.520823'`), so the same error got a new fingerprint in every run
and was labelled `new` against the basecheck. `fingerprint.CLEANERS` now replaces datetimes with
`<ts>` and bare dates with `<date>` (a baseline from yesterday and a run today differ on
`fields.Date.today()`). Test: `tests/test_fingerprint.py::test_timestamps_and_dates_in_messages_are_cleaned`.
Checked against the user's store: the nine real results of runs 39–41 now share one fingerprint;
Task 5's refresh recomputes stored ones when the daemon restarts.
The report's other bug (at_install tests run on an installed database) gets its own plan after this
branch.
