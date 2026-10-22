# Runbot coverage: what odoo-ci reproduces of runbot's testing

Date: 2026-10-20. Compared: odoo-ci `main` at `b5e609c` (code in `src/odoo_ci/`) against the runbot
source in `~/Dev/.other/runbot` (branch 19.0, commit `1fc0440ca9e9daff48a93ed57832c6b3539a40e1`,
Tue Oct 13 10:15:30 2026 +0200), and against the real psxrunbot build logs from Step 0
(`~/Dev/.other/claude-session-recovery/runbot-logs/`, `docs/measurements/step0.md`).

Scope: testing behaviour only (which tests run, how, in what environment, and how a result is judged).
Each finding says what it is based on:
- **[L]**: real psxrunbot logs (Step 0). Wins over the source when they disagree.
- **[S]**: runbot's code and default data. psxrunbot can override it from its database: build configs,
  known errors, `runbot.runbot_default_odoorc` (`build.py:1226`), the Dockerfile (psxrunbot's logs show
  packages in `/venv/main`, so its image is not runbot's default one), timeouts, memory, per-trigger
  network. None of those settings are in the runbot repo.
- **[?]**: unknown whether psxrunbot enables it.

## Covered

| # | Runbot behaviour | odoo-ci | Limits |
|---|---|---|---|
| 1 | at_install build: fresh DB, `-i <client modules> --test-tags -post_install,<exclusions>`; each module's at_install tests run right after it installs [L; same on 2026-10-21] | `runner.at_install_plan` (full/baseline: every client module), `runner._at_install_part`, `testspec.at_install_tags` | Outside `--full`, only the selected modules and their closure are installed there (documented in `docs/guide.md`) |
| 2 | post_install build: installed DB, `--test-tags -at_install,<exclusions>`, no `-i`/`-u` [L]. Between 2026-10-01 and 2026-10-21 (17.0–19.0) it gained `/<every module on the addons path>` (no effect today) and `-:WebSuite.test_unit_desktop`, which runs in a `test_js_suite` build of its own on the same DB [L, `runbot-builds-2026-10-21.md`] | `testspec.worker_tags` (always `-at_install`, in every mode); workers on clones of the prepared DB | The DB is built differently: see Missing 3 |
| 3 | The post_install DB is installed before its test step [L: the log starts at `loading 119 modules`; how it was installed is not shown] | `templates.TemplateManager._build` (`-i` without `--test-enable`), `runner._prepare` (no tests) | Whether psxrunbot installs it with `--test-enable` is unknown [?] |
| 4 | `-i` = the repo-root modules [L] | `scope.client_modules` (installable root modules); `.odoo-ci.toml` `modules` / `exclude_modules` | psxrunbot's repo/trigger module filters (`repo.py:124`) are not visible [?]; Step 0 shows every root module |
| 5 | Odoo pulls in the closure and the auto_install modules [L] | `scope.compute_scope`, `scope.modules_to_install` (auto_install left to Odoo), `runner._execute` drops specs of auto_install modules Odoo skipped | |
| 6 | Addons path = repo + `odoo/addons` + `odoo/odoo/addons` + enterprise; client submodules not mounted [L; S `commit.py:100` `git archive`] | `odoo_cmd.build_odoo_env`; `project.RepoSettings.submodules = False`; `scope.submodule_only_deps` stops with "runbot will fail to install" | design-themes is added when it is configured: Missing 7 |
| 7 | Sources are `git archive` exports of exact commits; odoo/enterprise are the version branch heads of the build day [L; S `commit.py:100`] | `sources.SourceManager._export`, `gitutil.export_tree`; daily fetch of the tracked branch (`daemon/fetcher.py`) | odoo-ci uses the latest fetched heads, not those of a given runbot batch (pin them with `branch = "<sha>"` in config.toml, as the parity run did) |
| 8 | Known-broken tests excluded per version with `-` tags, including hoot `[params]` [L; S `build_config.py:833`, `build_error.py:662-689`] | `config.DEFAULT_EXCLUDE_TESTS` (18.0), `exclude_tests` in config.toml; passed to the workers and the at_install part | A static snapshot: Missing 4 |
| 9 | `--stop-after-init --max-cron-threads=0 --log-level=test --test-enable` [L; S `build_config.py:854-857`] | `odoo_cmd.odoo_args` (`--log-level info`, which equals `test` in 16–19) | |
| 10 | Demo data = the version's default (18.0 on; the 19.0 alan build passes no `--with-demo`, so off) [L; S `build_config.py:800-809`] | `odoo_cmd.odoo_args` (no flag unless `demo` is set in `.odoo-ci.toml`); demo is part of `templates.template_key` | |
| 11 | `ODOO_RUNBOT=1` in every container [S `build.py:1245`] | `worker.run_odoo` | |
| 12 | Full scope = every `standard` test of every installed module [L] | `/module` specs for every installed module (`runner._specs`); Odoo's `TagsSelector` makes `/module` imply `standard` | |
| 13 | Screenshots of failing tours [S `build_config.py:844`] | `odoo_args(screenshots=…)`, `runner.screenshots_for` | Screencasts (`build_config.py:851`) not offered |
| 14 | One HTTP server per container for tours [S `build.py` `_cmd`] | A unique `--http-port` per worker (`runner._run_tests`) | |
| 15 | Any ERROR/CRITICAL log line turns the build red, also during a passing test [L aimshee#28; S `build_config.py:1412`, `ir_logging.py:42-46`] | `bootstrap.ErrorLogHandler` → `log:` results (`runner.log_error_result`) | |
| 16 | Any `Traceback` in the step output turns it red (logged below WARNING, or printed), except records Odoo lowered to `_ERROR`/`_WARNING` [S `build_config.py:1419-1439`] | `ErrorLogHandler` (records below WARNING with `exc_info`), `worker.stray_tracebacks` → `stderr` results; lowered records ignored | Template builds not checked (Missing 9) |
| 17 | Any WARNING line turns it yellow, and then the traceback check is skipped [S `build_config.py:1426`, `1441`, `ir_logging.py:43`] | `runner.WarningCollector` (`warn` results, new/baseline), `ui.runbot_text`, `ui.runbot_yellow`, `ui.hidden_by_yellow` | One run vs two separately coloured builds; a fast run sees only the warnings of what it runs; a run with only hidden tracebacks still ends `failed` (the summary notes it) |
| 18 | Test failures and errors turn it red (Odoo logs them at ERROR) | `bootstrap.install_hooks` streams results (setUpClass/tearDownClass errors and subtests included) | |
| 19 | An install failure turns it red ("Modules loaded." missing, `build_config.py:1404`) [L alan#44] | `runner._prepare` / `runner._at_install_part` `install` result; `templates` `TemplateError` | odoo-ci stops there instead of testing a half-installed DB (deliberate) |
| 20 | A process that dies is red ("Initiating shutdown" missing, `build_config.py:1449`) | Exit code not in (0, 1) → run `error`; unfinished tests become `error` results (`worker.run_odoo`, `runner._run_tests`) | Runbot checks logs, not exit codes (`check_exit_status` defaults to False) |
| 21 | A step that runs too long is killed (`build.py:1060-1066`) | `run_timeout` (6 h per process) kills it; unfinished tests become `error` | Limits differ: Missing 10 |
| 22 | Errors are identified by a digest of the message after cleaning regexes (`build_error.py:813-828`, `runbot_error_regex_data.xml`) | `fingerprint.py` (more cleaners), used to label `log:`, `stderr` and `warn` results (`daemon/scheduler.label_against`, `label_warnings`) | Test failures match on identity only: Missing 5 |
| 23 | Known errors: failures already seen elsewhere are linked to a build error (the colour does not change) [S] | `baseline` label from a full run of the base branch, or a `basecheck` (`daemon/scheduler.py`) | Different mechanism, same purpose; runbot's known-error list is not imported |
| 24 | No automatic retry of failed tests [L: the 91 failures of build 789454 leave no `_ERROR` lines, which Odoo writes when `ODOO_TEST_FAILURE_RETRIES` retries a test] | odoo-ci does not set `ODOO_TEST_FAILURE_RETRIES` either | |
| 25 | The image has `websocket-client`, `phonenumbers`, `pdfminer.six` [L] | `venvcheck.py` (`extra_requirements`), the run warning, `doctor.check_version` (also `setuptools<81` on 16.0) | Only these: Missing 2 |
| 26 | Chrome is installed for tours and JS suites [S `dockerfile_data.xml:135-144`] | Warning when no Chrome (`runner._run_tests`, `CHROME_BINARIES`), `doctor.check_chrome` | Version not checked: Missing 8 |
| 27 | Container clock in UTC [S: image default, no `TZ` set; assumed] | `bootstrap.main` sets `TZ=UTC` | |
| 28 | No extra language and no multi-company setup: runbot passes no `--load-language` [L, S] | None either | |
| 29 | Skipped tests do not change the colour | `skip` results are listed; the run passes | |
| 30 | Builds the pushed commit: `git archive` + `git ls-files --with-tree` (`commit.py:69-136`) [S] | `uncommitted.py`: a run warning and `uncommitted_files` for untracked/ignored files in module folders, with what they break; `upstream` (unpushed commits) in the summary; `run --committed` tests the `HEAD` export; containers of a checkout come from tracked folders only (2026-10-21) | `export-ignore` files not warned about (backlog) |
| 31 | Errors are keyed by (message fingerprint, canonical test tag) (`build_error.py:813-829`) [S] | Every failure has a fingerprint (`Store.add_result`, back-filled on start); `scheduler.label_against` labels a test failing on base with another error `changed` and keeps the base's message (`base_message`) (2026-10-22) | Cleaners keep record ids on purpose: a test whose message names a record id that differs between base and branch reads `changed` |
| 32 | An install step's printed tracebacks fail it and its WARNINGs turn it yellow (`build_config.py:1412-1447`) [S] | `templates.install_warnings`: run warnings for the template build's ERROR records, printed tracebacks and WARNING lines (one summary line) (2026-10-22) | Reported only by the run that builds the template |
| 33 | post_install tests run on a fresh install of the head (`install_all` restored, 17.0–19.0) [L] | `--full`: `TemplateManager.ensure_head` installs the run's tree fresh (`-i <roots>`, no tests), cached per tree (`tree_key`); its install errors, printed tracebacks and WARNINGs are results of every run using it (2026-10-22) | Other modes, `rerun-failed` included, keep the base template plus `-u` (speed) |

## Missing

Sorted by importance. "Green where red" means odoo-ci can pass a change psxrunbot fails.

### 1. Runbot tests the pushed commit; odoo-ci tests the working tree — high · S — **covered 2026-10-21 (Covered 30)**
- runbot: exports the commit with `git archive` (`commit.py:100-136`) and lists modules with
  `git ls-files --with-tree` (`commit.py:69-90`): untracked and ignored files do not exist there. [S, L]
- odoo-ci: runs Odoo on the checkout (`runner._execute`: `tree = root`); `scope.client_modules` lists
  folders on disk. The summary only says "with uncommitted changes". The backlog item "Containers come
  from the working checkout's folders" covers submodule containers only.
- why: a file not `git add`ed (a new `.py` imported in `__init__`, an XML file in the manifest, a whole
  new module) passes locally and fails on runbot at install. That is green where red, and a common mistake.
- fix idea: warn about untracked/ignored files inside module folders and about unpushed commits; let
  `--full` test the `HEAD` export.

### 2. Python environment beyond three packages — high · M (in backlog: "Broader venv check")
- runbot: `pip install -r` on the `requirements.txt` of every repo in the build, the client's included
  (`build.py:1557-1567`; the logs show `-r odoo/requirements.txt`); the default image adds
  `python3-aiosmtpd`, `python3-xmlsec`, `python3-paramiko`, … (`dockerfile_data.xml:65`, `:74`). [S, L]
- odoo-ci: uses the developer's venv as it is and checks three packages (`worker.RUNBOT_TEST_DEPS`).
- why: a missing package makes Odoo *skip* tests, so they pass here and run on runbot. Example:
  `~/odoo-dev/venv-18.0` lacks `aiosmtpd`, so `base` `TestIrMailServerSMTPD` is skipped
  (`test_ir_mail_server_smtpd.py:62`). A package present in the dev venv but not on runbot satisfies a
  client module's `external_dependencies` here, and runbot's install fails. Different package versions
  give different results. All of these can be green where red.
- fix idea: compare with Odoo's and the client's `requirements.txt` plus a snapshot of psxrunbot's
  package list. Also flag skips whose reason is a missing module or binary.

### 3. post_install DB = base install + `-u`, not a fresh install of the head — high · M — **covered for `--full` 2026-10-22 (Covered 33)**
- runbot: a build only has the head sources, so its post_install DB is the head installed from
  scratch. [L/S] On 17.0–19.0, psxrunbot's post_install and JS-suite builds restore the DB of an
  `install_all` build (`-i <client roots>`, no tests) of the head [L, 2026-10-21: `runbot-builds-2026-10-21.md`].
- odoo-ci: the template installs the merge base (`templates.TemplateManager._build`), then
  `runner._prepare` runs `-u <changed>` / `-i <new>`. This happens in every mode, `--full` included.
  Only the at_install part is a fresh install of the head.
- why: on `-u`, `noupdate="1"` data the PR changes is not reloaded, `post_init_hook`s of
  already-installed modules do not run, `migrations/` scripts run (never on runbot), and removed fields
  stay as columns. post_install tests can then pass or fail where runbot does the opposite, and this
  weakens the "`--full` = runbot" promise.
- fix idea: for `--full`, build the post_install DB from a template keyed on the head tree.

### 4. Excluded tests are a static snapshot — medium · S (in backlog: "Excluded tests drift")
- runbot: every known error with `test_tags` adds `-<tag>` within its min/max version, and is dropped
  for a bundle that contains the fixing PR (`build_error.py:662-689`, `build_config.py:829-835`). [S, L]
- odoo-ci: `DEFAULT_EXCLUDE_TESTS`, a snapshot of 2026-10-21 for 16.0–19.0 (16.0 from 2026-10-01) [L:
  `runbot-builds-2026-10-21.md`, which also says how to refresh it].
- why: a test psxrunbot started excluding fails here (red where green; usually labelled `baseline`).
  A test it re-enabled is skipped here: green where red when the PR breaks it.

### 5. Test failures are matched to the base branch on identity alone — medium · S — **covered 2026-10-22 (Covered 31)**
- runbot: keys errors by (message fingerprint, canonical test tag) (`build_error.py:825-828`). [S]
- odoo-ci: `scheduler.label_against` labels a `fail`/`error` result `baseline` when the same test fails
  on base, whatever the message.
- why: a test the PR breaks in a new way is shown as "not yours". Runbot is red either way, but the
  developer is told to ignore it.

### 6. Load-induced flakiness — medium · M (in backlog: flaky label/retry, Phase 5)
- runbot: one Odoo process per container with a CPU quota (`container.py:296-306`,
  `build_config.py:627-630`). [S]
- odoo-ci: N workers, the at_install part and their Chromes share one machine (`runner._run_tests`).
- why: tour step timeouts that runbot does not have (parity run 1: `auth_totp` `TestTOTP`). Red where
  green, labelled `new`.

### 7. design-themes on the addons path — low · S
- runbot: psxrunbot's `--addons-path` has no design-themes [L].
- odoo-ci: `sources.Snapshot.addons_dirs` adds it whenever it is configured, and `config init` configures it.
- why: a client module that depends on a `theme_*` module installs here and fails on runbot (green
  where red). None of the 18 repos in `~/Dev/custom` do.

### 8. Browser and report toolchain not checked — low · S
- runbot: the default image pins Chrome `150.0.7871.114`, wkhtmltopdf `0.12.6.1` (patched Qt) and
  `rtlcss`, and installs fonts (`dockerfile_data.xml:65`, `78-89`, `108-113`, `135-144`). [S; psxrunbot's image may differ]
- odoo-ci: only checks that a Chrome exists (`doctor.check_chrome`).
- why: the Chrome version can change JS suite and tour results. Without `rtlcss`, RTL bundles are not
  converted and their rtlcss WARNINGs (yellow on runbot) never appear. Tests that force PDF rendering
  depend on wkhtmltopdf. Rare.

### 9. Template builds are not checked for stray tracebacks or warnings — low · S — **covered 2026-10-22 (Covered 32)**
- runbot: an install step's tracebacks and WARNINGs colour the build (`build_config.py:1412-1447`).
- odoo-ci: `templates.install_warnings` turns ERROR records into run warnings; printed tracebacks and
  WARNINGs of the template build are ignored.
- why: only the base revision is affected, so this matters little for the PR's verdict.

### 10. Timeouts and resource limits differ — low · S
- runbot: the step is killed when its wall time exceeds min(step `cpu_limit` (default 3600), `runbot_timeout`
  (default 10000)) (`build.py:1060-1066`); CPU `ulimit`, `shm_size=128m`, optional memory limit
  (`container.py:293-303`). psxrunbot's values are unknown [?]; its post_install builds ran 119 min.
- odoo-ci: 6 h per process (`run_timeout`), in parallel.
- why: odoo-ci cannot predict a `killed` runbot build (green where red only for a suite near the limit).

### 11. Duplicate module names are silent — low · S
- runbot: logs a WARNING per duplicated module name, which turns the build yellow (`build.py:1297-1311`). [S]
- odoo-ci: `manifest.scan_addons` keeps the first one silently (same order as runbot).
- why: a client module that shadows a standard one is yellow on runbot only.

### 12. Log size limit — low · S
- runbot: a step log over 500 MB is red (`build_config.py:1393-1401`, `common.py:22`). [S]
- odoo-ci: no limit. A runaway logging loop is red on runbot only.

### 13. Lint and static checks — low (unsure) · M (semgrep in backlog, lower priority)
- runbot: can run Odoo's `test_lint` module (pylint, eslint, manifest checks; example in
  `documentation/dynamic_config.md`) and semgrep on added lines with commit/file limits
  (`build_config.py:1578-1593`, `1819-1880`). [S]
- psxrunbot: a `precommit` build runs `pre-commit run --all-files` when the client repo has a
  `.pre-commit-config.yaml`, and skips otherwise (17.0 build 806585, 2026-10-21) [L]. No `test_lint` or
  semgrep build seen.
- odoo-ci: none. None of the 18 client repos in `~/Dev/custom` has a pre-commit config (2026-10-21), so
  nothing is lost today (backlog).

### 14. Python version and locale — low · S
- runbot: Python 3.12 [L], `LANG=C.UTF-8` (`dockerfile_data.xml:44-49`) [S].
- odoo-ci: the venv's Python (doctor prints it but does not compare) and the user's locale.
- why: deprecation WARNINGs (yellow) and behaviour can differ by Python version; mostly matters for
  16.0/17.0 venvs.

### 15. psxrunbot's `.odoorc` defaults are unknown — low (unknown) · S
- runbot: every step's config starts from `runbot.runbot_default_odoorc` (`build.py:1226-1236`). [?]
- odoo-ci: Odoo's defaults plus its own flags.
- why: an option set there that changes test behaviour would be missed. Check one build's `.odoorc`.

### 16. psae-internal as a trigger dependency — low · S (in backlog: "odoo-ci mode matching that fix")
- runbot: a dependency repo is checked out at its branch head (`repo.py` `dependency_ids`), not at the
  commit the client pins. [S; only if psxrunbot adopts it]
- odoo-ci: `submodules = true` mounts the pinned submodule commit.

### 17. Coverage, stats and faketime — low · S–M (stats in backlog, lower priority)
- runbot: optional coverage step (`build_config.py:783-791`, `1286-1306`), per-module stats such as
  query counts (`build_config.py:1539-1570`), `faketime` per build (`build.py:1569-1596`). None of these
  change the colour; whether psxrunbot enables them is unknown [?].
- odoo-ci: none.

## Deliberately not replicated

- **Running only the affected tests** (spec §5, fast mode is the default): runbot always runs the whole
  closure; `--full` is the safety net before review.
- **Parallel shards on cloned DBs** (spec §7) instead of one process per build: test order and shared
  state differ. Parity run 2 still matched runbot exactly (91 of 91 failures).
- **One run instead of two builds** (spec §6): the at_install part runs beside the workers; yellow is
  reported once per run.
- **at_install outside `--full` covers only the selected modules' closure** (guide, 2026-10-15 handoff):
  a full fresh install on every fast run would cost minutes; `--full` installs every client module.
- **Stopping at an install failure** (spec "Error handling", Step 0 alan#44): runbot goes on to test a
  half-installed DB (157 `base` errors); odoo-ci reports the install traceback only.
- **Testing the working tree, uncommitted changes included** (spec §5): this is the fast loop (but see
  Missing 1 for the warning it lacks).
- **The developer's venv and Chrome instead of runbot's Docker image** (spec §1): odoo-ci warns about
  differences instead of isolating (Missing 2 and 8 are about the warnings).
- **`submodules = true`** (spec §1): a deliberate opt-out of runbot's behaviour for repos whose runbot
  provides the submodule.
- **Baseline labels instead of runbot's known-error database** (spec §10): runbot's list is not
  imported; failures are compared with a full run of the base branch.
- **Upgrade tests** (`_run_test_upgrade`, `build_config.py:1106-1142`; restore an older dump, `-u all`,
  check module states): spec "Out of v1" (also in backlog, lower priority).
- **Builds against Odoo master** (Step 0: forward-compatibility only, the client modules are not
  installable there): out of scope.
- **A planned `flaky` label** (spec §10, Tours): runbot never retries. A test that passes on retry must
  stay visible, because runbot shows it red.
