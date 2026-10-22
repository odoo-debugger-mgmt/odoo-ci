# "Baseline, Different Error" (`changed` label) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a test that fails on the base branch with one error and in the run with another gets a new label,
`changed`, instead of `baseline`. The base branch's error is kept on the result, so the developer can compare them.

**Architecture:** every failing result gets a fingerprint, computed by the same `fingerprint.result_fingerprint`
as `log:` errors. `Store.add_result` fills it in, and `Store.refresh_fingerprints` back-fills old rows on startup.
`scheduler.label_against` compares fingerprints for each test identity and stores the base message on `changed`
results. The CLI, UI, JSON contract and agent skill learn the new label. Exit codes and run `status` do not change.

**Tech Stack:** Python 3.12, SQLite, Typer/Rich, pytest, `uv`.

**Spec:** the design agreed in chat on 2026-10-22, recorded below. Background: `docs/backlog.md` "Labels and baselines"
("Baseline, different error"), `docs/measurements/runbot-coverage.md` gap 5. Runbot keys errors by (fingerprint,
canonical tag): `~/Dev/.other/runbot/runbot/models/build_error.py:813-829`.

## Design decisions (agreed with the user on 2026-10-22)

- **Label name: `changed`.** A test that fails on the base branch with another error. It has its own count: it is
  neither "yours" nor "not yours". The verdict reads e.g. `1 yours, 2 changed, 3 not yours`.
- **Matching:**
  - same identity `(test_id, klass, method)` and the same fingerprint as one of the base's failures → `baseline`;
  - identity failing on base, no fingerprint matches → `changed`;
  - identity not failing on base → `new`.

  This applies to test failures and `install` results. `log:` and `stderr` results already match on fingerprint
  and keep their behaviour: a different fingerprint for the same `log:` identity is now `changed` instead of `new`.
  See "Calls made while planning" below.
- **The base's message is stored on `changed` results** in a new `base_message` column. `odoo-ci failure N` shows
  it, and `--json` gets a nullable `base_message` field.
- **No change** to exit codes, run `status`, warning labels, the cleaners, or `RESULTS_VERSION`. The back-fill keeps
  existing baselines usable.
- Evidence (the user's store, 2026-10-22): 29 of the 91 test failures labelled `baseline` fail with another error
  on base. Examples: run 29's `hr_attendance` tests fail on base with `NameError: name 'date' is not defined` and in
  the branch with assertion errors; run 82's `stock_reserve` fails on base with `'detailed_type' was not found` and
  in the branch with `NotNullViolation`.

Calls made while planning (not discussed with the user; flag them in the handoff):
- **The fingerprint is set in `Store.add_result`** for `fail`/`error` results whose dict has no `fingerprint` key,
  not at each runner call site. There are four of those (tests, two `install` results, "the at_install part stopped
  during this test"). A dict that carries `"fingerprint": None` explicitly keeps NULL, as legacy-data tests need.
- **The fingerprint of a test failure** is `result_fingerprint(test_id, message, traceback)`. Its default branch is
  `fingerprint(message, traceback)`: the cleaned message plus the cleaned last traceback line. A test with several
  failures (subtests) has a concatenated traceback and the last failure's message; that is accepted.
- **Back-fill:** `refresh_fingerprints` also computes the fingerprint of `fail`/`error` rows that have none. Labels
  already set are not recomputed.
- **`log:` results with the same identity and another fingerprint become `changed`.** Before, they were `new`.
  Identity there means logger plus running test, so it is the same rule. Without this, a regression in a known
  ERROR line would still read `new`, which is louder and also acceptable. Choosing `changed` keeps one rule.
  `stderr` has no klass/method, so its identity is `("stderr", None, None)`. A new stray traceback in a run whose
  base printed another one becomes `changed` too.
- **Which base message is stored** when the base failed several times for one identity: the message of the
  lowest-id failing base result.
- **`changed` sorts between `new` and `unlabelled`** in groups, the verdict and the run table. It is shown like
  `new` (up to `NEW_SHOWN` lines inline), in bold without red. `next_step` points at the first `changed` result
  when there is no `new` one.

## Global Constraints

- The JSON contract only grows: new label value `changed`, new field `base_message` (null unless `changed`).
  `fingerprint` is now also set for test and `install` results (the doc says `null for test results`: update it).
- `bootstrap.py` is untouched.
- TDD per step. Commit after each task with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files
  explicitly. Work on branch `baseline-changed` from `main`, in the main checkout.
- Unit suite: `uv run --extra dev python -m pytest -q` (run the whole suite after each task).

## Review Focus

1. **A test with several failures on base (subtests)**: the branch matches one of them → `baseline`, not `changed`.
   Task 2 test `test_any_matching_base_failure_of_a_test_makes_it_baseline`.
2. **The same error with other paths or line numbers** (base export vs working tree): same fingerprint → `baseline`.
   Task 2 test `test_the_same_error_from_other_paths_and_lines_is_baseline`.
3. **Old rows**: a base row without a fingerprint still matches on identity (`baseline`). A store reopened with old
   NULL rows back-fills them and keeps their labels. Task 1 `test_reopening_fills_in_fingerprints_of_old_failures`,
   Task 2 `test_a_base_failure_without_fingerprint_still_matches_on_identity`.
4. **A base failure with no message** (e.g. "the at_install part stopped"): `changed` with `base_message` None. The
   detail view must not print "on the base branch: None". Task 3 `test_a_changed_failure_without_base_message`.
5. **A run whose failures are all `changed`**: never "nothing of yours failed". The next step points at a `changed`
   failure. Task 3 `test_a_run_with_only_changed_failures`.

---

### Task 1: Store — fingerprints for every failure, `base_message`, base lookups

**Files:**
- Modify: `src/odoo_ci/store.py` (`SCHEMA` results table, `MIGRATIONS`, `RESULT_COLUMNS`, `LIST_COLUMNS`,
  `add_result`, `refresh_fingerprints`, `set_labels`, `failing_keys` docstring; new `failing_messages`)
- Test: `tests/test_store.py` (update the two `failing_keys` assertions that expect `None`, lines ~228 and ~343)

**Interfaces:**
- Produces:
  - `Store.add_result(run_id, result)`: a `fail`/`error` dict without a `"fingerprint"` key is stored with
    `result_fingerprint(test_id, message, traceback)`.
  - `Store.failing_messages(run_id: int) -> dict[tuple[str, str | None, str | None], str | None]`: identity →
    `message` of the lowest-id failing result.
  - `Store.set_labels(labels: dict[int, str], base_messages: dict[int, str | None] | None = None) -> None`: sets
    `label` and, for ids in `base_messages`, `base_message`.
  - The `results` rows (listing and detail) carry `base_message`.

- [ ] **Step 1: Write the failing tests** in `tests/test_store.py`:

```python
def test_failures_are_stored_with_a_fingerprint(store, tmp_path):
    _, run_id = new_run(store, tmp_path / "repo")
    rid = store.add_result(run_id, fail_result(message="AssertionError: 1 != 2", traceback="TB\nAssertionError: 1 != 2"))
    legacy = store.add_result(run_id, fail_result(fingerprint=None))
    passed = store.add_result(run_id, fail_result(status="pass", message=None, traceback=None))
    assert store.result(rid)["fingerprint"] == result_fingerprint("odoo.addons.m.tests.t.C.test_b",
                                                                  "AssertionError: 1 != 2", "TB\nAssertionError: 1 != 2")
    assert store.result(legacy)["fingerprint"] is None
    assert store.result(passed)["fingerprint"] is None

def test_reopening_fills_in_fingerprints_of_old_failures(tmp_path):
    path = tmp_path / "s.sqlite"
    store = Store(path)
    _, run_id = new_run(store, tmp_path / "repo")
    old = store.add_result(run_id, fail_result(fingerprint=None))
    store.set_labels({old: "baseline"})
    reopened = Store(path)
    row = reopened.result(old)
    assert row["fingerprint"] == result_fingerprint(row["test_id"], "boom", "TB") and row["label"] == "baseline"

def test_base_messages_and_changed_labels_are_stored(store, tmp_path):
    _, run_id = new_run(store, tmp_path / "repo")
    first = store.add_result(run_id, fail_result(message="first"))
    store.add_result(run_id, fail_result(message="second"))
    assert store.failing_messages(run_id) == {("odoo.addons.m.tests.t.C.test_b", "C", "test_b"): "first"}
    store.set_labels({first: "changed"}, {first: "NameError: x"})
    [listed, _] = store.results(run_id, ["fail"])
    assert listed["label"] == "changed" and listed["base_message"] == "NameError: x"
    assert store.result(first)["base_message"] == "NameError: x"
```

Also extend `test_old_databases_gain_the_fingerprint_column` (or add a sibling test) so that an old database gains
`base_message`. Update the two existing `failing_keys` assertions: the test failure's fingerprint is now
`result_fingerprint(...)`, not `None`. Import `result_fingerprint` from `odoo_ci.fingerprint`.

- [ ] **Step 2: Run them and watch them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_store.py`
Expected: the new tests fail (no fingerprint stored, no `failing_messages`, no `base_message` column).

- [ ] **Step 3: Implement**
  - Add `base_message TEXT` to the `results` table in `SCHEMA`, and `("results", "base_message", "TEXT")` to `MIGRATIONS`.
  - Add `"base_message"` to `RESULT_COLUMNS` and `LIST_COLUMNS`.
  - `add_result`: fill the fingerprint as described above. Leave `pass`, `skip` and `warn` alone; warn rows always
    bring their own fingerprint.
  - `refresh_fingerprints`: select rows `WHERE fingerprint IS NOT NULL OR status IN ('fail', 'error')`. Update the
    docstring: rows without one are now only non-failing ones.
  - `set_labels` with the optional `base_messages`; `failing_messages` as in Interfaces.
  - `failing_keys`' docstring: the fingerprint is set for every failure (NULL only for rows added with an explicit None).

- [ ] **Step 4: Run the tests and the whole suite**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass. Fix any other test that expected a NULL fingerprint on a failure; there should be none
outside `test_store.py`.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/store.py tests/test_store.py
git commit -m "Store: every failure gets a fingerprint; base_message column for changed results"
```

### Task 2: Labelling — `changed` when the base fails with another error

**Files:**
- Modify: `src/odoo_ci/daemon/scheduler.py` (`label_against` and its three callers)
- Test: `tests/test_scheduler.py`

**Interfaces:**
- Consumes: `Store.failing_keys`, `Store.failing_messages`, `Store.set_labels(labels, base_messages)` (Task 1).
- Produces: `label_against(store: Store, run_id: int, base_run_id: int, *, rerun_only: bool = False) -> None`.
  It reads the keys and messages of `base_run_id` itself. Callers pass `baseline["id"]` or `check["id"]` instead of
  `failing_keys(...)`.

- [ ] **Step 1: Write the failing tests** in `tests/test_scheduler.py`. Give the existing `finished()` helper a
  `messages: dict[str, str] | None = None` parameter (method name → message; add no `fingerprint` key, so
  `add_result` computes it):

```python
def test_a_test_failing_on_base_with_another_error_is_changed(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", fails=["test_a", "test_b"],
             messages={"test_a": "NameError: name 'date' is not defined", "test_b": "AssertionError: 1 != 2"})
    run = finished(store, pid, "fast", fails=["test_a", "test_b", "test_c"],
                   messages={"test_a": "AssertionError: -21.0 != 3", "test_b": "AssertionError: 1 != 2"})
    scheduler.after_run(run)
    assert labels(store, run) == {"test_a": "changed", "test_b": "baseline", "test_c": "new"}
    base = {r["method"]: r["base_message"] for r in store.results(run, ["fail"])}
    assert base == {"test_a": "NameError: name 'date' is not defined", "test_b": None, "test_c": None}

def test_any_matching_base_failure_of_a_test_makes_it_baseline(env):
    # two base rows for one identity (subtests reported apart, or two parts of a run)
    ...  # base: test_a with "e1" and "e2"; run: test_a with "e2" -> "baseline"

def test_the_same_error_from_other_paths_and_lines_is_baseline(env):
    ...  # base message 'File "/home/a/x.py", line 3: boom', run 'File "/tmp/b/x.py", line 9: boom' -> "baseline"

def test_a_base_failure_without_fingerprint_still_matches_on_identity(env):
    ...  # base row added with fingerprint=None; run row with any message -> "baseline"

def test_a_basecheck_labels_changed_too(env):
    ...  # fast run fails test_a with "new error"; basecheck(from_run=run) fails test_a with "old error";
         # scheduler.after_run(check) -> run's test_a is "changed", base_message "old error"
```

In `test_log_errors_match_the_baseline_only_with_the_same_fingerprint`, the expected label of `"other"` becomes
`"changed"`: same logger and test, another error. Rename it to `..._and_another_error_is_changed`.

- [ ] **Step 2: Run them and watch them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_scheduler.py`
Expected: FAIL. `label_against` has no `changed` label, and the callers pass keys, not run ids.

- [ ] **Step 3: Implement `label_against`**: for each unlabelled `fail`/`error` result of `run_id` (keeping the
  `rerun_only` skip):
  - `baseline` by the existing three-way test (exact key, base key with None, result without fingerprint and
    identity on base);
  - otherwise `changed` if the identity is among the base identities, with `base_messages[id] =
    failing_messages[identity]`;
  - otherwise `new`.

  Update the docstring and the three callers.

- [ ] **Step 4: Run the whole suite**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass (the daemon tests that label through the API included).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/daemon/scheduler.py tests/test_scheduler.py
git commit -m "Label a failure 'changed' when the base branch fails the same test with another error"
```

### Task 3: CLI, UI and docs for `changed`

**Files:**
- Modify: `src/odoo_ci/ui.py` (`yours_text`, `next_step`, `_label_groups`, `run_result`, `LABEL_GROUPS`,
  `LABEL_MEANING`, `render_failure`)
- Modify: `src/odoo_ci/cli.py` (`LABELS`, `--label` help and its error message, the `failures` examples if useful)
- Modify: `docs/cli-json.md`, `docs/guide.md` ("Labels"), `skill/odoo-ci/SKILL.md` (loop steps 3–5, "Reading results")
- Test: `tests/test_ui.py`, `tests/test_cli.py`, `tests/test_docs.py`

**Interfaces:**
- Consumes: results with `label == "changed"` and `base_message` (Tasks 1–2); `run["labels"]` may contain `"changed"`.

- [ ] **Step 1: Write the failing tests.** Exact copy:

```python
# tests/test_ui.py
FAIL_CHANGED = {**FAIL_NEW, "id": 348, "klass": "TestChanged", "message": "AssertionError: -21.0 != 3",
                "label": "changed", "base_message": "NameError: name 'date' is not defined"}

def test_a_run_with_changed_failures(...):
    lines = squash(render(ui.render_run, run(labels={"new": 1, "changed": 1, "baseline": 1}),
                          [FAIL_NEW, FAIL_CHANGED, FAIL_BASE], now=NOW))
    assert "(1 yours, 1 changed, 1 not yours)" in lines[0]
    assert "changed (fails on the base branch with another error) 1" in lines
    # FAIL_CHANGED's failure_line follows that header

def test_a_run_with_only_changed_failures(...):
    lines = squash(render(ui.render_run, run(labels={"changed": 2}), [FAIL_CHANGED], now=NOW))
    assert "(0 yours, 2 changed)" in lines[0]
    assert not any("nothing of yours failed" in line for line in lines)
    assert lines[-1] == "next: odoo-ci failure 348 (compare with the base branch's error)"

def test_failures_list_changed_after_yours(...):
    # render_failures with [FAIL_BASE, FAIL_CHANGED, FAIL_NEW]: group order yours (new), changed, not yours

def test_a_changed_failure_shows_the_base_error(...):
    out = render(ui.render_failure, FAIL_CHANGED-as-detail, root=None)
    assert "changed: fails on the base branch too, with another error (check whether this change caused it)" in out
    assert "on the base branch: NameError: name 'date' is not defined" in out

def test_a_changed_failure_without_base_message(...):
    out = render(ui.render_failure, {...FAIL_CHANGED, "base_message": None...}, root=None)
    assert "on the base branch:" not in out

# run_result: run(labels={"new": 1, "changed": 2, "baseline": 3}) -> "1 new · 2 changed · 3 baseline"

# tests/test_cli.py: `failures 8 --label changed` passes {"label": "changed"};
#   the error for --label mine reads "new, changed, baseline or unlabelled"
# tests/test_docs.py: cli-json.md mentions `changed` and `"base_message"`; SKILL.md mentions `--label changed`
```

Use the module's real fixtures and helpers (`render`, `squash`, `run`, `FAIL_NEW`, `FAIL_BASE`). The test bodies
sketched above follow the existing tests' shape.

- [ ] **Step 2: Run them and watch them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_ui.py tests/test_cli.py tests/test_docs.py`
Expected: FAIL on the new assertions only.

- [ ] **Step 3: Implement**
  - **UI copy:**
    - group title: `changed (fails on the base branch with another error)`;
    - `LABEL_MEANING["changed"]`: `changed: fails on the base branch too, with another error (check whether this change caused it)`;
    - detail line: `  on the base branch: <base_message>`, printed right after the meaning line and only when
      `base_message` is set;
    - verdict part: `N changed`;
    - next step: `odoo-ci failure <id> (compare with the base branch's error)`;
    - `_label_groups` shows `changed` like `new`, with a "… N more: odoo-ci failures R --label changed" overflow;
    - the "nothing of yours failed" line also requires no `changed`.
  - **CLI:** `LABELS = ("new", "changed", "baseline", "unlabelled")`; `--label` help `new, changed, baseline or
    unlabelled.`; the same text in the error.
  - **Docs:**
    - `cli-json.md`:
      - `labels`: add `changed` = fails on the base branch with another error;
      - `label` enum and `--label` filter;
      - `fingerprint`: now set for every failing result, `null` for others;
      - add `"base_message": null` to the example and a bullet: the base branch's message for a `changed`
        result, else null;
      - the result detail section, if it lists fields.
    - `guide.md` "Labels": one sentence on `changed` and the verdict example.
    - `SKILL.md`:
      - loop step 3: list `--label new` and `--label changed`;
      - step 4: repeat until no `new` failure, and every `changed` failure is fixed or explained;
      - step 5: report `changed` failures with both errors (`message` and `base_message`);
      - "Reading results": `changed` = the same test fails on the base branch with another error; this change may
        have caused it: compare `message` with `base_message` and treat it as yours unless the difference is
        unrelated.

- [ ] **Step 4: Run the whole suite**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/ui.py src/odoo_ci/cli.py docs/cli-json.md docs/guide.md skill/odoo-ci/SKILL.md \
        tests/test_ui.py tests/test_cli.py tests/test_docs.py
git commit -m "CLI and docs: the changed label, its own count and the base branch's error"
```

### Task 4: Check against real data, tick the roadmap, handoff

**Files:**
- Modify: `docs/backlog.md` (remove the "Baseline, different error" item; add any new finding),
  `docs/measurements/runbot-coverage.md` (gap 5: closed, with the date and the label), `docs/roadmap.md` (row 3 ✓)
- Create: `docs/handoff/2026-10-22-baseline-changed-done.md`

- [ ] **Step 1: Replay on a copy of the user's store** (read-only source, the copy in `$TMPDIR`):
  - `sqlite3 "file:$HOME/.local/share/odoo-ci/odoo-ci.sqlite?mode=ro" ".backup $TMPDIR/copy.sqlite"`;
  - open it with `Store` (back-fill);
  - in the copy, clear the labels of runs 29 and 82, then call `label_against` against the base run each was
    labelled from: the matching finished `baseline` (same project, snapshot and base commit), or else the
    `basecheck` whose `args.from_run` is the run.

  Expected: run 29's `hr_attendance` overtime tests and run 82's `stock_reserve` tests are `changed`, with the
  base's `NameError` / `'detailed_type' was not found` as `base_message`. Of the 91 test failures (not `log:` or
  `stderr`) labelled `baseline` today, 29 come out `changed` (the planning measurement used both reference kinds). Record the numbers in the handoff. Never write to the user's real store.
- [ ] **Step 2: Real-Odoo suite** (background task, ~20 min), with the 18.0 environment from `CLAUDE.md`.
  Expected: all pass. `test_runner_odoo.py` checks stray fingerprints only; any failure here is a real regression.
- [ ] **Step 3: Docs:** backlog, gap 5, roadmap row 3 as listed above.
- [ ] **Step 4: Final review** (fresh reviewer over `main..baseline-changed`), then fix or defer its findings.
- [ ] **Step 5: Handoff** in the format of `docs/handoff/2026-10-21-excluded-tests-done.md`: state, the calls
  made while planning (above), tests, replay numbers, next items (roadmap #4, #5–6), prompt for the next agent.
- [ ] **Step 6: Commit**

```bash
git add docs/backlog.md docs/measurements/runbot-coverage.md docs/roadmap.md docs/handoff/2026-10-22-baseline-changed-done.md
git commit -m "Roadmap row 3 done: changed label; handoff"
```
