# Handoff — 2026-10-21: venv check against requirements.txt

## State
- **Branch `venv-check`** (from `main`, not pushed). Plan
  `docs/superpowers/plans/2026-10-20-venv-check-against-requirements.md`, executed in full (inline),
  plus one final-review fix commit.
  - New `venvcheck.py`. `probe` makes one subprocess (stdlib only, about 80 ms) that lists the venv's
    marker environment and packages; the first install of a package wins, as for import. odoo-ci
    parses the requirement files with `packaging` (new dependency).
    - `compare_all` takes sources in runbot's install order (image packages, then each
      `requirements.txt`, the client's last): a later pin replaces an earlier one.
    - Markers are evaluated for the venv's own Python. Markers packaging cannot evaluate, and lines
      that are not requirements, are skipped.
  - Runs: `runner._execute` adds one warning (`venv_warning`) when the venv lacks or differs from
    what runbot installs: Odoo's (and enterprise's, if any) `requirements.txt` from the snapshot,
    the client tree's, and `websocket-client`, `phonenumbers`, `pdfminer.six` (16.0 also
    `setuptools<81`). It ends with the install command. It never raises; a probe failure is a
    warning too. No JSON change.
  - Doctor:
    - `<version> venv` reads each source's `requirements.txt` at its configured branch
      (`gitutil.show_file`, read-only);
    - new `<version> image packages` lists `RUNBOT_IMAGE_PACKAGES` (doctor only, user's choice);
    - new `requirements` checks the repo's own file;
    - 16.0 without `setuptools<81` is still a FAIL.
  - `worker.missing_test_deps` / `RUNBOT_TEST_DEPS` are gone.
- On the user's machine (doctor, their config):
  - 17.0/18.0 venvs match runbot's requirements;
  - 16.0/19.0 lack the three test packages;
  - every venv lacks the image packages;
  - `psae-modern-solutions`' two `odoo_upgrade` git packages are not in `venv-16.0`.
- Tests: unit 376 passed, 25 skipped. Real-Odoo suite (18.0) on the Task 3 commit: 397 passed in
  14 min. The two runner tests that cover the run warning passed again on the final commit.
- Final review (fresh reviewer, Opus 5.5): 0 Critical, 2 Important, 6 Minor.
  - Fixed: an unevaluable marker aborted the run; a client pin overriding Odoo's was reported on
    every run with a conflicting install command; a package installed twice was read from the copy
    Python does not import.
  - Deferred minors:
    - a UTF-8 BOM hides a file's first requirement (`utf-8-sig`; strip it in `show_file`);
    - pip-compile files: a tab before `#`, `--hash` and backslash continuations are skipped;
    - a Python 3.7 venv (16.0) cannot run the probe (`importlib.metadata`);
    - `docs/measurements/runbot-coverage.md` names the removed `missing_test_deps`;
    - the real-Odoo assertion "no venv warning" depends on `venv-18.0` staying in sync.
- Also on `main` this session:
  - `docs/measurements/runbot-coverage.md`: 29 covered behaviours, 17 ranked gaps;
  - backlog cleanup; gaps 1 (working tree vs pushed commit) and 3 (post_install DB is base + `-u`)
    added under "Runbot parity".

## Next (ranked)
The full timeline is `docs/roadmap.md` (19 sessions, milestones M1–M6). Next three:
1. **Untracked/ignored files in module folders, unpushed commits** (roadmap #1, gap 1): brief below.
2. **Refresh the excluded-tests list** + venv minors (roadmap #2; needs the user, sandbox off).
3. **"Baseline, different error"** (roadmap #3, gap 5).

## Handover: next step — untracked files and unpushed commits (roadmap #1)

**Why.** Runbot builds from the pushed commit: it exports it with `git archive`
(`~/Dev/.other/runbot/runbot/models/commit.py:100-136`) and lists modules with `git ls-files`
(`commit.py:69-90`). Untracked and ignored files do not exist there. odoo-ci runs Odoo on the
working checkout, so a file never `git add`ed (a new `.py` imported in `__init__.py`, an XML/CSV file
named in the manifest, a whole new module) passes here and fails runbot's install. That is the
worst kind of miss: green here, red on runbot. Details: `docs/measurements/runbot-coverage.md`
gap 1; backlog "Runbot parity".

**What exists (verified 2026-10-21):**
- `runner._execute` (`src/odoo_ci/runner.py` ~l.219-240): `tree = base_tree if on_base else root`, so
  every non-base run uses the checkout. It stores `dirty` (`gitutil.is_dirty`: `git status
  --porcelain`); the CLI prints "with uncommitted changes" (`ui.py:170-174`, `:328`). Nothing
  says what runbot would not see.
- `gitutil.changed_paths(repo, base_sha)` already lists untracked files (`ls-files --others
  --exclude-standard`) and drops bytecode (`__pycache__`, `*.pyc`). Fast-run selection uses it.
- `scope.client_modules(tree, …)` lists module folders on disk (`is_module` + installable), so an
  untracked module is installed and tested here.
- `manifest.module_containers` walks the filesystem too; the backlog item "Containers come from
  the working checkout's folders, tracked or not" (section "Submodules") is the same problem for
  submodule containers. Solve both together if the design allows.
- `SourceManager.export_client_tree(project, sha)` already exports any commit of the client repo
  (used for the base tree). A "test exactly what is committed" mode could reuse it with `HEAD`.
- Test helpers: `tests/helpers.py` `make_repo`, `write_files`, `commit_all`, `add_origin`.

**Design questions to put to the user** (propose a short design, wait for the answer, then
`superpowers:writing-plans`):
1. Warn or fail? Suggestion: one run warning listing the files runbot will not see, plus a
   stronger line when one is *needed* (named in a manifest's `data`/`assets`/`demo`, an
   imported `.py`, or a whole untracked module). Failing would block people mid-edit.
2. Which files count: untracked (`--exclude-standard`) and ignored (`--ignored`) files inside
   client module folders, minus bytecode and editor noise. Do ignored files matter? (A `.gitignore`
   that hides `*.csv` or `static/lib/` is a real cause of runbot failures.)
3. Unpushed commits: say "runbot has not seen N commits" when `HEAD` is ahead of its upstream
   (`@{u}`), and nothing when there is no upstream?
4. Also offer a mode that tests the `HEAD` export (committed files only), e.g. `odoo-ci run
   --committed`, or make `--full` do it? It would cost one export per run, with no template change
   (templates are built from the base tree anyway).
5. Doctor: add a repo check for untracked files in module folders?

**Constraints:** read-only git on the client repo (`git ls-files`, `git status`, `git rev-list`);
JSON contract additions only (`docs/cli-json.md`); TDD; real-Odoo tests as background tasks;
the user's daemon shares PostgreSQL.

**Done when:** a run on a checkout with an untracked module file tells the user, in the summary and
in `--json` warnings, which files runbot will not see and whether they break the install; unit
tests cover tracked/untracked/ignored/bytecode/no-upstream cases; guide and contract updated; the
real-Odoo suite passes (397 on 2026-10-21).

## Lessons (new this session)
- `packaging` 26 returns False instead of raising for an unparseable version in
  `SpecifierSet.contains`: parse with `Version()` first. `Marker.evaluate` can still raise
  (`~=` on a string, `extras`, non-PEP 440 `platform_release` on packaging 24).
- `str(Requirement)` keeps a space before `@` (`name @ url`); `shlex.quote` leaves `==` pins
  unquoted.
- `ruff check --fix` rewrites hanging-indent imports into one name per line; the repo uses the
  hanging style, so put it back by hand.
- Still true: `uv run --extra dev python -m pytest`; real-Odoo tests as harness background tasks;
  stage files explicitly; never write in `~/Dev/custom` or `~/odoo-dev`.

## Prompt for the next agent

```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md and
docs/handoff/2026-10-21-venv-check-done.md. Next: "Next" item 1 (untracked files and unpushed
commits; brief under "Handover: next step"). docs/roadmap.md has the timeline. Propose a short design
answering the brief's questions and wait for my answer before writing a plan with
superpowers:writing-plans.
```
