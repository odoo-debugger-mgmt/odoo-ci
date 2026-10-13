# Runbot Error Parity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** odoo-ci reports the errors runbot fails on, and labels them new/baseline correctly:
- tracebacks Odoo prints without logging them become failures;
- log errors are matched against the base branch by what they say, not only by which logger wrote them;
- failures a basecheck cannot rerun wait for a baseline instead of being called "new";
- Odoo runs with `ODOO_RUNBOT=1`, as on runbot.

**Architecture:**
- A new pure module, `fingerprint.py`, hashes a cleaned error message the way runbot's build errors do: line numbers, addresses, paths and `odooci_*` database names are removed first.
- Results get a `fingerprint` column. `store.failing_keys` and `scheduler.label_against` match log errors on `(test_id, klass, method, fingerprint)`. A key without a fingerprint (stored before this change) matches as before.
- `worker.stray_tracebacks` finds `Traceback (most recent call last):` blocks in an Odoo process's stdout/stderr file (`*.out`). Logging goes to `--logfile`, so every traceback in `*.out` is one that was never logged.
- `runner.stray_traceback_results` turns them into `stderr` error results: one per distinct fingerprint, with a repeat count. They are added after prepare, after each worker and after the at_install part.

**Tech Stack:** Python 3.12, SQLite (`store.py`), pytest, `uv`; the real-Odoo tests need Odoo 18 sources (`ODOOCI_TEST_*` variables).

**Spec:** No separate design doc. The binding requirements are four items in `docs/backlog.md`:
- in "From the runbot source (2026-10-13)": **Raw tracebacks fail runbot builds.**, **Baseline key ignores the error message.** and **`ODOO_RUNBOT=1`.**;
- in "Selection and labels": the item starting "Failures a `basecheck` cannot rerun".

Evidence: `~/Dev/.other/runbot`, a clone of `odoo/runbot` (branch 19.0 at `1fc0440c`). In it, `runbot/models/build_config.py` `_check_error` covers both ERROR lines and stray tracebacks; `runbot/models/build_error.py` `_parse_logs` builds the fingerprint; `runbot/data/runbot_error_regex_data.xml` holds the cleaning regexes.

## Design decisions (made while planning; the user reviews them with the plan)

- **What a fingerprint covers.** It hashes the cleaned `message` plus the cleaned *last line* of the traceback (the exception line), not the whole traceback. Frames differ between the base export and the working checkout (paths, line numbers), and the exception line is what identifies the error. Record ids and other numbers are **kept**: merging two different errors would hide a regression, while a shifted id only produces a false "new".
- **Which results get one.** Only `log:` and `stderr` results get a fingerprint. Test failures keep matching on test identity alone. A "same test, different error" label is backlog, not part of this plan.
- **Backward compatibility.** A base key with `fingerprint` NULL matches any fingerprint, and a result with `fingerprint` NULL matches any base key with the same test identity. Baselines stored before this change therefore keep labelling as before.
- **How stray tracebacks are reported.** Each becomes a result with `test_id` `stderr`, `status` `error`, `module`/`klass`/`method` null, and `logfile` set to the `*.out` file. They are not attributed to a test: `*.out` has no timestamps. Attributing them through thread and unraisable-exception hooks in `bootstrap.py` is backlog. Chained tracebacks ("During handling of the above exception…") count as one, and repeats with the same fingerprint are counted rather than stored again.
- **Not in scope:** stray tracebacks during template builds (`templates.py`), WARNING lines, and the venv/requirements check. Those are separate backlog items.
- **JSON contract (`docs/cli-json.md`, add-only).** Results gain a `fingerprint` field. `test_id` gains the value `stderr`. The wording for `unlabelled` changes to say that results a basecheck cannot rerun wait for a baseline.

## Global Constraints

- TDD: write the test, watch it fail for the right reason, then the code. Bugs get a failing test first.
- Commit after each task. Messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files explicitly; never `git add -A` (`.mcp.json`, `.claude/` and the sandbox's `/dev/null` placeholders such as `.bashrc` and `.gitconfig` are local).
- Never modify developer checkouts (odoo, enterprise, client repos under `~/Dev/custom`).
- The JSON contract `docs/cli-json.md` is stable: add fields and values, never change what an existing one means.
- `bootstrap.py` imports only the stdlib at module level. This plan does not touch it.
- Every database odoo-ci creates or drops starts with `odooci_`.
- Unit tests: `uv run --extra dev python -m pytest -q`. Plain `uv run` drops the dev extra, and the `.venv` script shebangs point at the repo's old path (`~/Dev/odoo-ci`), so call pytest through `python -m`.
- Real-Odoo tests (Task 5, Task 6): `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q tests/test_runner_odoo.py`. The full set takes about 17 minutes: run it in the background and wait for it.
- Work on a branch `runbot-error-parity` cut from `main`.

## Review Focus

1. **A traceback printed many times** (one dying thread per request in a tour) gives one result with "(printed N times)", not N results. Test in Task 5 (`test_stray_tracebacks_become_one_error_per_distinct_traceback`).
2. **A missing or empty `*.out` file** (the process never started, or was cancelled) adds nothing and does not crash. Test in Task 5 (`test_stray_tracebacks_are_found_with_chained_ones_kept_together`, the `missing.out` line).
3. **A baseline stored before fingerprints existed** labels a new run's log errors exactly as before. Test in Task 3 (`test_a_baseline_stored_before_fingerprints_matches_log_errors_like_before`).
4. **The same error seen from another source path, line number or database name** (base export vs working checkout, `odooci_run_1_w0` vs `odooci_run_2_w1`) has one fingerprint, but a different exception does not. Tests in Task 2.
5. **After a basecheck leaves some results unlabelled**, `labels_pending` must not make `odoo-ci run --wait` wait forever. The warning must not contain `stay unlabelled` (that marker means "never"). `follow.py` already stops when no base-branch run is queued or running. Test in Task 4 (the warning text assertion).

---

### Task 1: Run Odoo with `ODOO_RUNBOT=1`

**Files:**
- Modify: `src/odoo_ci/worker.py` (`run_odoo`, the `subprocess.Popen` call)
- Test: `tests/test_worker.py`

**Interfaces:**
- Produces: every Odoo process odoo-ci starts (template builds, prepare, workers, the at_install part) has `ODOO_RUNBOT=1` in its environment. No signature changes.

- [ ] **Step 1: Write the failing test**

In `tests/test_worker.py`, make the fake bootstrap print the variable. Change the first lines of `FAKE_BOOTSTRAP` from

```python
FAKE_BOOTSTRAP = r'''
import argparse, json, sys, time
parser = argparse.ArgumentParser()
```

to

```python
FAKE_BOOTSTRAP = r'''
import argparse, json, os, sys, time
print("ODOO_RUNBOT=" + os.environ.get("ODOO_RUNBOT", ""), flush=True)
parser = argparse.ArgumentParser()
```

and add after `test_cancel_kills_the_process`:

```python
def test_odoo_runs_with_runbots_environment_marker(tmp_path, fake):
    run(tmp_path, fake, [])
    assert "ODOO_RUNBOT=1" in (tmp_path / "out").read_text()
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run --extra dev python -m pytest -q tests/test_worker.py`
Expected: FAIL in `test_odoo_runs_with_runbots_environment_marker`. The out file contains `ODOO_RUNBOT=` with an empty value. The other worker tests pass.

- [ ] **Step 3: Write the implementation**

In `src/odoo_ci/worker.py`, in `run_odoo`, change

```python
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                cwd=env.odoo_src, start_new_session=True)
```

to

```python
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                cwd=env.odoo_src, start_new_session=True,
                                env={**os.environ, "ODOO_RUNBOT": "1"})  # set in every runbot container
```

(`os` is already imported in `worker.py`.)

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q tests/test_worker.py`, then `uv run --extra dev python -m pytest -q`.
Expected: PASS for both.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/worker.py tests/test_worker.py
git commit -m "Run Odoo with ODOO_RUNBOT=1, like every runbot container

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Error fingerprints

**Files:**
- Create: `src/odoo_ci/fingerprint.py`
- Test: `tests/test_fingerprint.py`

**Interfaces:**
- Produces: `fingerprint.clean(text: str) -> str`, `fingerprint.last_line(text: str | None) -> str`, `fingerprint.fingerprint(message: str | None, traceback: str | None = None) -> str` (16 hex characters). Tasks 3 and 5 use `fingerprint` and `last_line`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_fingerprint.py`:

```python
from odoo_ci.fingerprint import clean, fingerprint, last_line


def test_same_error_from_other_paths_lines_addresses_and_databases_has_one_fingerprint():
    a = fingerprint('bad value in "/home/a/runs/1/client/psae_x/models/x.py", line 12 '
                    "at 0x7f3a2b on odooci_run_1_w0",
                    'Traceback (most recent call last):\n  File "/a/b.py", line 3, in f\nValueError: boom')
    b = fingerprint('bad value in "/srv/sources/abc/psae_x/models/x.py", line 40 '
                    "at 0x55aa on odooci_run_2_w1",
                    'Traceback (most recent call last):\n  File "/c/d.py", line 9, in f\nValueError: boom')
    assert a == b and len(a) == 16


def test_other_messages_exceptions_and_record_ids_have_other_fingerprints():
    assert fingerprint("boom") != fingerprint("bang")
    request = "Exception during request handling."
    assert fingerprint(request, "Traceback ...\nValueError: a") != \
        fingerprint(request, "Traceback ...\nKeyError: 'b'")
    assert fingerprint("res.partner(1,) is locked") != fingerprint("res.partner(2,) is locked")


def test_clean_and_last_line():
    assert clean(' File "/x/y/z.py", line 7 ') == 'File "z.py", line N'
    assert last_line("Traceback\n  File x\nKeyError: 'k'\n\n") == "KeyError: 'k'"
    assert last_line(None) == "" and fingerprint(None) == fingerprint("")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_fingerprint.py`
Expected: FAIL (collection error) with `ModuleNotFoundError: No module named 'odoo_ci.fingerprint'`.

- [ ] **Step 3: Write the implementation**

Create `src/odoo_ci/fingerprint.py`:

```python
"""Fingerprints of error messages: the same error on the base branch has the same fingerprint.

Like runbot's build errors (runbot/models/build_error.py `_parse_logs`): a hash of the message
after removing what differs between two runs of the same code (line numbers, addresses, paths,
odoo-ci database names). Record ids and other numbers are kept: merging two different errors
would hide a regression.
"""
from __future__ import annotations

import hashlib
import re

CLEANERS = (
    (re.compile(r"(?:/[^/\s\"':,()]+)+/(?=[^/\s\"':,()]+)"), ""),  # directories of absolute paths
    (re.compile(r"\bline \d+"), "line N"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "0x?"),
    (re.compile(r"\bodooci_\w+"), "odooci_?"),
)


def clean(text: str) -> str:
    for pattern, replacement in CLEANERS:
        text = pattern.sub(replacement, text)
    return text.strip()


def last_line(text: str | None) -> str:
    """The last non-blank line: for a traceback, the exception (`ValueError: boom`)."""
    lines = [line for line in (text or "").splitlines() if line.strip()]
    return lines[-1].strip() if lines else ""


def fingerprint(message: str | None, traceback: str | None = None) -> str:
    """16 hex digits of sha256 over the cleaned message and the cleaned exception line."""
    key = clean(message or "") + "\n" + clean(last_line(traceback))
    return hashlib.sha256(key.encode()).hexdigest()[:16]
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q tests/test_fingerprint.py`, then `uv run --extra dev python -m pytest -q`.
Expected: PASS for both.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/fingerprint.py tests/test_fingerprint.py
git commit -m "Error fingerprints: hash of the cleaned message, like runbot's build errors

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Label log errors by fingerprint

**Files:**
- Modify: `src/odoo_ci/store.py` (`SCHEMA` results table, `MIGRATIONS`, `RESULT_COLUMNS`, `LIST_COLUMNS`, `failing_keys`)
- Modify: `src/odoo_ci/daemon/scheduler.py` (`label_against`)
- Modify: `src/odoo_ci/runner.py` (`log_error_result`)
- Modify: `docs/cli-json.md` (Results section)
- Test: `tests/test_store.py`, `tests/test_scheduler.py`
- Create: `tests/test_runner_results.py`

**Interfaces:**
- Consumes: `fingerprint.fingerprint` (Task 2).
- Produces:
  - `Store.failing_keys(run_id) -> set[tuple[str, str | None, str | None, str | None]]`, i.e. `(test_id, klass, method, fingerprint)`.
  - Result dicts from `Store.results(...)` include `fingerprint`.
  - `label_against(store, run_id, base_keys, *, rerun_only=False)`. The keyword is added here with its default; Task 4 uses it.
  - `log_error_result(...)` returns a dict with a `fingerprint` key.

- [ ] **Step 1: Write the failing tests**

In `tests/test_store.py`, in `test_labels_are_stored_counted_and_filterable`, change the `failing_keys` assertion to the 4-tuples:

```python
    assert store.failing_keys(run_id) == {("odoo.addons.m.tests.t.C.test_a", "C", "test_a", None),
                                          ("odoo.addons.m.tests.t.C.test_b", "C", "test_b", None)}
```

and add after `test_old_databases_gain_the_selection_column`:

```python
OLD_RESULTS = OLD_SCHEMA + """
CREATE TABLE results (id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id),
                      test_id TEXT NOT NULL, module TEXT, klass TEXT, method TEXT, status TEXT NOT NULL,
                      duration REAL, message TEXT, traceback TEXT, log_tail TEXT, label TEXT,
                      worker INTEGER, logfile TEXT);
"""


def test_old_databases_gain_the_fingerprint_column(tmp_path):
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript(OLD_RESULTS)
    db.close()

    store = Store(path)
    pid = store.upsert_project(tmp_path, "p", "18.0")
    run_id = store.create_run(pid, "fast", {})
    store.add_result(run_id, {"test_id": "log:x", "status": "error", "fingerprint": "f1"})

    assert store.results(run_id)[0]["fingerprint"] == "f1"
    assert store.failing_keys(run_id) == {("log:x", None, None, "f1")}
```

In `tests/test_scheduler.py`, add after `test_failures_are_labelled_against_the_matching_baseline`:

```python
def log_error(store, run_id, message, fingerprint):
    store.add_result(run_id, {"test_id": "log:odoo.addons.m.models", "module": "m", "klass": "C",
                              "method": "test_a", "status": "error", "message": message,
                              "fingerprint": fingerprint})


def test_log_errors_match_the_baseline_only_with_the_same_fingerprint(env):
    store, pid, scheduler, _ = env
    baseline = finished(store, pid, "baseline")
    log_error(store, baseline, "known", "f1")
    run = finished(store, pid, "fast")
    log_error(store, run, "known", "f1")
    log_error(store, run, "other", "f2")  # same logger, same test, another error

    scheduler.after_run(run)

    assert {r["message"]: r["label"] for r in store.results(run, ["fail", "error"])} == \
        {"known": "baseline", "other": "new"}


def test_a_baseline_stored_before_fingerprints_matches_log_errors_like_before(env):
    store, pid, scheduler, _ = env
    baseline = finished(store, pid, "baseline")
    log_error(store, baseline, "known", None)
    run = finished(store, pid, "fast")
    log_error(store, run, "anything", "f2")

    scheduler.after_run(run)

    assert [r["label"] for r in store.results(run, ["fail", "error"])] == ["baseline"]
```

Create `tests/test_runner_results.py`:

```python
from odoo_ci.fingerprint import fingerprint
from odoo_ci.runner import log_error_result


def test_log_errors_carry_the_fingerprint_of_their_message(tmp_path):
    event = {"event": "log_error", "logger": "odoo.addons.m.models.x", "level": "ERROR",
             "message": "boom at 0x7f00", "traceback": "Traceback ...\nValueError: boom", "test": None}

    r = log_error_result(event, 0, tmp_path / "w.log")

    assert r["fingerprint"] == fingerprint("boom at 0x7f00", "Traceback ...\nValueError: boom")
    assert r["test_id"] == "log:odoo.addons.m.models.x" and r["module"] == "m"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_store.py tests/test_scheduler.py tests/test_runner_results.py`
Expected: FAIL.
- `test_labels_are_stored_counted_and_filterable`: `failing_keys` returns 3-tuples.
- `test_old_databases_gain_the_fingerprint_column`: `KeyError: 'fingerprint'`. `add_result` drops the unknown key today, so the listed result has no `fingerprint`.
- `test_log_errors_match_the_baseline_only_with_the_same_fingerprint`: `other` is labelled `baseline`.
- `test_log_errors_carry_the_fingerprint_of_their_message`: `KeyError: 'fingerprint'`.
- `test_a_baseline_stored_before_fingerprints_matches_log_errors_like_before` **passes already**. It guards the old behaviour and must still pass after Step 3.

- [ ] **Step 3: Write the implementation**

In `src/odoo_ci/store.py`:
- In `SCHEMA`, in `CREATE TABLE IF NOT EXISTS results`, change the line `    logfile TEXT` to `    logfile TEXT,` and add a line after it: `    fingerprint TEXT`.
- Change `MIGRATIONS` to:

```python
MIGRATIONS = [("runs", "selection_json", "TEXT"), ("results", "fingerprint", "TEXT")]
```

- Change `RESULT_COLUMNS` and `LIST_COLUMNS` to:

```python
RESULT_COLUMNS = ("test_id", "module", "klass", "method", "status", "duration", "message",
                  "traceback", "log_tail", "label", "worker", "logfile", "fingerprint")
LIST_COLUMNS = ("id, run_id, test_id, module, klass, method, status, duration, message, label, worker, "
                "fingerprint")
```

- Replace `failing_keys` with:

```python
    def failing_keys(self, run_id: int) -> set[tuple[str, str | None, str | None, str | None]]:
        """(test_id, klass, method, fingerprint) of every failing result; fingerprint is only set
        for log errors and stray tracebacks."""
        rows = self._query("SELECT test_id, klass, method, fingerprint FROM results "
                           "WHERE run_id = ? AND status IN ('fail', 'error')", (run_id,))
        return {(r["test_id"], r["klass"], r["method"], r["fingerprint"]) for r in rows}
```

In `src/odoo_ci/daemon/scheduler.py`, replace `label_against` with:

```python
def label_against(store: Store, run_id: int, base_keys: set[tuple], *, rerun_only: bool = False) -> None:
    """Label `run_id`'s unlabelled failures: `baseline` when the same failure is in `base_keys`.

    Log errors and stray tracebacks also match on their fingerprint. A key or a result without
    one (stored before fingerprints existed) matches on test identity alone. With `rerun_only`
    (a basecheck's keys), results it could not rerun (no module) stay unlabelled.
    """
    identities = {key[:3] for key in base_keys}
    labels = {}
    for r in store.results(run_id, ["fail", "error"], label="unlabelled"):
        if rerun_only and r["module"] is None:
            continue
        identity = (r["test_id"], r["klass"], r["method"])
        known = ((*identity, r["fingerprint"]) in base_keys or (*identity, None) in base_keys
                 or (r["fingerprint"] is None and identity in identities))
        labels[r["id"]] = "baseline" if known else "new"
    store.set_labels(labels)
```

In `src/odoo_ci/runner.py`, add the import `from .fingerprint import fingerprint` (in the alphabetical block after `from .errors import …`). In `log_error_result`, add the key to the returned dict:

```python
            "log_tail": tail_lines(logfile, 40), "worker": worker, "logfile": str(logfile),
            "fingerprint": fingerprint(event["message"], event.get("traceback"))}
```

(This replaces the dict's last line, `"log_tail": tail_lines(logfile, 40), "worker": worker, "logfile": str(logfile)}`.)

In `docs/cli-json.md`, in "## Results":
- Add `"fingerprint": null` after `"worker": 0` in the example JSON object.
- Add this bullet after the `label` bullet:

```markdown
- `fingerprint`: for `log:` (and `stderr`) results, a hash of the cleaned error message and
  exception; the same error on the base branch has the same fingerprint, a different error from
  the same logger in the same test does not. `null` for test results.
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q tests/test_store.py tests/test_scheduler.py tests/test_runner_results.py`, then `uv run --extra dev python -m pytest -q`.
Expected: PASS for both.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/store.py src/odoo_ci/daemon/scheduler.py src/odoo_ci/runner.py docs/cli-json.md \
        tests/test_store.py tests/test_scheduler.py tests/test_runner_results.py
git commit -m "Label log errors against the base branch by fingerprint, not only by logger

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: A basecheck leaves what it cannot rerun to the baseline

**Files:**
- Modify: `src/odoo_ci/daemon/scheduler.py` (`Scheduler._label_from_check`)
- Modify: `docs/cli-json.md` (the `unlabelled` wording in "## Run")
- Modify: `skill/odoo-ci/SKILL.md` (the `unlabelled` sentence under "Reading results")
- Modify: `docs/backlog.md` (remove the item that starts "Failures a `basecheck` cannot rerun")
- Test: `tests/test_scheduler.py`

**Interfaces:**
- Consumes: `label_against(..., rerun_only=True)` (Task 3).

- [ ] **Step 1: Write the failing test**

Add to `tests/test_scheduler.py`, after `test_basecheck_labels_its_source_run`:

```python
def test_basecheck_leaves_failures_it_cannot_rerun_for_the_baseline(env):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_a"])
    store.add_result(source, {"test_id": "stderr", "module": None, "klass": None, "method": None,
                              "status": "error", "message": "RuntimeError: boom", "fingerprint": "f1"})
    check = finished(store, pid, "basecheck", fails=["test_a"], from_run=source)

    scheduler.after_run(check)

    assert {r["test_id"]: r["label"] for r in store.results(source, ["fail", "error"])} == \
        {"odoo.addons.m.tests.t.C.test_a": "baseline", "stderr": None}
    warning = store.get_run(source)["warnings"][0]
    assert "could not be rerun on the base branch" in warning and "stay unlabelled" not in warning
    assert store.runs_awaiting_labels(pid, SNAP, "b1") == [source]
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run --extra dev python -m pytest -q tests/test_scheduler.py`
Expected: FAIL in `test_basecheck_leaves_failures_it_cannot_rerun_for_the_baseline`: `stderr` is labelled `new`.

- [ ] **Step 3: Write the implementation**

In `src/odoo_ci/daemon/scheduler.py`, in `_label_from_check`, replace the last line

```python
        label_against(self.store, source, self.store.failing_keys(check["id"]))
```

with

```python
        label_against(self.store, source, self.store.failing_keys(check["id"]), rerun_only=True)
        left = len(self.store.results(source, ["fail", "error"], label="unlabelled"))
        if left:
            self.store.add_warning(source, f"{left} failure{'' if left == 1 else 's'} could not be rerun "
                                           "on the base branch (no module, e.g. `install` or `stderr`); "
                                           "the next baseline for this run's sources labels them")
```

In `docs/cli-json.md`, change

```markdown
  `unlabelled`: no baseline yet; a `basecheck` run is labelling them.
```

to

```markdown
  `unlabelled`: no baseline yet; a `basecheck` run is labelling them. Results a basecheck cannot
  rerun (no `module`: `install`, `stderr`) wait for the next baseline.
```

In `skill/odoo-ci/SKILL.md`, in "## Reading results", the labels bullet ends one line with `` `unlabelled` = ``, and the next line starts with `  no baseline yet; wait a few minutes`. On that next line, replace `no baseline yet;` with `no baseline yet (results without a module, ``install`` or ``stderr``, wait for a full baseline);` (single backticks around `install` and `stderr` in the file). Keep the rest of the sentence as it is.

In `docs/backlog.md`, delete the line that starts `- Failures a \`basecheck\` cannot rerun (results without a module`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q tests/test_scheduler.py tests/test_docs.py tests/test_ui.py`, then `uv run --extra dev python -m pytest -q`.
Expected: PASS for both.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/daemon/scheduler.py docs/cli-json.md skill/odoo-ci/SKILL.md docs/backlog.md \
        tests/test_scheduler.py
git commit -m "A basecheck leaves failures it cannot rerun to the next baseline

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Tracebacks printed outside logging are failures

**Files:**
- Modify: `src/odoo_ci/worker.py` (add `stray_tracebacks`)
- Modify: `src/odoo_ci/runner.py` (add `stray_traceback_results`; call it in `_prepare`, `_run_tests.work`, `_at_install_part`)
- Modify: `src/odoo_ci/ui.py` (`kind_text`)
- Modify: `tests/fixtures/addons/odooci_fixture/tests/test_fixture.py` (a tagged class whose thread dies)
- Modify: `docs/cli-json.md`, `docs/guide.md`, `skill/odoo-ci/SKILL.md`
- Test: `tests/test_worker.py`, `tests/test_runner_results.py`, `tests/test_ui.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: `fingerprint.fingerprint`, `fingerprint.last_line` (Task 2). The `fingerprint` result column (Task 3).
- Produces:
  - `worker.stray_tracebacks(path: Path) -> list[str]`: one string per traceback block, with chained ones joined.
  - `runner.stray_traceback_results(out: Path, worker: int | None) -> list[dict]`: result dicts ready for `Store.add_result`.

- [ ] **Step 1: Write the failing unit tests**

In `tests/test_worker.py`, change the import line to

```python
from odoo_ci.worker import install_command, run_odoo, stray_tracebacks, tail_lines
```

and add at the end:

```python
STRAY = """Starting Odoo
Exception in thread Thread-1 (_boom):
Traceback (most recent call last):
  File "/usr/lib/python3.12/threading.py", line 1075, in _bootstrap_inner
    self.run()
    ^^^^^^^^^^
RuntimeError: first
some other output
Traceback (most recent call last):
  File "/a.py", line 1, in f
KeyError: 'x'

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "/a.py", line 3, in f
ValueError: second
done
"""


def test_stray_tracebacks_are_found_with_chained_ones_kept_together(tmp_path):
    out = tmp_path / "worker-0.out"
    out.write_text(STRAY)

    blocks = stray_tracebacks(out)

    assert [b.splitlines()[-1] for b in blocks] == ["RuntimeError: first", "ValueError: second"]
    assert blocks[1].startswith("Traceback (most recent call last):") and "KeyError: 'x'" in blocks[1]
    assert stray_tracebacks(tmp_path / "missing.out") == []
```

In `tests/test_runner_results.py`, change the runner import to `from odoo_ci.runner import log_error_result, stray_traceback_results` and add:

```python
def test_stray_tracebacks_become_one_error_per_distinct_traceback(tmp_path):
    out = tmp_path / "worker-1.out"
    tb = 'Traceback (most recent call last):\n  File "/x/{n}.py", line {n}, in f\nRuntimeError: boom\n'
    out.write_text(tb.format(n=1) + tb.format(n=2)
                   + 'Traceback (most recent call last):\n  File "/y.py", line 1, in g\nKeyError: k\n')

    got = stray_traceback_results(out, 1)

    assert [(r["test_id"], r["status"], r["message"], r["worker"]) for r in got] == [
        ("stderr", "error", "RuntimeError: boom (printed 2 times)", 1),
        ("stderr", "error", "KeyError: k", 1)]
    assert got[0]["module"] is None and got[0]["logfile"] == str(out)
    assert got[0]["fingerprint"] != got[1]["fingerprint"]
    assert stray_traceback_results(tmp_path / "missing.out", 0) == []
```

In `tests/test_ui.py`, at the end of `test_test_names_say_what_failed`, add:

```python
    stray = {"id": 3, "test_id": "stderr", "module": None, "klass": None, "method": None}
    assert ui.test_name(stray) == "stderr"
    assert ui.kind_text(stray) == "traceback printed outside logging: runbot fails on it"
```

- [ ] **Step 2: Run the unit tests to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_worker.py tests/test_runner_results.py tests/test_ui.py`
Expected: FAIL.
- `tests/test_worker.py` and `tests/test_runner_results.py` fail to import (`ImportError: cannot import name 'stray_tracebacks'` / `'stray_traceback_results'`).
- `test_test_names_say_what_failed` fails on the `kind_text` assertion (`'' == 'traceback printed …'`).

- [ ] **Step 3: Write the implementation**

In `src/odoo_ci/worker.py`, add after `tail_lines`:

```python
TRACEBACK = "Traceback (most recent call last):"
CHAINED = ("During handling of the above exception, another exception occurred:",
           "The above exception was the direct cause of the following exception:")


def stray_tracebacks(path: Path) -> list[str]:
    """Traceback blocks in an Odoo process's stdout/stderr file. Odoo logs to --logfile, so these
    were printed without logging (a dying thread, an exception in __del__); runbot fails a build
    on any traceback in its output. A block runs from `Traceback (most recent call last):` over
    the indented lines to the exception line; chained tracebacks stay in one block."""
    try:
        lines = path.read_text(errors="replace").splitlines()
    except FileNotFoundError:
        return []
    blocks: list[str] = []
    i = 0
    while i < len(lines):
        if lines[i].strip() != TRACEBACK:
            i += 1
            continue
        start = i
        while True:
            i += 1
            while i < len(lines) and lines[i].startswith((" ", "\t")):
                i += 1
            end = min(i + 1, len(lines))  # include the exception line
            j = end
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
        i = end
    return blocks
```

In `src/odoo_ci/runner.py`:
- Change the fingerprint import to `from .fingerprint import fingerprint, last_line`.
- Change the worker import to `from .worker import install_command, missing_test_deps, run_odoo, stray_tracebacks, tail_lines`.
- Add after `log_error_result`:

```python
def stray_traceback_results(out: Path, worker: int | None) -> list[dict]:
    """Tracebacks Odoo printed without logging them (see worker.stray_tracebacks): one `stderr`
    error per distinct fingerprint, saying how many times it was printed."""
    found: dict[str, dict] = {}
    counts: dict[str, int] = {}
    for block in stray_tracebacks(out):
        exception = last_line(block)
        fp = fingerprint(exception, block)
        counts[fp] = counts.get(fp, 0) + 1
        found.setdefault(fp, {"test_id": "stderr", "module": None, "klass": None, "method": None,
                              "status": "error", "duration": None, "message": exception,
                              "traceback": block, "log_tail": None, "worker": worker,
                              "logfile": str(out), "fingerprint": fp})
    for fp, result in found.items():
        if counts[fp] > 1:
            result["message"] += f" (printed {counts[fp]} times)"
    return list(found.values())
```

Then wire it in three places.

1. In `_prepare`, after the loop

```python
        for event in errors:
            self.store.add_result(run_id, log_error_result(event, None, log))
```

add

```python
        for stray in stray_traceback_results(rdir / "prepare.out", None):
            self.store.add_result(run_id, stray)
```

2. In `_run_tests`, inside `work`, after

```python
            if result.cancelled:
                return
```

add

```python
            for stray in stray_traceback_results(rdir / f"worker-{i}.out", i):
                self.store.add_result(run_id, stray)
```

3. In `_at_install_part`, after its `if result.cancelled:` / `return`, add

```python
        for stray in stray_traceback_results(rdir / "at_install.out", worker):
            self.store.add_result(run_id, stray)
```

In `src/odoo_ci/ui.py`, in `kind_text`, add before the final `return ""`:

```python
    if r["test_id"] == "stderr":
        return "traceback printed outside logging: runbot fails on it"
```

- [ ] **Step 4: Run the unit tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q tests/test_worker.py tests/test_runner_results.py tests/test_ui.py`, then `uv run --extra dev python -m pytest -q`.
Expected: PASS for both.

- [ ] **Step 5: Write the failing real-Odoo test**

In `tests/fixtures/addons/odooci_fixture/tests/test_fixture.py`, add `import threading` after `import logging`, and add after `TestFixtureSlow`:

```python
@tagged("-standard", "odooci_stray", "post_install", "-at_install")
class TestFixtureStrayTraceback(TransactionCase):
    """Only runs when asked for with --test-tags odooci_stray: a thread dies with an uncaught
    exception, which Python prints to stderr without logging it. Runbot fails on that."""

    def test_thread_dies(self):
        thread = threading.Thread(target=self._boom)
        thread.start()
        thread.join()

    @staticmethod
    def _boom():
        raise RuntimeError("deliberate stray traceback")
```

In `tests/test_runner_odoo.py`, add after `test_cancel_marks_the_run_cancelled_and_drops_its_databases`:

```python
def test_a_traceback_printed_outside_logging_fails_the_run_like_runbot(stack):
    run = start(stack, "tags", tags="odooci_stray")

    stray = [r for r in stack.store.results(run["id"]) if r["test_id"] == "stderr"]
    assert run["status"] == "failed", run["error"]
    assert [(r["status"], r["message"]) for r in stray] == \
        [("error", "RuntimeError: deliberate stray traceback")]
    assert stray[0]["fingerprint"]
    assert outcomes(stack, run["id"]) == {("TestFixtureStrayTraceback", "test_thread_dies"): "pass"}
```

To watch it fail for the right reason, temporarily comment out the worker wiring added in Step 3 (item 2, the two lines in `work`). Then run only this test:

```bash
ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 \
  ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q \
  tests/test_runner_odoo.py -k stray
```

Expected: FAIL with `run["status"] == "passed"` and no `stderr` result. (The first run builds the fixture template: a few minutes.)

- [ ] **Step 6: Restore the wiring and run the real-Odoo test**

Uncomment the two lines in `work`. Run the same command.
Expected: PASS.

- [ ] **Step 7: Update the docs**

In `docs/cli-json.md`, in "## Results", after the `test_id` bullet's `log:<logger>` sentence, add:

```markdown
  `stderr`: a traceback Odoo printed without logging it (a dying thread, an exception in
  `__del__`); runbot fails on these. `message` is the exception line, with "(printed N times)"
  when it repeated; `logfile` is the worker's stdout/stderr file; no `module`, `klass` or `method`.
```

In `docs/guide.md`, after the **`log:` results** bullet, add:

```markdown
- **`stderr` results** are tracebacks Odoo printed without logging them, e.g. a thread that died.
  Runbot fails on them too. They name no test: `odoo-ci failure <id>` shows the traceback and the
  worker output file.
```

In `skill/odoo-ci/SKILL.md`, after the bullet about `log:` results, add:

```markdown
- A `test_id` `stderr` is a traceback Odoo printed without logging it (a dying thread). Runbot
  fails on these too. It names no test; read its `traceback`.
```

Run: `uv run --extra dev python -m pytest -q tests/test_docs.py`
Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add src/odoo_ci/worker.py src/odoo_ci/runner.py src/odoo_ci/ui.py \
        tests/test_worker.py tests/test_runner_results.py tests/test_ui.py tests/test_runner_odoo.py \
        tests/fixtures/addons/odooci_fixture/tests/test_fixture.py \
        docs/cli-json.md docs/guide.md skill/odoo-ci/SKILL.md
git commit -m "Tracebacks printed outside logging are failures, like on runbot

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Full verification and backlog

**Files:**
- Modify: `docs/backlog.md`

- [ ] **Step 1: Run the full real-Odoo suite**

```bash
ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 \
  ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q > "$TMPDIR/real-odoo.txt" 2>&1; tail -3 "$TMPDIR/real-odoo.txt"
```

Run it in the background (about 17 minutes). Expected: no failures. The skip count drops to the
tests that need another Odoo version.

- [ ] **Step 2: Update the backlog**

In `docs/backlog.md`, section "From the runbot source (2026-10-13)":
- Delete the items **Raw tracebacks fail runbot builds.**, **Baseline key ignores the error message.** and **`ODOO_RUNBOT=1`.**
- Add these three items in their place:

```markdown
- **Attribute stray tracebacks to a test.** `stderr` results name no test. `bootstrap.py` could
  wrap `threading.excepthook` and `sys.unraisablehook` to emit them as `log_error` events with the
  running test (and stop printing them, so the `*.out` scan does not count them twice).
- **Stray tracebacks during template builds** are not checked (`templates.py`); runbot's install
  build would fail on them.
- **"Baseline, different error" for test failures.** Test failures still match the base branch on
  test identity alone: a test that fails on base with one error and in the branch with another is
  `baseline`. Compare fingerprints of the assertion message too and add a label for it.
```

- [ ] **Step 3: Commit**

```bash
git add docs/backlog.md
git commit -m "Backlog: runbot error parity done; follow-ups

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
