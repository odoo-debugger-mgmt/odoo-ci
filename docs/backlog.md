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
Inputs for phase 7 (CLI experience, spec "Delivery phases").
- `sources status` prints `last fetch` as a raw epoch number. (Task 11)
- A finished run with zero results prints "results: no results yet". (Task 11 smoke)

## Housekeeping
- Starlette deprecation warning from `fastapi.testclient` in the test suite (third-party; revisit when upgrading). (Task 10)

## Selection and labels
- Traced impact map (spec §5 "traced map", Phase 6): selection by recorded execution instead of static rules.
- `flaky` label and retry of failed tours on a fresh clone (Phase 5).
- "Base branch red on current Odoo" label after a source update with no client change (Phase 5).
- Background baselines limited to idle time / configured hours (spec §9).
- Rule (b) after classifying model changes (`docs/measurements/selection-classify.md`): XML views are now its largest trigger (aimshee: ~1000 of ~1700 classes; a form-view extension touches its model). Narrow a view change to the classes that open that model's form (`Form(`), not every class mentioning the model. (2026-10-08)
- `base:TestReports` renders every generic QWeb report, client reports included, and is never selected: select it when a client report/template changes, or when a model with a client report changes (aimshee #6). (2026-10-08)
- Classification gaps (final review, 2026-10-08): the "class header" fallback fires on blank/comment lines inside a class (aimshee #5: 36 classes for whitespace) and misses a base-class change made together with a body change; `orm_members` misses the metaclass fields (`id`, `display_name`, `create_uid`, …); `defined_elsewhere` does not follow the implicit `base` parent (`_inherit = 'base'` methods such as `web_read`); own fields with ORM-meaningful names (`active`, `company_id`, `name`, `currency_id`, `parent_id`) are additive; fields declared via `from odoo.fields import Char` are not indexed; an invalid constant default on a new field is additive; `_inherits` delegation is not followed; a compute not named `_compute*` for a stored field declared in another class is touched, not high-impact.
- `docs/cli-json.md`: runs stored before 2026-10-08 have no `selection.additive`; `scripts/replay_prs.py` runs `checkout -f`/`clean -fdx` on its REPO argument and should refuse non-scratch paths; `test_overrides_of_other_modules_mixins_and_the_orm_touch` only uses `super()`-calling overrides, so the references net hides the `Members` path (add a super-less one).
- Rule (d)'s view-wide test list is hard-coded per version (`selector.VIEW_WIDE_TESTS`); derive it from the index (tests that iterate `ir.ui.view`).
- Cross-module test base classes: tags and model mentions inherited from a base class in another module are not followed.
- Inherited views given only by `inherit_id` (no `model` field) count as view changes (rule d) but touch no model; resolve the parent view's model from the index.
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
