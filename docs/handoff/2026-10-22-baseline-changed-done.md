# Handoff — 2026-10-22: the `changed` label ("baseline, different error")

## State
- **Branch `baseline-changed`** (from `main`, not pushed). Plan
  `docs/superpowers/plans/2026-10-22-baseline-different-error.md`, executed in full (inline), plus one
  final-review fix commit. Roadmap row 3 is ticked; gap 5 is covered (`runbot-coverage.md`, Covered 31).
- **The rule:**
  - `scheduler.label_against(store, run_id, base_run_id, *, rerun_only)` labels a failure `baseline` when the
    base run has the same test with the same fingerprint;
  - it labels it `changed` when all of these hold:
    - the result names a test (`klass` is set);
    - that test fails on base;
    - none of its base errors is in this run.

    The base's message goes to the new `results.base_message` column.
  - Otherwise the failure is `new`.
- **Fingerprints for every failure:**
  - `Store.add_result` fills `fingerprint` for `fail`/`error` dicts without the key;
  - `Store.refresh_fingerprints` back-fills NULL failing rows when the store opens;
  - a dict with an explicit `"fingerprint": None` stays NULL. Only tests do that, to simulate old data.
  - `RESULTS_VERSION` is unchanged: old baselines stay usable.
- **UI/CLI:**
  - the verdict reads `1 yours, 2 changed, 3 not yours`;
  - a `changed` group sits between yours and not yours (in the summary and in `failures`);
  - `failure N` adds `on the base branch: <base_message>`;
  - for a run with only `changed` failures, the next step is `odoo-ci failure <id> (compare with the base branch's error)`;
  - `--label changed` works;
  - the run table shows `N changed`.
- **Docs:**
  - `cli-json.md`: the `changed` label, `base_message`, and `fingerprint` now set on every failure;
  - `guide.md` "Labels";
  - `SKILL.md`: loop steps 3–5 and "Reading results". `changed` is to be treated as yours unless the two errors
    are clearly unrelated.
- **Contract note:**
  - `new` on a `log:` result that names a test no longer covers "same logger and test, another error, and the
    base's error is gone". That case is now `changed`.
  - If the base's error is still there, the extra error stays `new`.
  - `stderr` results, errors logged outside a test and `install` results are never `changed`.
- **Replay on a copy of the user's store** (each run relabelled against one reference: the latest matching
  baseline, else its basecheck):
  - 38 of the 91 test failures labelled `baseline` become `changed`. Runs 29 (`hr_attendance` overtime:
    `NameError` on base, assertion errors in the branch) and 82 (`stock_reserve`: `'detailed_type' was not
    found` on base, `NotNullViolation` in the branch) are among them.
  - No `log:`/`stderr` result becomes `changed`. Before the review fix, 9 did, e.g. run 90:
    `log:odoo.modules.loading` "Module base: …" was shown against "Module stock_reserve: …".
  - The planning count was 29, because it matched against the union of baseline and basecheck.
- **Calls made while planning** (not discussed with the user):
  - the fingerprint is set in `Store.add_result`, not at the runner's four call sites;
  - a test failure's fingerprint is `result_fingerprint(test_id, message, traceback)`;
  - the back-fill fills missing fingerprints only. Labels already set are not recomputed;
  - the stored base message is that of the lowest-id base failure of the test;
  - `changed` sorts between `new` and `unlabelled` and is shown like `new` (in bold, not red).
  - The plan also said `log:`/`stderr` would become `changed`. The final review showed this is wrong for
    results that name no test, and it was fixed (below).
- **Calls made during execution** (ledger rulings):
  - `test_stored_fingerprints_follow_the_current_cleaners` now expects test failures to be back-filled;
  - three Review Focus tests already passed before the change. They pin existing `baseline` matching
    (subtests, other paths and lines, base rows with a NULL fingerprint);
  - the replay number is 38, not the plan's 29 (see above);
  - `test_log_errors_match_the_baseline_only_with_the_same_fingerprint` is back to `"other": "new"`.
- **Tests:**
  - unit: 453 passed, 28 skipped (433 before);
  - real-Odoo suite (18.0): 476 passed in 17 min, 0 skipped (run on b8df3ed, before the review fix; the fix touches only `label_against`, which no real-Odoo test exercises, and the unit suite after it is green);
  - new tests:
    - `test_failures_are_stored_with_a_fingerprint`, `test_reopening_fills_in_fingerprints_of_old_failures`,
      `test_base_messages_and_changed_labels_are_stored`;
    - `test_a_test_failing_on_base_with_another_error_is_changed`,
      `test_any_matching_base_failure_of_a_test_makes_it_baseline`,
      `test_the_same_error_from_other_paths_and_lines_is_baseline`,
      `test_a_base_failure_without_fingerprint_still_matches_on_identity`, `test_a_basecheck_labels_changed_too`,
      `test_errors_that_name_no_test_are_never_changed`,
      `test_another_error_next_to_the_base_one_in_the_same_test_is_new`,
      `test_a_log_error_in_a_test_whose_base_error_is_gone_is_changed`;
    - six UI tests (`test_a_run_with_changed_failures_counts_them_apart` and others), one CLI assertion, one docs test.
- **Final review** (fresh reviewer, Opus 5.5): 0 Critical, 1 Important, 5 Minor.
  - Fixed: `changed` was given to `stderr` results and errors logged outside a test. Their identity is one per
    logger, so a new error read `changed` with an unrelated `base_message`. Also fixed: an extra error next to
    the base's own one in the same test.
  - Deferred minors:
    - The next step for a run with only `changed` failures does not mention `rerun-failed`.
    - The `failures` examples in `cli.py` do not mention `changed`.
- **Fixed after the review, at the user's request:** `refresh_fingerprints` and `set_labels` committed row by row
  (`isolation_level=None`). They now run in one transaction (`Store._transaction`).
  - On a copy of the user's store on `/home`, the first open after the upgrade back-fills fingerprints. It took
    21.3 s before the fix (more than `client.ensure_running`'s 15 s wait) and takes 0.7 s now.
  - In `$TMPDIR` (in memory) both take under 1 s: time disk-bound things on `/home`.
  - Tests: `test_back_filling_fingerprints_is_one_transaction`, `test_labels_are_set_in_one_transaction`.
- **Known limit** (Covered 31): the cleaners keep record ids on purpose. An assertion naming a record id that
  differs between base and branch reads `changed`. The replay found none.

## Next (ranked)
The timeline is `docs/roadmap.md`. Next three:
1. **Template builds: stray tracebacks/warnings; "no network on runbot"** (roadmap #4, gap 9).
2. **`--full` from a template of the head tree** (roadmap #5–6, gap 3).
3. **Parity check** of one `--full` run against a real psxrunbot build (roadmap #7).

## Lessons (new this session)
- A result's "identity" `(test_id, klass, method)` names a test only when `klass` is set. `stderr` and `log:`
  errors outside a test share one identity per logger: never treat them as "the same test".
- Replays on the user's store: `sqlite3 "file:…?mode=ro" ".backup $TMPDIR/…"`, then open the copy with `Store`.
  The live store is never written. The numbers depend on which reference each run is labelled against: use one
  reference per run, as the daemon does.
- Still true:
  - `uv run --extra dev python -m pytest`;
  - real-Odoo tests as harness background tasks;
  - never write in `~/Dev/custom` or `~/odoo-dev`;
  - stage files explicitly.

## Prompt for the next agent

```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md and
docs/handoff/2026-10-22-baseline-changed-done.md. Next: "Next" item 1 (template builds: stray
tracebacks/warnings, "no network on runbot", roadmap #4). docs/roadmap.md has the timeline. Propose a
short design and wait for my answer before writing a plan with superpowers:writing-plans.
```
