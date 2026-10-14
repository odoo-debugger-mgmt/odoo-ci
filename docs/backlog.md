# Backlog

Items deferred on purpose, with where they came from. Planned phases (spec "Delivery phases") are not repeated here.

## Setup and configuration
- **A proper config flow.** `odoo-ci config init` only imports `~/Dev/odools.toml`. Without it, it stops (`not found; pass --from PATH`), so teammates who don't use odools must hand-write `config.toml`. Needs its own design: detect the usual `odoo-<v>` / `enterprise-<v>` / `design-themes-<v>` / `venv-<v>` layout, prompt or write a commented template, validate paths/branches/venvs, and re-run safely when versions are added. (2026-10-05)
- **Clear error when odoo-ci's own Python has no `sqlite3`.** Installing with a pyenv Python that lacks `_sqlite3` gives a raw `ModuleNotFoundError` on every command; say "reinstall with `uv tool install --managed-python …`" instead. (2026-10-05)
- **Venv package hints should not assume pip.** The missing-package warning and the README say `python -m pip install`; venvs created by uv have no pip. Suggest `uv pip install --python <venv python> …` (or detect pip). (2026-10-05)
- **Broader venv check.** Today only `websocket-client`, `phonenumbers` and `pdfminer.six` are checked. Odoo 16 also needs `setuptools<81` (`pkg_resources`); compare against Odoo's `requirements.txt` plus runbot's extras, and check once per venv rather than per run. (Step 0) Runbot also runs `pip install -r` on the `requirements.txt` of **every** repo in the build, the client repo's included (`build.py` `_make_pip_command`; the real logs show `-r odoo/requirements.txt` and an `odoo_upgrade` install), so check the client's `requirements.txt` too. Its image's extras include `aiosmtpd`, `paramiko`, `xmlsec`, `openssl`, `faketime`, `ocrmypdf` (`runbot/data/dockerfile_data.xml`). (runbot source, 2026-10-13)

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
- README says a preempted baseline is "paused"; it is cancelled and restarts from zero.
- `GET /baseline` has side effects: it bumps the project's `last_used_at` and may export sources.
- `explain` lists specs dropped later because their module is not installed; they differ from `tags_spec`.
- Fetcher hook: a non-`OdooCiError` from `ensure_baseline` aborts `tick` before `last_fetch` is saved; an `OdooCiError` there overwrites the project's successful fetch result.
- `git()` strips output, so `git show base:path` loses leading blank lines and old-side line numbers can shift by that much.

## From the runbot source (2026-10-13)
Read from a local clone of `odoo/runbot` (`~/Dev/.other/runbot`, branch 19.0 at `1fc0440c`). psxrunbot's database-side settings (configs, known errors, `.odoorc`) are not in it. Paths below are in that repo.
- **at_install tests run on an installed database (bug, next plan).** Outside full/baseline mode,
  prepare passes at_install tags with `-u`/`-i` on a clone of the fully installed template, and tags
  mode (tags, failed, basecheck) leaves out `-at_install`, so Odoo runs at_install tests while
  loading an installed database. Columns of modules loaded later already exist there: `stock_reserve`
  fails on `sale_stock`'s NOT NULL `res_config_settings.default_picking_policy` (psae-thg-ingredients
  runs 37–41; the basechecks failed the same way, so the errors were labelled `baseline`). Runbot
  runs at_install tests only while installing into a fresh database. Fix: prepare never runs tests;
  a run that selects at_install tests adds a fresh `-i <their modules>` part beside the workers, and
  tags mode splits at_install/post_install the same way. (2026-10-14)
- **Attribute stray tracebacks to a test.** `stderr` results name no test. `bootstrap.py` could
  wrap `threading.excepthook` and `sys.unraisablehook` to emit them as `log_error` events with the
  running test (and stop printing them, so the `*.out` scan does not count them twice).
- **Stray tracebacks during template builds** are not checked (`templates.py`); runbot's install
  build would fail on them.
- **Labels after a basecheck that left `stderr`/`install` results** (final review, 2026-10-13):
  `odoo-ci watch` waits up to 15 min for the full baseline; with background baselines off, the
  warning's "next baseline" never comes on its own (mention `odoo-ci baseline run`). A basecheck
  that printed the same stray traceback could label it `baseline` directly.
- **"Baseline, different error" for test failures.** Test failures still match the base branch on
  test identity alone: a test that fails on base with one error and in the branch with another is
  `baseline`. Compare fingerprints of the assertion message too and add a label for it.
- **Report WARNING lines.** `_check_warning` makes a build with any WARNING line yellow (`warn`). The real logs have client-caused ones (`unknown parameter 'stored'`, "Two fields … have the same label", a related field ignoring `selection`). Show warnings from client modules, labelled new/baseline like failures; they never fail a run. A WARNING row in runbot's log database (`--log-db-level 25`) turns the build `warn` (`ir_logging.create`). `_check_error` then skips its traceback check, so tracebacks logged at WARNING never fail a build, and INFO or printed tracebacks in a yellow build stay yellow (runbot `916c1724`, Dec 2025). Labelling warnings should say that.
- **Log level parity.** Runbot runs Odoo with `--log-level=test` (`build_config.py`); odoo-ci uses `info`. Check what `test` adds in 16–19 and whether a traceback logged at DEBUG under `odoo.tests` can then fail a runbot build. (2026-10-14)
- **Excluded tests drift.** Runbot's exclusions are live data (`_disabling_tags`): every known error with `test_tags` set adds `-<tag>`, within its min/max version, and is dropped for a bundle that contains the fixing PR. `DEFAULT_EXCLUDE_TESTS` is a snapshot from 2026-10-01. Refresh it from a recent build's command line (build pages are public), maybe with a command that imports them.
- **No network in runbot test containers.** Network is off unless a step enables it (`_docker_run`, `network_enabled`). Tests that reach the internet pass locally and fail on runbot. Document it; enforcing it locally (network namespace) is awkward.
- **Phase 6 impact map from coverage contexts.** Runbot's coverage step runs Odoo under `coverage run --source … [--branch]` with `COVERAGE_DYNAMIC_CONTEXT=test_function` (`_run_install_odoo`, `coverage_test_context`). A baseline run like that over the client tree, then `coverage json --show-contexts`, gives "line → tests" without a custom tracer. Measure the overhead first.
- **Reuse results for identical inputs.** Runbot fingerprints a build's parameters by tree hashes and config and reuses the existing build (`runbot.build.params` `_compute_fingerprint`). Keying stored results by client tree hash + snapshot + selected specs would make a run after an amend or a no-op rebase instant.
- Lower priority: per-module stats parsed from logs (load time, query count; `runbot.build.stat.regex`) to catch query regressions; upgrade testing (restore an older-version dump, `-u all --upgrade-path`, then check no module is left outside installed/uninstalled/uninstallable; `_run_test_upgrade`); lint on added lines only (`_run_semgrep`).
- Not adopted: Odoo 18+'s native JSON logs (`--log-config` with `odoo.logging.JSONFormatter`, records carry `test.canonical_tag`). `bootstrap.py` already covers 16–19.

## Submodules
- **psxrunbot cannot provide client submodules.** Runbot exports each repo with `git archive` (`runbot/models/commit.py` `_export`), which leaves submodule directories empty; "submodule" appears nowhere in its code. Of the 56 repos in `~/Dev/custom` with submodules, 26 have a root module that depends on a module only a submodule provides (`base_record_rules`, `pdc_management`, `pos_modifiers`, `psae_credit_limit`, …), so by the code every runbot build of those fails at install. Confirm on one psxrunbot build (arco-turnkey or woods): so far the only evidence is alan#44. (2026-10-13)
- **The real fix is psxrunbot configuration.** Runbot's way to add a repo's modules is a trigger dependency (like enterprise): register `odoo-ps/psae-internal` (and `odoo-ps/ps-internal-edi`) as repos, add them as dependencies of the client triggers, and set their module filter to `-*` so they are only on the addons path, not installed or tested. Caveat: runbot then picks the dependency's commit by branch (bundle branch or the version's base branch), not the commit the client repo pins. Needs the psxrunbot admins. Client-side alternative that works today: copy the needed modules into the repo root. (2026-10-13)
- **odoo-ci mode matching that fix.** If psxrunbot adopts trigger dependencies, add a setting that mounts `psae-internal` at its version branch head instead of the pinned submodule commit, so local runs test what runbot does. (2026-10-13)
- **Containers come from the working checkout's folders, tracked or not.** `module_containers` walks the filesystem, so an untracked or ignored folder holding modules (a developer's `backup/old_modules/`) counts as a container: it can trigger the "runbot will fail to install" check or, with `submodules = true`, go on the addons path. Limit containers to paths git tracks (`git ls-tree -r` gitlinks and tracked folders). (final review of the nested-submodule fix, 2026-10-13)
