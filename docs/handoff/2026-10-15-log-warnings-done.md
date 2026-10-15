# Handoff — 2026-10-15: WARNING lines predict runbot's yellow build

## State
- **Branch `log-warnings`** (from `main`, not pushed). Plan
  `docs/superpowers/plans/2026-10-15-log-warnings-predict-yellow.md`, executed in full.
  - `bootstrap.ErrorLogHandler` emits `log_warning` events for WARNING records (with or without a
    traceback); lowered `_WARNING` records are ignored, as runbot's regex does.
  - `runner.WarningCollector` (one per run, in memory) keeps one `warn` result per distinct warning
    (`log:<logger>` + fingerprint of the cleaned message) from prepare, the workers and the
    at_install part, with `occurrences`. `_run_tests` stores them once, after the processes end.
  - Store: `results.occurrences`, listings carry `level`/`occurrences`, run `log_warnings`
    (`{"new"|"baseline"|"unlabelled": n}`), `warning_keys`. `RESULTS_VERSION` is 3: older
    baselines are not reused for labels.
  - Scheduler: `label_warnings` matches a full baseline's `warn` rows by `(test_id, fingerprint)`,
    in any test. Warnings alone never queue a basecheck (it cannot reproduce them); runs with only
    unlabelled warnings wait for the background baseline.
  - CLI: the run summary says `runbot: yellow, …` (or `runbot: red (failures); without them
    yellow, …` when a test failure, ERROR line or install error turns runbot red anyway), lists up
    to 10 new warnings (`(logged N times)`) and, in a yellow build, notes failing tracebacks runbot
    would show only as yellow (`stderr`, logged below WARNING). `odoo-ci failure ID` explains a
    warning. The test count excludes `warn`.
  - Fingerprints: a `py.warnings` record is fingerprinted on its first line only (Odoo appends the
    stack that triggered it, which names a test), and `file.py:N:` line numbers are cleaned.
  - Fixture: `odooci_fixture_two` adds `odooci_noisy = fields.Char(odooci_unknown=True)`, a WARNING
    at every registry load.
- **Parity limits** (documented in `docs/guide.md`): a fast or module run sees only the warnings of
  what it runs; runbot colours its at_install and post_install builds separately, odoo-ci reports
  one run; environment-only warnings (missing wkhtmltopdf/Chrome) are labelled `baseline`.
- **Not collected:** template builds, runs that stop before their tests (prepare failed, nothing to
  run, cancelled), WARNING text printed outside logging.
- Tests: unit 352 passed, 25 skipped. Real-Odoo suite (18.0) on the final commit: 377 passed in
  14 min (348 before this branch).
- Final review (fresh reviewer, Opus 5.5; Fable needed usage credits): two fixes in one pass
  (py.warnings fingerprints; red, not yellow, when a failure turns runbot red). Deferred minors:
  - warnings whose text varies per run (`Killing chrome descendants-or-self of <pid>`,
    `A child process was found, terminating it: psutil.Process(pid=…, started=…)`) read `new`;
    seen in 2 of ~40 of the user's runs. No cap on distinct warnings per logger;
  - bootstrap cuts messages at 4,000 chars: a long py.warnings stack loses the client call site at
    its end (`log_tail` partly makes up for it);
  - `odoo-ci results N --status warn` (human view) does not show `occurrences`;
  - a run whose only results are warnings reads "0 passed" in the run table (was "no results").

## Next (ranked)
1. **Venv check** against `requirements.txt` (backlog "Setup and configuration").
2. **Refresh the excluded-tests list** from a recent psxrunbot build (needs the sandbox off).
3. **Result reuse for identical inputs.**
4. Deferred minors from 2026-10-15 (`docs/handoff/2026-10-15-at-install-fresh-db-done.md`) and
   2026-10-14 (`docs/handoff/2026-10-14-parity-follow-ups-done.md`) are still open.

## Lessons (new this session)
- Odoo logs `Field <model>.<field>: unknown parameter '<name>'` (logger `odoo.fields`) at every
  registry load: one WARNING per process. Handy for a fixture that must warn in every worker.
- `Store.add_result` silently drops keys that are not in `RESULT_COLUMNS`: a new result field
  needs the column, the migration and the tuple, or it vanishes without an error.
- Still true: `uv run --extra dev python -m pytest`; real-Odoo tests as harness background tasks;
  stage files explicitly; never write in `~/Dev/custom` or `~/odoo-dev`; the user's daemon shares
  PostgreSQL; run logs append across sessions.

## Prompt for the next agent

```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md and
docs/handoff/2026-10-15-log-warnings-done.md. Next: "Next" item 1 (venv check against
requirements.txt): propose a short design and wait for my answer before writing a plan with
superpowers:writing-plans.
```
