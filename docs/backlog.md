# Backlog

Items deferred on purpose, with where they came from. Planned phases (spec "Delivery phases") are not repeated here.

## Setup and configuration
- **Venv parity beyond the requirements.** Runs and doctor compare the venv with every `requirements.txt` of the build and runbot's three test packages; doctor also lists `venvcheck.RUNBOT_IMAGE_PACKAGES` (runbot's default image, `dockerfile_data.xml:74`). Left: psxrunbot's own image list may differ from runbot's default (needs a psxrunbot build log); system tools of the image (`faketime`, `ocrmypdf`, `openssl`) are not checked; the venv's Python version is not compared with the image's; `rl-renderPM` (one extra `base` barcode failure in `venv-18.0`) is in neither list. (Step 0; runbot source, 2026-10-13; 2026-10-07; 2026-10-21)

## Sharding
- **First-run weights.** The test-count heuristic (`sharding.heuristic_weight`) counts at_install tests, which workers never run (`base` got a worker to itself in the first parity run). Count post_install tests only, or ship per-module seed times. (Step 0, Task 14)
- **Split threshold.** "Heavier than its share" is knife-edge (`web` 1381 s vs a 1387 s share was not split). Also split modules above about half a share. (Task 14)

## Runbot parity (from `docs/measurements/runbot-coverage.md`, 2026-10-20)
- **`git archive` drops `export-ignore` files** (`.gitattributes`): runbot never sees them. `odoo-ci run --committed` matches that (it exports with `git archive` too); the uncommitted-files warning does not check it. (2026-10-21)
- **Files referenced only from XML or Python are `other` in the uncommitted-files warning** (`t-call`/`t-name` templates in a file not listed in the manifest, `file_open(...)`, images in views): runbot still breaks on them. (2026-10-21)
- **pre-commit parity.** psxrunbot runs a `precommit` build (`pre-commit run --all-files`) when the client repo has a `.pre-commit-config.yaml` (gap 13). odoo-ci has no equivalent; none of the 18 repos in `~/Dev/custom` has one (2026-10-21). If one appears: run `pre-commit` in the run's tree and report it like an install failure. (2026-10-21)
- **Watch the post_install `/module` list.** psxrunbot now passes `/<module>` for every module on the addons path (no effect today). If it switches to runbot's `keep_modified_modules` filter, runbot stops testing unmodified modules and odoo-ci's `--full` tests more than runbot. Check the command line when refreshing the excluded tests. (2026-10-21)
- **The post_install database is the base install plus `-u`, not a fresh install of the head** (gap 3, high, M). The template installs the merge base (`templates.TemplateManager._build`) and `runner._prepare` runs `-u <changed>` / `-i <new>`, in every mode, `--full` included; runbot installs the head from scratch. On `-u`, changed `noupdate="1"` data is not reloaded, `post_init_hook`s of installed modules do not run, `migrations/` scripts run (never on runbot), removed fields stay as columns. Idea: for `--full`, build the post_install database from a template keyed on the head tree.

## Selection
- **Traced impact map** (spec §5 "traced map", Phase 6): selection by recorded execution instead of static rules. A cheap source: runbot's coverage step runs Odoo under `coverage run --source … [--branch]` with `COVERAGE_DYNAMIC_CONTEXT=test_function` (`_run_install_odoo`, `coverage_test_context`); a baseline run like that over the client tree, then `coverage json --show-contexts`, gives "line → tests" without a custom tracer. Measure the overhead first. (runbot source, 2026-10-13)
- **Narrow rule (b) for views.** XML views are its largest trigger (`docs/measurements/selection-classify.md`; aimshee: ~1000 of ~1700 classes; a form-view extension touches its model). Keep only the classes that open that model's form (`Form(`) or are browser tests, not every class mentioning the model. Measured: −10% (aimshee) / −4% (sharjah) of selected classes; aimshee #5 241 → 111. (2026-10-08)
- `base:TestReports` renders every generic QWeb report, client reports included, and is never selected: select it when a client report/template changes, or when a model with a client report changes (aimshee #6). (2026-10-08)
- Classification gaps (`changes.py`, `index.py`; final review, 2026-10-08): the "class header" fallback fires on blank/comment lines inside a class (aimshee #5: 36 classes for whitespace) and misses a base-class change made together with a body change; `orm_members` misses the fields the metaclass adds (`id`, `display_name`, `create_uid`, …); `defined_elsewhere` does not follow the implicit `base` parent (`_inherit = 'base'` methods such as `web_read`); own fields with ORM-meaningful names (`active`, `company_id`, `name`, `currency_id`, `parent_id`) are additive; fields declared via `from odoo.fields import Char` are not indexed; an invalid constant default on a new field is additive; `_inherits` delegation is not followed; a compute not named `_compute*` for a stored field declared in another class is touched, not high-impact.
- Rule (d)'s view-wide test list is hard-coded per version (`selector.VIEW_WIDE_TESTS`); derive it from the index (tests that iterate `ir.ui.view`). (2026-10-07)
- **Cross-module test base classes.** `index._test_classes` resolves bases within one module only: tags and model mentions inherited from a base class in another module are not followed, and a class whose tests all come from such a base is not indexed (`has_tests`), so `testspec.at_install_specs` can drop a module-level spec that does select at_install tests (class specs are safe; none found in `~/Dev/custom`). (2026-10-07, 2026-10-15)
- Inherited views given only by `inherit_id` (no `model` field) count as view changes (rule d) but touch no model; resolve the parent view's model from the index. (2026-10-07)
- `git()` strips output, so `git show base:path` loses leading blank lines and old-side line numbers can shift by that much. (2026-10-07)

## at_install part (fresh database)
- **at_install tests of every module `-m` names.** Module runs run the at_install tests of new/changed modules only; running those of every named module would add a fresh install to every module run. (2026-10-15)
- tags/failed/basecheck may `-i` modules the project lacks (a fresh install for nothing). (2026-10-15)
- failed/tags on a dirty tree no longer run the changed modules' at_install tests (the old prepare did). (2026-10-15)
- `runner._test_index` loads indexes it does not need (module/changed/fast specs; raw tags). (2026-10-15)

## Labels and baselines
- `flaky` label and retry of failed tours on a fresh clone (Phase 5).
- "Base branch red on current Odoo" label after a source update with no client change (Phase 5).
- Background baselines limited to idle time / configured hours (spec §9).
- **"Baseline, different error" for test failures.** Test failures still match the base branch on test identity alone (`scheduler.label_against`): a test that fails on base with one error and in the branch with another is `baseline`. Compare fingerprints of the assertion message too and add a label for it. (2026-10-13)
- **Labels after a basecheck that left `stderr`/`install` results** (final review, 2026-10-13): `odoo-ci watch` waits up to 15 min for the full baseline; with background baselines off, the warning's "next baseline" never comes on its own (mention `odoo-ci baseline run`). A basecheck that printed the same stray traceback could label it `baseline` directly.
- Warnings whose text varies per run (`Killing chrome descendants-or-self of <pid>`, `A child process was found, terminating it: psutil.Process(pid=…, started=…)`) read `new`; seen in 2 of ~40 of the user's runs. No cap on distinct warnings per logger. (2026-10-15)
- Preemption races (`daemon/executor.py`): an interactive run queued between `next_queued()` and setting `_current` does not preempt; a background run that finishes just as it is preempted is requeued anyway and its labels wait for the duplicate; `ensure_baseline` from the executor and fetcher threads can queue two baselines (check-then-insert). (2026-10-07)
- An errored or user-cancelled baseline is queued again after every run and fetch (`find_baseline` and `pending_baseline` ignore error/cancelled; no backoff). (2026-10-07)
- `GET /baseline` has side effects: it bumps the project's `last_used_at` and may export sources. (2026-10-07)
- Fetcher hook: a non-`OdooCiError` from `ensure_baseline` aborts `tick` before `last_fetch` is saved; an `OdooCiError` there overwrites the project's successful fetch result. (2026-10-07)

## Errors and warnings (runbot parity)
- **Attribute stray tracebacks to a test.** `stderr` results name no test. `bootstrap.py` could wrap `threading.excepthook` and `sys.unraisablehook` to emit them as `log_error` events with the running test (and stop printing them, so the `*.out` scan does not count them twice). (2026-10-13)
- **Template builds are not checked** for stray tracebacks (`templates.py`; runbot's install build would fail on them, 2026-10-13) nor for WARNING lines. WARNING lines are also not collected from runs that stop before their tests (prepare failed, nothing to run, cancelled), nor when printed outside logging. (2026-10-15)
- Two tracebacks printed back to back: a multi-line exception message's continuation line can become the next block's header (`worker.stray_tracebacks`; display only). (2026-10-14)
- `fingerprint.FILESYSTEM_ROOTS` is fixed: sources under `/workspaces`, `/app`, `/code` keep their directories. Derive roots from the configured paths. (2026-10-14)
- The `install` result (prepare and the at_install part) takes `errors[-1]`'s traceback, which may be an INFO traceback. (2026-10-14)
- `_logger.info(..., exc_info=<unraised exception>)` is reported, though no `Traceback` line is printed. (2026-10-14)
- `bootstrap` cuts messages at 4,000 chars: a long py.warnings stack loses the client call site at its end (`log_tail` partly makes up for it). (2026-10-15)

## CLI polish
- `explain` lists specs dropped later because their module is not installed; they differ from `tags_spec`. (2026-10-07)
- A run whose only results are warnings reads "0 passed" in the run table (`ui.run_result`). (2026-10-15)
- `odoo-ci results N --status warn` (human view) does not show `occurrences`. (2026-10-15)
- `odoo-ci daemon stop` itself prints "the daemon runs older odoo-ci code than this command / fix: odoo-ci daemon stop" before stopping it: `cli._get_client` warns on every command when `client.stale_daemon()`. Skip the warning for `daemon stop` (e.g. a `warn_stale=False` parameter). Seen after reinstalling with `uv tool install --reinstall`. (2026-10-21)

## Docs and housekeeping
- `docs/guide.md` ("Baselines") says a preempted baseline is "paused"; it is cancelled and restarts from zero. (2026-10-07)
- `docs/cli-json.md`: say that runs stored before 2026-10-08 have no `selection.additive`, and that a result with `worker == run.workers` comes from the at_install part. (2026-10-08, 2026-10-15)
- `scripts/replay_prs.py` runs `checkout -f`/`clean -fdx` on its REPO argument and should refuse non-scratch paths. (2026-10-08)
- `test_overrides_of_other_modules_mixins_and_the_orm_touch` only uses `super()`-calling overrides, so the references net hides the `Members` path (add a super-less one). (2026-10-08)
- Starlette deprecation warning from `fastapi.testclient` in the test suite (third-party; revisit when upgrading). (Task 10)

## From the runbot source (2026-10-13)
Read from a local clone of `odoo/runbot` (`~/Dev/.other/runbot`, branch 19.0 at `1fc0440c`). psxrunbot's database-side settings (configs, known errors, `.odoorc`) are not in it. Paths below are in that repo.
- **Excluded tests drift.** Runbot's exclusions are live data (`_disabling_tags`): every known error with `test_tags` set adds `-<tag>`, within its min/max version, and is dropped for a bundle that contains the fixing PR. `DEFAULT_EXCLUDE_TESTS` is a snapshot from 2026-10-21 (16.0 from 2026-10-01). Refresh it from a recent build's command line, maybe with a command that imports them. Recipe (`docs/measurements/runbot-builds-2026-10-21.md`): `curl https://psrunbotNN.odoo.com/runbot/static/build/<id>-<v>/logs/test_post_install.txt` and read line 2; the log hosts have directory listings and no Cloudflare check, unlike `psxrunbot.odoo.com` build pages.
- **No network in runbot test containers.** Network is off unless a step enables it (`_docker_run`, `network_enabled`). Tests that reach the internet pass locally and fail on runbot. Document it; enforcing it locally (network namespace) is awkward.
- **Reuse results for identical inputs.** Runbot fingerprints a build's parameters by tree hashes and config and reuses the existing build (`runbot.build.params` `_compute_fingerprint`). Keying stored results by client tree hash + snapshot + selected specs would make a run after an amend or a no-op rebase instant.
- Lower priority: per-module stats parsed from logs (load time, query count; `runbot.build.stat.regex`) to catch query regressions; upgrade testing (restore an older-version dump, `-u all --upgrade-path`, then check no module is left outside installed/uninstalled/uninstallable; `_run_test_upgrade`); lint on added lines only (`_run_semgrep`).
- Not adopted: Odoo 18+'s native JSON logs (`--log-config` with `odoo.logging.JSONFormatter`, records carry `test.canonical_tag`). `bootstrap.py` already covers 16–19.

## Submodules
- **psxrunbot cannot provide client submodules.** Runbot exports each repo with `git archive` (`runbot/models/commit.py` `_export`), which leaves submodule directories empty; "submodule" appears nowhere in its code. Of the 56 repos in `~/Dev/custom` with submodules, 26 have a root module that depends on a module only a submodule provides (`base_record_rules`, `pdc_management`, `pos_modifiers`, `psae_credit_limit`, …), so by the code every runbot build of those fails at install. Confirm on one psxrunbot build (arco-turnkey or woods): so far the only evidence is alan#44. (2026-10-13)
- **The real fix is psxrunbot configuration.** Runbot's way to add a repo's modules is a trigger dependency (like enterprise): register `odoo-ps/psae-internal` (and `odoo-ps/ps-internal-edi`) as repos, add them as dependencies of the client triggers, and set their module filter to `-*` so they are only on the addons path, not installed or tested. Caveat: runbot then picks the dependency's commit by branch (bundle branch or the version's base branch), not the commit the client repo pins. Needs the psxrunbot admins. Client-side alternative that works today: copy the needed modules into the repo root. (2026-10-13)
- **odoo-ci mode matching that fix.** If psxrunbot adopts trigger dependencies, add a setting that mounts `psae-internal` at its version branch head instead of the pinned submodule commit, so local runs test what runbot does. (2026-10-13)
