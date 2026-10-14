# Handoff — 2026-10-14: runbot parity follow-ups done; next: at_install tests on a fresh database

## State
- **Branch `runbot-parity-follow-ups`** (from `main`, not pushed). Plan
  `docs/superpowers/plans/2026-10-14-runbot-parity-follow-ups.md`, executed in full, plus one addition:
  - Tracebacks logged **below WARNING** are `log:` failures (Odoo names its level 25 `INFO` too). WARNING ones
    are not: on runbot a WARNING row in its log database turns the build `warn`, and `_check_error`
    then skips the traceback check (runbot `916c1724`). Records Odoo lowered while retrying a test
    (`_ERROR`) are ignored. A failed template build names its first ERROR (`templates.install_error`).
  - Results have a `level` column; `odoo-ci failure` explains INFO tracebacks; `level` is in the JSON
    result detail.
  - `stderr` results keep the line before `Traceback` ("Exception in thread …") in `traceback`,
    keep chains together past multi-line messages (psycopg2 `DETAIL:`), and `odoo-ci failure` names
    the output file.
  - Fingerprints strip directories only from filesystem paths that start a token and begin with a
    filesystem root; routes and relative paths keep theirs; `/web/assets/<id>/` ids are cleaned.
  - Added (user's bug report): timestamps → `<ts>`, dates → `<date>` in fingerprints.
  - Stored fingerprints are recomputed every time the store opens (`Store.refresh_fingerprints`),
    so a cleaner change heals old baselines at the next daemon start.
  - Runs record `results_version` (`store.RESULTS_VERSION`, now 2). `find_baseline` reuses only
    baselines of the current version: older ones lack the INFO-traceback results, so after the
    upgrade the first run per project gets a basecheck and a new background baseline. Bump it
    whenever runs start reporting errors older runs did not.
  - Final review (fresh reviewer, whole branch): two fixes (stale baselines; a template build
    crash on an empty log message), deferred minors listed below.
- Tests: unit 317 passed, 23 skipped. Real-Odoo suite (18.0): 337 passed in 23 min (before the
  date cleaner and the two review fixes, which are unit-tested).
- Deferred minors from the review:
  - a multi-line exception message's continuation line can become the next stray block's header
    when two tracebacks are printed back to back (display only);
  - `FILESYSTEM_ROOTS` is fixed: sources under `/workspaces`, `/app`, `/code` would keep their
    directories (derive roots from the configured paths);
  - the `install` result takes `errors[-1]` traceback, which may be an INFO traceback;
  - `_logger.info(..., exc_info=<unraised exception>)` is reported, though no `Traceback` line is
    printed.

## Next (ranked)
1. **at_install tests on a fresh database** (backlog "From the runbot source", first item; user
   approved the approach: prepare runs no tests; a fresh `-i <modules>` part runs the selected
   at_install tests beside the workers; tags mode splits the same way). Write a plan, get it
   reviewed, then execute. Evidence: `~/.local/share/odoo-ci/runs/{39,40,41}` (read-only).
2. **WARNING lines reported new/baseline.** Agree a short design first (volume, where they show,
   a JSON name that doesn't clash with the run's `warnings`). Note the runbot `warn` behaviour above.
3. **Venv check** against `requirements.txt` (backlog "Setup and configuration").
4. **Refresh the excluded-tests list** from a recent psxrunbot build (needs the sandbox off).
5. **Result reuse for identical inputs.**

## Lessons (new this session)
- **A process started with `nohup … &` inside a sandboxed Bash call dies with that call**, and
  `pgrep` there only sees the sandbox's own processes (it even matches its own command line). Run
  long suites as a harness background task (`run_in_background`) and wait for its notification.
- **`--log-level=test` equals `info`** in Odoo 16–19 (`PSEUDOCONFIG_MAPPER` has no `test` key).
- **Read the runbot checker end to end, not just the regex.** The backlog said WARNING tracebacks fail
  builds; the early `return 'warn'` in `_check_error` and `ir_logging.create` say otherwise.
- **The user's store and run logs** (`~/.local/share/odoo-ci/`) are the best evidence for a bug
  report: read them with `sqlite3 "file:…?mode=ro"`; never write there.
- Still true: `uv run --extra dev python -m pytest`; stage files explicitly; never write in
  `~/Dev/custom` or `~/odoo-dev`; the user's daemon shares PostgreSQL (its run ids differ from the
  suite's 1–23).

## Prompt for the next agent

```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci: write a plan for running at_install tests on a
fresh database outside full mode (handoff docs/handoff/2026-10-14-parity-follow-ups-done.md, "Next"
item 1; backlog "From the runbot source", first item). Read CLAUDE.md, the handoff, and the
runner (`runner._prepare`, `_run_tests`, `at_install_roots`, `testspec.worker_tags`) first. Use
superpowers:writing-plans with a "Design decisions" section, give me the path and wait for my
review before executing.
```
