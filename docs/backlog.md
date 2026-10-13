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
- Failures a `basecheck` cannot rerun (results without a module, e.g. `install`) are labelled `new` for good; a later baseline never relabels them.
- README says a preempted baseline is "paused"; it is cancelled and restarts from zero.
- `GET /baseline` has side effects: it bumps the project's `last_used_at` and may export sources.
- `explain` lists specs dropped later because their module is not installed; they differ from `tags_spec`.
- Fetcher hook: a non-`OdooCiError` from `ensure_baseline` aborts `tick` before `last_fetch` is saved; an `OdooCiError` there overwrites the project's successful fetch result.
- `git()` strips output, so `git show base:path` loses leading blank lines and old-side line numbers can shift by that much.

## From the runbot source (2026-10-13)
Read from a local clone of `odoo/runbot` (`~/Dev/.other/runbot`, branch 19.0 at `1fc0440c`). psxrunbot's database-side settings (configs, known errors, `.odoorc`) are not in it. Paths below are in that repo.
- **Raw tracebacks fail runbot builds.** `_check_error` (`runbot/models/build_config.py`) marks a build ko on any ERROR/CRITICAL line **and** on any `Traceback (most recent call last):` line in the whole output, e.g. from a thread that prints to stderr without logging. odoo-ci captures worker stdout/stderr but never scans it; only ERROR log records reach `bootstrap.py`'s handler.
- **Report WARNING lines.** `_check_warning` makes a build with any WARNING line yellow (`warn`). The real logs have client-caused ones (`unknown parameter 'stored'`, "Two fields … have the same label", a related field ignoring `selection`). Show warnings from client modules, labelled new/baseline like failures; they never fail a run.
- **Baseline key ignores the error message.** `label_against` (`daemon/scheduler.py`) keys results on `(test_id, klass, method)`; log errors have `test_id = log:<logger>`. So a new ERROR from the same logger during the same test (or outside any test) as a baseline error is labelled `baseline`. Runbot keys errors on `sha256(cleaned message)` plus the test's canonical tag (`runbot/models/build_error.py` `_parse_logs`); cleaning regexes strip `, line \d+,`, and filter regexes drop `Module .+: \d+ failures, \d+ errors` and "At least one test failed when loading the modules." Add a cleaned-message fingerprint (also strip memory addresses, DB names, record ids) to the key for log errors; for test failures, consider a "baseline, different error" label.
- **Excluded tests drift.** Runbot's exclusions are live data (`_disabling_tags`): every known error with `test_tags` set adds `-<tag>`, within its min/max version, and is dropped for a bundle that contains the fixing PR. `DEFAULT_EXCLUDE_TESTS` is a snapshot from 2026-10-01. Refresh it from a recent build's command line (build pages are public), maybe with a command that imports them.
- **`ODOO_RUNBOT=1`.** Every runbot container sets it (`build.py` `_docker_run`); Odoo 19.0's `base/tests/test_ir_mail_server_smtpd.py` reads it. Set it in workers.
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
