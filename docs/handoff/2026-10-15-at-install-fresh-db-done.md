# Handoff — 2026-10-15: at_install tests run on a fresh database in every mode

## State
- **Branch `at-install-fresh-db`** (from `main`, not pushed). Plan
  `docs/superpowers/plans/2026-10-15-at-install-on-a-fresh-database.md`, executed in full.
  - `runner._prepare` installs new modules and updates changed ones **without any test**.
  - Workers always pass `-at_install` (`testspec.worker_tags` lost its `at_install` keyword), in
    tags/failed/basecheck mode too.
  - `runner.at_install_plan` decides per run what a fresh-database part (`odooci_run_<id>_ati`,
    `at_install.log`, `worker = len(shards)`) installs and which at_install tests it runs:
    - full/baseline: every client module, every at_install test (unchanged);
    - module/changed/fast: installs `to_install ∪ to_update ∪ (may_install − skipped)`, runs the
      at_install tests of those modules (auto_install modules Odoo skipped are never named);
    - tags/failed/basecheck: the modules the specs name, those specs. Every client module when
      the spec has a raw tag (no `/module`) or only exclusions (Odoo then selects every
      `standard` test but those), or when failed/basecheck reruns a full/baseline run.
  - The static test index (`testspec.at_install_specs`) drops a spec only when it knows the module
    (and class) and finds only post_install classes; then no fresh database is made at all.
    Unknown modules/classes are kept (safe side).
  - A failed fresh install names the modules, and says runbot fails the same way only when it
    installed every client module (`AtInstall.failure`).
  - Final review (fresh reviewer, Opus 5.5; Fable needed usage credits): four fixes in one pass
    (auto_install bridges, reruns of full runs, exclusion-only tags, the message). Two of them
    revise the plan's design decisions (reruns of full runs; exclusion-only specs), see the commit.
- **Parity limit** (documented in `docs/guide.md`): outside `--full`, the fresh part installs the
  closure of the selected modules, not every client module. A module runbot installs earlier for an
  unrelated reason that breaks the tested module's at_install tests is caught by `--full` only.
- **Fixture**: `odooci_fixture_two` adds a required `odooci_late` column to base's
  `res.partner.industry`; `odooci_fixture`'s at_install test creates an industry. Before the fix,
  `changed` (prepare `-u`) and `failed` (worker without `-at_install`) both failed with
  `NotNullViolation` on it.
- Tests: unit 325 passed, 23 skipped. Real-Odoo suite (18.0) on the final commit: 348 passed in 15 min.
- Deferred minors from the review:
  - module-level specs cannot see test classes that inherit their tests from another module
    (`index.py`, `has_tests`); class specs are safe. None found in ~/Dev/custom;
  - tags/failed/basecheck may `-i` modules the project lacks (a fresh install for nothing);
  - failed/tags on a dirty tree no longer run the changed modules' at_install tests (old prepare did);
  - `_test_index` loads indexes it does not need (module/changed/fast specs; raw tags);
  - `docs/cli-json.md` could say `worker == run.workers` marks the fresh-database part.

## Next (ranked)
1. **WARNING lines reported new/baseline.** Agree a short design first (volume, where they show,
   a JSON name that doesn't clash with the run's `warnings`). Runbot: a WARNING row turns the build
   `warn` and skips its traceback check (backlog, "Report WARNING lines").
2. **Venv check** against `requirements.txt` (backlog "Setup and configuration").
3. **Refresh the excluded-tests list** from a recent psxrunbot build (needs the sandbox off).
4. **Result reuse for identical inputs.**
5. Deferred minors from 2026-10-14 (`docs/handoff/2026-10-14-parity-follow-ups-done.md`) are still open.

## Lessons (new this session)
- **`-u <module>` drops NOT NULL from columns its registry does not know, on the models that
  module defines** (`BaseModel._check_removed_columns`, `odoo/models.py` 18.0 ~l.3373, called from
  `_auto_init`). An at_install INSERT into the updated module's *own* model therefore passes on an
  installed DB; one into a model it does not own (`stock_reserve` → `res.config.settings`) fails.
  A fixture reproducing "columns of later modules" must use a model the tested module doesn't define.
- **A run's logs append across test sessions**: the suite's run ids restart at 1, so
  `odoo-ci-testdata/runs/<id>/*.log` mixes sessions. Grep for today's timestamps.
- Still true: `uv run --extra dev python -m pytest`; real-Odoo tests as harness background tasks;
  stage files explicitly; never write in `~/Dev/custom` or `~/odoo-dev`; the user's daemon shares
  PostgreSQL.

## Prompt for the next agent

```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md and
docs/handoff/2026-10-15-at-install-fresh-db-done.md. Next: "Next" item 1 (WARNING lines
reported new/baseline): propose a short design (volume, where they show, JSON name) and wait for
my answer before writing a plan with superpowers:writing-plans.
```
