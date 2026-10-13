# Handoff — 2026-10-13: runbot source read, nested submodules fixed, runbot error parity planned

## State
- **Merged on `main` (not pushed; `main` is 7 commits ahead of `origin/main`):**
  - **Findings from the runbot source.** The user cloned `odoo/runbot` to `~/Dev/.other/runbot` (branch 19.0, `1fc0440c`), and it was read against odoo-ci. Every finding is in `docs/backlog.md`, sections "From the runbot source (2026-10-13)" and "Submodules"; each item says where in the runbot code its evidence is.
  - **The nested-submodule fix** (plan `docs/superpowers/plans/2026-10-13-nested-submodules.md`, executed). Module containers are now found up to 3 levels below the repo root, e.g. `odoo-ps/psae-internal`, which 12 local client repos use. This affects the "runbot will fail to install" check, `submodules = true`, and changed file → module mapping. The final review's fixes are in too: unreadable folders and symlinks are skipped, and a moved pointer covers modules in the submodule's sub-folders. Unit suite: 287 passed, 20 skipped. The real-Odoo suite was not run for it (no runner code changed).
- **Planned, not executed:** `docs/superpowers/plans/2026-10-13-runbot-error-parity.md` (6 tasks):
  1. `ODOO_RUNBOT=1` in Odoo's environment;
  2. error fingerprints (`fingerprint.py`);
  3. labelling log errors by fingerprint (new `results.fingerprint` column);
  4. a basecheck leaves results it cannot rerun to the next baseline;
  5. tracebacks printed outside logging become `stderr` failures;
  6. real-Odoo verification and the backlog.

  The plan's "Design decisions" section holds the choices made while planning. **The user has not reviewed the plan yet.**
- **The submodule problem on runbot itself is not solved.** psxrunbot exports each repo with `git archive` and never mounts submodules. 26 of the 56 local client repos with submodules depend on a submodule-only module. The real fix is psxrunbot configuration (add `odoo-ps/psae-internal` as a trigger dependency with module filter `-*`) and needs its admins. One real psxrunbot build should still confirm those repos actually fail (arco-turnkey or woods). Details: backlog, "Submodules".

## Next
1. Give the user the plan path and ask whether it captures what they want, the "Design decisions" in particular (what a fingerprint covers, `stderr` results naming no test, the contract additions).
2. Execute it. Recommended: **native** (`superpowers:executing-plans`). Tasks 3–5 build on each other's interfaces, and a fresh reviewer on the whole branch at the end is enough. The user chose native for the previous plan.
3. Then the next candidates from the backlog, each its own plan:
   - **WARNING lines reported new/baseline.** This needs a short design with the user first: hundreds of repeated warnings per run, where they show in the summary, and a JSON contract name that doesn't clash with the run's existing `warnings`.
   - **Venv check against Odoo's and the client's `requirements.txt`.**
   - **Refreshing the excluded-tests list from a recent psxrunbot build.**
   - **Result reuse for identical inputs.**

## Lessons (new this session)
- **The repo moved** from `~/Dev/odoo-ci` to `~/Dev/.other/odoo-ci`, and the test data to `~/Dev/.other/odoo-ci-testdata` (also `-16.0`, `-17.0`, `-19.0`). `CLAUDE.md` still shows the old paths, in the real-Odoo test command and the user's `uv tool install` command. Ask the user before changing `CLAUDE.md`.
- **The `.venv` was created at the old path**, so its script shebangs are broken: `uv run pytest` fails with "Failed to spawn: pytest". Use `uv run --extra dev python -m pytest`. Plain `uv run` also re-syncs without the dev extra and removes pytest.
- **Inside the sandbox, git cannot write `.git/config`.** `git branch -d` deletes the branch but prints "could not lock config file". Harmless.
- **Ruff reports 52 problems that already exist on `main`.** Compare against `main` before calling any of them new.
- **`cd` in a shell command moves the session's working directory.** Use absolute paths; never write in `~/Dev/custom` or `~/odoo-dev`. Read-only checks on real client repos are fine and useful: `module_containers` etc. via `uv run --extra dev python -c …`.
- The earlier handoffs' lessons still hold: real-Odoo tests take about 17 minutes, so run them in the background; GitHub is blocked in the sandbox; stage files explicitly.

## Useful paths
| Path | What |
|---|---|
| `~/Dev/.other/runbot` | odoo/runbot clone (read-only reference). Key files: `runbot/models/build_config.py`, `build.py`, `build_error.py`, `runbot/documentation/dynamic_config.md`. |
| `~/Dev/.other/claude-session-recovery/runbot-logs/` | real psxrunbot build logs (Step 0) |
| `~/Dev/.other/odoo-ci-testdata` | `ODOOCI_TEST_DATA` for the real-Odoo tests (18.0) |
| `~/Dev/.other/odoo-ci-phase3/` | the scratch config and client clones from earlier phases |

## Prompt for the next agent

```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci: execute the plan
docs/superpowers/plans/2026-10-13-runbot-error-parity.md (runbot error parity: ODOO_RUNBOT=1,
error fingerprints for labelling, a basecheck leaving what it cannot rerun to the baseline, and
tracebacks printed outside logging as `stderr` failures).

Read first, in this order:
1. CLAUDE.md. Its real-Odoo test command and install path still name the old location
   ~/Dev/odoo-ci; the repo is now ~/Dev/.other/odoo-ci and the test data is
   ~/Dev/.other/odoo-ci-testdata.
2. docs/handoff/2026-10-13-runbot-parity-start.md: state, lessons, paths.
3. The plan, including its "Design decisions" and "Review Focus" sections.
4. docs/backlog.md, sections "From the runbot source (2026-10-13)" and "Selection and labels":
   the plan's requirements.

Before writing code: give me the plan path and ask whether the plan, especially its "Design
decisions", captures what I want. Wait for my answer. Then use superpowers:executing-plans
(native execution) on a branch `runbot-error-parity` cut from main, with one fresh reviewer for
the whole branch at the end.

Rules that bit last time:
- Run tests with `uv run --extra dev python -m pytest -q`. The .venv's script shebangs point at
  the old path, and plain `uv run` drops the dev extra.
- The real-Odoo tests (Task 5 Step 5 onwards, Task 6) take about 17 minutes in full: run them in
  the background and wait for completion; never claim they pass without reading their output.
- Never write in ~/Dev/custom or ~/odoo-dev. Stage files explicitly. Don't push unless I ask.
- Every commit message ends with:
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```
