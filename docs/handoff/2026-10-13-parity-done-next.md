# Handoff — 2026-10-13 (evening): runbot error parity and the install-scope fix merged; what's next

## State
- **Merged on `main` (local; not pushed):** branch `runbot-error-parity`.
  - Plan `docs/superpowers/plans/2026-10-13-runbot-error-parity.md`, executed in full:
    - Odoo runs with `ODOO_RUNBOT=1`.
    - Error fingerprints (`fingerprint.py`). Log errors are labelled by `(test_id, klass, method, fingerprint)`, and old NULL fingerprints still match.
    - A basecheck leaves the results it cannot rerun (`install`, `stderr`) to the next baseline.
    - Tracebacks printed outside logging become `stderr` failures.
  - Final review fix: fingerprints ignore worker HTTP ports and JS bundle `line:col`. Without that, browser errors on known-failing tours were labelled `new`.
  - **Install-scope fix (user request):** prepare now passes `-i` only the dependency closure of the client modules the template lacks (`scope.modules_to_install`). Odoo decides auto_install itself, as on runbot. Before, a repo whose base branch had no module installed every country `l10n_*` module (psae-al-umnia, ~300 modules versus 104). The old over-approximation is now `scope.scope_added`: an upper bound used for selection and prepare's at_install tags. After prepare, specs of modules Odoo did not install are dropped (`testspec.specs_without_modules`).
- Tests: unit suite 301 passed, 22 skipped. Real-Odoo suite (18.0, 21 min): 322 passed, 1 failed. The failure was the cleanup prefix collision with the user's daemon (`odooci_run_1` matched `odooci_run_19*`). It's now fixed: `run_databases` in `tests/test_runner_odoo.py` matches exact names. The five tests using it pass.
- New backlog items from this work, all in `docs/backlog.md`:
  - "From the runbot source": tracebacks on INFO/WARNING records; `stderr` polish; the path cleaner over-merging; labels after a basecheck; attributing stray tracebacks; template builds; "baseline, different error".

## Next (ranked)
1. **Runbot parity follow-ups.** One small plan, no design questions. Execute natively.
   - Tracebacks on INFO/WARNING records: `bootstrap.py` `ErrorLogHandler` also reports records below ERROR that carry `exc_info`. Runbot fails on any `Traceback` line.
   - `stderr` polish: file path in `odoo-ci failure`, keep the "Exception in thread …" line, chained tracebacks with multi-line messages.
   - Fingerprint path cleaner: strip only absolute paths that start a token.
2. **WARNING lines reported new/baseline.** Agree a short design with the user first:
   - hundreds of repeated warnings per run;
   - where they show in the summary;
   - a JSON name that doesn't clash with the run's `warnings`.

   Fingerprints now exist, so labelling them is cheap.
3. **Venv check** against Odoo's and the client's `requirements.txt`, once per venv (backlog "Setup and configuration").
4. **Refresh the excluded-tests list** from a recent psxrunbot build. GitHub is blocked in the sandbox; build pages need the sandbox off.
5. **Result reuse for identical inputs** (client tree hash + snapshot + specs).
- Still waiting on others: the psxrunbot submodule fix needs its admins (backlog "Submodules").

## Lessons (new this session)
- **Another odoo-ci may share the PostgreSQL** (the user's daemon, running real runs). Its `odooci_run_<n>*` databases collided twice with a test assertion that listed by prefix (now exact names). Check `pg_stat_activity` before suspecting the branch.
- **Run directories in `ODOOCI_TEST_DATA` are reused across test sessions.** Each session's store restarts run ids at 1, and Odoo appends to `--logfile`. A test that reads `runs/<id>/*.log` must clear that directory first (see `test_a_young_repo_installs_no_country_module_odoo_would_skip`).
- **The real-Odoo suite now takes about 20 minutes.** The young-repo test installs `hr_holidays` (about 40 modules): the cheapest trigger of a country-gated auto_install module in 18.0 is `hr_holidays`, which triggers `l10n_fr_hr_holidays` and `l10n_in_hr_holidays`.
- **Check a plan's `-k` filters against the test names.** `-k stray` matched nothing; the test is `…traceback_printed_outside_logging…`.
- Still true: use `uv run --extra dev python -m pytest`; `cd` in a command moves the session's directory; stage files explicitly; never write in `~/Dev/custom` or `~/odoo-dev`.

## Prompt for the next agent

```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci: write and execute a plan for the runbot
parity follow-ups (handoff docs/handoff/2026-10-13-parity-done-next.md, "Next" item 1):
tracebacks on INFO/WARNING log records fail runbot builds; `stderr` result polish; the
fingerprint path cleaner over-merging.

Read first, in this order:
1. CLAUDE.md (paths and test commands are current).
2. docs/handoff/2026-10-13-parity-done-next.md: state, ranked next steps, lessons.
3. docs/backlog.md, section "From the runbot source (2026-10-13)": the items above, with their
   evidence. Runbot's source is in ~/Dev/.other/runbot (read-only).

Use superpowers:writing-plans to write docs/superpowers/plans/<date>-runbot-parity-follow-ups.md
with a "Design decisions" section. Then give me the plan path and ask whether it captures what I
want; wait for my answer. Then execute it with superpowers:executing-plans (native) on a branch
cut from main, with one fresh reviewer for the whole branch at the end.

Rules that bit before:
- Run tests with `uv run --extra dev python -m pytest -q` (the .venv's shebangs point at the old
  path; plain `uv run` drops the dev extra).
- The real-Odoo suite takes about 20 minutes: run it in the background, wait for it, and read
  its output before claiming anything. My own odoo-ci daemon may use the same PostgreSQL.
- Never write in ~/Dev/custom or ~/odoo-dev. Stage files explicitly. Don't push unless I ask.
- Every commit message ends with:
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```
