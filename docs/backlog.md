# Backlog

Items deferred on purpose, with where they came from. Planned phases (spec "Delivery phases") are not repeated here.

## Setup and configuration
- **A proper config flow.** `odoo-ci config init` only imports `~/Dev/odools.toml`. Without it, it stops (`not found; pass --from PATH`), so teammates who don't use odools must hand-write `config.toml`. Needs its own design: detect the usual `odoo-<v>` / `enterprise-<v>` / `design-themes-<v>` / `venv-<v>` layout, prompt or write a commented template, validate paths/branches/venvs, and re-run safely when versions are added. (2026-10-05)
- **Clear error when odoo-ci's own Python has no `sqlite3`.** Installing with a pyenv Python that lacks `_sqlite3` gives a raw `ModuleNotFoundError` on every command; say "reinstall with `uv tool install --managed-python …`" instead. (2026-10-05)
- **Venv package hints should not assume pip.** The missing-package warning and the README say `python -m pip install`; venvs created by uv have no pip. Suggest `uv pip install --python <venv python> …` (or detect pip). (2026-10-05)
- **Broader venv check.** Today only `websocket-client`, `phonenumbers` and `pdfminer.six` are checked. Odoo 16 also needs `setuptools<81` (`pkg_resources`); compare against Odoo's `requirements.txt` plus runbot's extras, and check once per venv rather than per run. (Step 0)

## Sharding
- **First-run weights.** The test-count heuristic counts at_install tests, which workers no longer run (`base` got a worker to itself in the first parity run). Count post_install tests only, or ship per-module seed times. (Step 0, Task 14)
- **Split threshold.** "Heavier than its share" is knife-edge (`web` 1381 s vs a 1387 s share was not split). Also split modules above about half a share. (Task 14)

## CLI polish
- `sources status` prints `last fetch` as a raw epoch number. (Task 11)
- A finished run with zero results prints "results: no results yet". (Task 11 smoke)

## Housekeeping
- Starlette deprecation warning from `fastapi.testclient` in the test suite (third-party; revisit when upgrading). (Task 10)

## Selection and labels
- Traced impact map (spec §5 "traced map", Phase 6): selection by recorded execution instead of static rules.
- `flaky` label and retry of failed tours on a fresh clone (Phase 5).
- "Base branch red on current Odoo" label after a source update with no client change (Phase 5).
- Background baselines limited to idle time / configured hours (spec §9).
- Rule (d)'s view-wide test list is hard-coded per version (`selector.VIEW_WIDE_TESTS`); derive it from the index (tests that iterate `ir.ui.view`).
- Cross-module test base classes: tags and model mentions inherited from a base class in another module are not followed.
- Inherited views given only by `inherit_id` (no `model` field) count as view changes (rule d) but touch no model; resolve the parent view's model from the index.
- Rule (b) is 87–88% of every selection (phase3.md, "Wider replay"): any changed line in a model class "touches" the model. Classify the change instead: new fields without required/stored-compute/callable default and new methods that override nothing are additive (no rule b); overrides of existing methods/fields keep rule b; `_compute*` is high-impact only for stored fields. Needs method/field names per model in the index.
- Model-wide standard checks, like rule (d) for views: `/base:TestModelDeprecations` (`name_get`, `_sql`, …) and `/base:TestEveryModel` scan every installed model; select them for any Python model change.
- A `basecheck` run's summary prints `failures: N unlabelled`; basecheck results are never labelled, so hide the line for that mode.
- venv check beyond the three runbot packages: `venv-18.0` lacks `rl-renderPM` (one extra `base` barcode failure).
- Preemption races (executor): an interactive run queued between `next_queued()` and setting `_current` does not preempt; a background run that finishes just as it is preempted is requeued anyway and its labels wait for the duplicate; `ensure_baseline` from the executor and fetcher threads can queue two baselines (check-then-insert).
- An errored or user-cancelled baseline is queued again after every run and fetch (`find_baseline` ignores error/cancelled; no backoff).
- Failures a `basecheck` cannot rerun (results without a module, e.g. `install`) are labelled `new` for good; a later baseline never relabels them.
- README says a preempted baseline is "paused"; it is cancelled and restarts from zero.
- `GET /baseline` has side effects: it bumps the project's `last_used_at` and may export sources.
- `explain` lists specs dropped later because their module is not installed; they differ from `tags_spec`.
- Fetcher hook: a non-`OdooCiError` from `ensure_baseline` aborts `tick` before `last_fetch` is saved; an `OdooCiError` there overwrites the project's successful fetch result.
- `git()` strips output, so `git show base:path` loses leading blank lines and old-side line numbers can shift by that much.
