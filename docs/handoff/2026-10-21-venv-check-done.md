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
1. **Gap 1: warn about untracked/ignored files in module folders** (backlog "Runbot parity"): green
   here, red on runbot at install. High importance, small.
2. **Refresh the excluded-tests list** from a recent psxrunbot build (needs the sandbox off).
3. **Gap 3: `--full` from a template of the head tree** (backlog "Runbot parity").
4. **Result reuse for identical inputs.**
5. Deferred minors (backlog, and the list above).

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
docs/handoff/2026-10-21-venv-check-done.md. Next: "Next" item 1 (warn about untracked files in
module folders): propose a short design and wait for my answer before writing a plan with
superpowers:writing-plans.
```
