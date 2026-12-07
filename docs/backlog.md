# Backlog

Items deferred on purpose, with where they came from. Planned phases (spec "Delivery phases") are not repeated here.

## Setup and configuration
- **Venv parity beyond the requirements.** Runs and doctor compare the venv with every `requirements.txt` and runbot's test packages; doctor also checks runbot's image packages (with `rl-renderPM` beside reportlab 4) and system tools (`faketime`, `ocrmypdf`) (sweep 5, 2026-10-23). Left: the venv's Python version is not compared with the image's (psxrunbot logs name the Docker tag, `odoo:Docker18`, not its Python).

## Runbot parity (from `docs/measurements/runbot-coverage.md`, 2026-10-20)
- **Watch the post_install `/module` list.** psxrunbot now passes `/<module>` for every module on the addons path (no effect today). If it switches to runbot's `keep_modified_modules` filter, runbot stops testing unmodified modules and odoo-ci's `--full` tests more than runbot. Check the command line when refreshing the excluded tests. (2026-10-21)

## Selection
- Rule (d)'s view-wide test list stays hard-coded (`selector.VIEW_WIDE_TESTS`, 2026-10-23): `base:TestInvisibleField` finds views by a type/arch domain, and other base tests search every view only to scope their own check, so no static pattern picks it without false positives. Add a version's test there when Odoo adds one.
- **Cross-module test base classes.** `index._test_classes` resolves bases within one module only: tags and model mentions inherited from a base class in another module are not followed, and a class whose tests all come from such a base is not indexed (`has_tests`), so `testspec.at_install_specs` can drop a module-level spec that does select at_install tests (class specs are safe; none found in `~/Dev/custom`). (2026-10-07, 2026-10-15) Measured 2026-10-23 over every client repo in `~/Dev/custom` (16.0–19.0): 9 test classes without their own `@tagged` inherit a base from another module, and 1 of those bases is tagged (`pos_restaurant:TestFrontendCommon`, inherited by a common class of psae-internal): not worth a cross-module index pass yet.

## at_install part (fresh database)
- Kept as decided (sweep 4, 2026-10-23): `-m` runs run the at_install tests of new/changed modules only (every named module would add a fresh install to each module run); `failed`/`tags` on a dirty tree run only their specs (the next fast run covers the changed modules).

## Errors and warnings (runbot parity)
- WARNING lines printed outside logging: not needed. Runbot's `_check_warning` matches WARNING *log lines* only (`build_config.py`); everything else odoo-ci now covers (sweep 1, 2026-10-23). Left: a traceback printed with `traceback.print_exc()` (no hook sees it) names no test.

## Docs and housekeeping
- Starlette deprecation warning from `fastapi.testclient` in the test suite (third-party; revisit when upgrading). (Task 10)

## From the runbot source (2026-10-13)
Read from a local clone of `odoo/runbot` (`~/Dev/.other/runbot`, branch 19.0 at `1fc0440c`). psxrunbot's database-side settings (configs, known errors, `.odoorc`) are not in it. Paths below are in that repo.
- **Excluded tests drift.** `DEFAULT_EXCLUDE_TESTS` is a snapshot (2026-10-21; 16.0 from 2026-10-01); `odoo-ci config exclusions <build log>` (sweep 5, 2026-10-23) prints a build's current list. Left: refresh the built-in lists from recent builds now and then.
- Lower priority: upgrade testing (restore an older-version dump, `-u all --upgrade-path`, then check no module is left outside installed/uninstalled/uninstallable; `_run_test_upgrade`); lint on added lines only (`_run_semgrep`).
- Per-module stats (`runbot.build.stat.regex`), done as per-test query counts (2026-10-26): runs list `slower` tests (×1.1 and +20 queries against the labelling baseline; `docs/measurements/query-counts.md`). Left: setUpClass counts are not compared (the noisiest part, and client setup is rarely the regression); at_install tests are not counted (a fast run's fresh database installs fewer modules than the baseline's; not measured); thresholds measured on 18.0 aimshee only (16/17/19 use the same counter); an Odoo update between baseline and run is not excluded beyond what labels already carry over.
- Upgrade testing, dropped (2026-10-26): version-to-version upgrades need Odoo's private upgrade scripts. The base→head update is what fast runs already do (`_prepare`: base template + `-u <changed>`), and runbot's module-state check adds nothing there: Odoo 16–19 log an ERROR for modules left `to install`/`to upgrade` and for installed modules missing from the addons path (`odoo/modules/loading.py`, "Some modules have inconsistent states" / "Some modules are not loaded"), which odoo-ci already reports red; the remaining state, `to remove`, never arises (odoo-ci uninstalls nothing).
- Not adopted: Odoo 18+'s native JSON logs (`--log-config` with `odoo.logging.JSONFormatter`, records carry `test.canonical_tag`). `bootstrap.py` already covers 16–19.

## Submodules
- **psxrunbot cannot provide client submodules.** Runbot exports each repo with `git archive` (`runbot/models/commit.py` `_export`), which leaves submodule directories empty; "submodule" appears nowhere in its code. Of the 56 repos in `~/Dev/custom` with submodules, 26 have a root module that depends on a module only a submodule provides (`base_record_rules`, `pdc_management`, `pos_modifiers`, `psae_credit_limit`, …), so by the code every runbot build of those fails at install. Confirmed on psxrunbot (2026-10-23): build 801228 (psae-al-umnia, `18.0-4860348-product-visibility-ahmn`, addons path `psae-al-umnia,odoo/addons,odoo/odoo/addons,enterprise`) fails its install: "You try to install module psae_product_visibility that depends on module base_record_rules" (in the `psae-internal` submodule). 6 of the 23 local repos with such a dependency are built on psxrunbot. (2026-10-13)
- **The real fix is psxrunbot configuration.** Runbot's way to add a repo's modules is a trigger dependency (like enterprise): register `odoo-ps/psae-internal` (and `odoo-ps/ps-internal-edi`) as repos, add them as dependencies of the client triggers, and set their module filter to `-*` so they are only on the addons path, not installed or tested. Caveat: runbot then picks the dependency's commit by branch (bundle branch or the version's base branch), not the commit the client repo pins. Needs the psxrunbot admins. Client-side alternative that works today: copy the needed modules into the repo root. (2026-10-13)
- **odoo-ci mode matching that fix.** If psxrunbot adopts trigger dependencies, add a setting that mounts `psae-internal` at its version branch head instead of the pinned submodule commit, so local runs test what runbot does. (2026-10-13)

## Deferred from the 2026-10-22 reviews (minors)
- Runs (left after sweep 4, 2026-10-23): `full` reuse still pays `ensure_head` when the head template was evicted; `--full` exports the unused base tree; the first full run indexes every module (27 s cold) and non-full modes parse client modules twice; single-worker runs always clone; carry-over hit rate on a busy branch (measure first); baseline carry-over cannot see modules an update newly brings in.

## Deferred from the 2026-10-23 reviews (sweeps 1–6)
- Impact map: recall not measured on a full traced baseline; `watch` keeps waiting for a baseline held by
  `background_hours` (the pre-push hook stops); a carried reference's `odoo_update` is never cleared.
- `RESULTS_VERSION` stays 3 (sweep 1): a message over 4,000 chars fingerprinted before the head/tail cut reads
  `new` once against an older baseline.
- Pre-commit: `PRE_COMMIT_HOME` (data dir) is never garbage-collected (`pre-commit gc`); doctor's "uncommitted
  path" wording also counts export-ignored files.
- Selection: inherited views without `model` resolve one level only (a chain of model-less views does not); rule
  (g') does not follow models a reported model reads (its lines).

## Deferred from the 2026-10-26 review (slower tests)
- Run lists (`odoo-ci status --json` without an id, the dashboard's polled list) embed each run's whole `slower`
  list; a `slower_count` in lists would be lighter when a hot override makes hundreds of tests slower.
- The CLI summary shows 10 slower tests with no "… N more" line (its header points to `--json`).
- Two same-name classes in two files of one module print the same `module:Class.method` (matching uses `test_id`).

## Fetch job (2026-10-29 review)
- Ctrl-C during `sources fetch --json` prints its hint on stdout.
- a store error mid-job can leave sources pending in a finished job.
- Smaller, from the task reviews: `run_if_idle` returns `current()`, which may already be a newer API job (production
  ignores it); an older job's `record` could overwrite a newer one's results in a microsecond window; a failed
  `Thread.start()` would leave the job `running` until restart; the tick catches only `OdooCiError` around a client
  repo's fetch; `wait_fetch` starts from an empty job, so a restart before the first poll shows no sources.
- Copy and tests: "busy … over 30 s" is hardcoded, not taken from the client timeout; the timeout hint does not quote
  a repo path with spaces; after SIGTERM the group is SIGKILLed as soon as git exits (ssh gets little grace); a zero-
  source config prints "(0 at a time)"; no test checks that a source line prints once, or the probe's `timeout=3`.

## Missing dependencies (2026-10-29 review)
- The message calls any folder holding modules a "submodule", tracked folders such as `vendor/` included (wording
  inherited from the old check): say "folder" unless the path is a gitlink.
- `missing_dependencies` parses every container module's manifest and runs `git ls-tree -r` even when nothing is
  missing; in doctor a broken manifest in a container collapses the repo section into one FAIL.
- Doctor indexes the checkouts' working trees, which may be on another branch than the configured one (plan
  decision 4): a false OK or FAIL is possible; not said in the guide.
- `docs/cli-json.md` does not say `dependencies` appears once per missing module (consumers keying by name lose
  entries).
- The `base branch` and `submodules` doctor fixes do not `shlex.quote` the repo path.
- A run without enterprise configured explains enterprise modules as missing (unknown, or possibly from an
  uninitialized submodule); its text is unchanged, per part D's ruling. Doctor now fails (the `<v> enterprise`
  check), and `doctor --repo` lists what the repo needs beyond odoo and the repo.

## Doctor checks (2026-11-02 review)
- `gitutil.auth_hint`: the shell and daemon generic texts repeat a long common prefix.
- `gitutil.remotes` has no docstring.
- `ls_remote`'s 20 s timeout equals ssh `ConnectTimeout=20`: a connect stall can surface as either error kind
  (both are handled).
- `doctor` imports the private `config._toml_str`.
- A doctor test builds the `gone` config from `tmp_path/"odoo"` before `odoo_checkout` creates the path (works by
  coincidence).
- The submodule fix command's quoting is untested with a path that needs quotes.
- No test for the remote check's `GitError` fallback fix text (no hint).
- `docs/cli-json.md`: the edited line is much longer than its neighbours.
- A missing git binary (`OSError` from `gitutil.git`) escapes the remote pool into one "remotes" FAIL.
- `check_daemon` makes up to three GETs to `/health` (healthy, stale_daemon, health).
- `DaemonClient.health()` is untested for non-200 and non-JSON answers (returns None).
- `test_remote_checks_run_four_at_a_time` is timing-based (`peak == 4`, 0.2 s sleeps): flaky on a very loaded machine.
- Doctor can take ~40 s with no output when the network drops packets (two rounds of 20 s timeouts; 4 at a time
  and 20 s are spec values).

## Config discovery (2026-11-03 review)
- Discovery: a symlink alias may win over the real path, and folder-name rules then read the alias name.
- Discovery: a directory first reached via a deeper symlink spends its depth budget; its real location is then skipped.
- Discovery: a hidden folder that is itself a checkout is yielded (its parents are pruned; harmless).
- `tests/test_layout.py` redefines `MARKERS` instead of using `layout.MARKERS`; other layout tests use bare `tmp_path` roots (digit-free names today).
- `choose` test recomputes the tie from the scores; no case with unequal non-zero scores.
- Official-URL match is case-sensitive and accepts a local path ending in `odoo/odoo`.
- A remote with several `url` entries resolves to the last.
- `--from` profile checkouts skip the path/branch version-conflict check (the profile's version is trusted).
- No direct test of `python_runs` timeout/OSError branches or of a design-themes-only version.
- The venv command's `--python <venv>/bin/python` quoting relies on shell concatenation, unasserted.
- An odd-shaped `odools.toml` (config not a list) can still raise TypeError/AttributeError with `--from`.
- A broken `~/Dev/odools.toml` is silently ignored as a venv fallback.
- CLI tests assert only substrings of the design-themes line.
- The check-scope test cannot catch `check_remotes` receiving config versions not found this run (only one version).
- `docs/cli-json.md` could say explicitly that a version with `venv` null is listed with `written` false.
- Config versions not found this run get no closing check, silently (as designed).
- The design-themes marker (`theme_common`) misses design-themes 20.0.
- A re-run does not say when the config's path/branch differs from the pick (a check mark means writable, not "in config").
- A configured version whose venv discovery misses exits 2 with no checks.
- JSON has no conflict fields (`others`, `tie`) and no `in_config`.
- A marker tree without `.git` is dropped without a word during the walk.
- The enterprise clone target may already exist when that checkout was skipped.
- The venv command omits runbot's test packages (websocket-client, phonenumbers, pdfminer.six).
- The "next: ... --repo <a client repo>" placeholder is not pasteable (spec text): since part E, `config init` inside a client repo says `next: odoo-ci doctor`; elsewhere the placeholder stays.
- An "also found" odoo checkout whose folder names another version gets no note.

## First run (2026-11-03 review)
- Doctor's next line repeats a check's fix verbatim: the `base branch` and `submodules` fixes (`git -C <root> fetch
  origin`, `… submodule update --init`) do not `shlex.quote` the repo path, so for a path with a space the next line
  does not paste (predates part E; same item as "Missing dependencies (2026-10-29 review)").
- `doctor --repo X` on a repo with no installable module at its root (a WARN) still ends with `next: odoo-ci run
  --repo X`, a run that tests nothing: that WARN could block the run line.

## Excluded tests (2026-11-03 brainstorm)
- **Detect a standard test broken for everyone, locally.** psxrunbot's known-broken tests usually show up as one
  Odoo test failing for several people at once. The local echo may be the same standard test (not a client module)
  failing on the base branch (`baseline` label) in two or more repos of one version, starting with one Odoo update
  ("red on the base branch since the Odoo update"). Not confirmed: read the run history in the store (read-only)
  to see whether past psxrunbot-wide failures appear that way, before building on it.

## User feedback (2026-11-11, psae-algergawi-metals 18.0)
- **Two lanes (foreground / background) (done 2026-12-07).** `docs/superpowers/specs/2026-11-11-two-lanes-design.md`,
  handoff `docs/handoff/2026-12-07-two-lanes-done.md`. Left:
  - **The Q1 measurement**: `scripts/measure_two_lanes.py` on a real client repo (alone, beside a 2-worker and a
    1-worker baseline), results in `docs/measurements/two-lanes.md`; the default becomes `background_workers = 1`
    if the foreground run is more than 15% slower. Not run: the machine was shared while this was built.
  - **`--db_maxconn` for background processes**: only if the measurement's peak of `pg_stat_activity` nears
    `max_connections` (then `doctor` warns too).
  - `odoo-ci status N` / `watch` of a single held background run shows `queued`, not why it waits (the run
    list, `baseline status`, the dashboard and the hook do).
  - One export folder is written by one thread at a time: a foreground run needing the very folder a niced
    export is writing waits for it (no take-over for exports, as templates have). Other folders never wait.
  - The memory start gate is checked once per step (the workers step as a whole, spec Q2's sizing); a
    per-process reservation only if that proves too coarse.
  - Later (spec, "Left to the builder"): `baseline run --background`, more background workers at night,
    shards pulled from a queue, a quick lane for short foreground runs.
- **`web.base.url` (done 2026-12-07).** `project:TestProjectSharingPortalAccess.test_wizard_confirm` (18.0,
  19.0) failed for every client: Odoo writes `http://localhost:<http_port>` when it creates a database, the
  template is installed on the default 8069, workers test on 18069+i, and the test expects
  `config['http_port']`. Runbot never passes `--http-port`: install and tests both run on 8069 in its container.
  Each worker (and retry) clone now gets `http://localhost:<its port>` (`PgAdmin.set_base_url_port`). Left: a
  module that sets `web.base.url` to another `http://localhost:<N>` on purpose is moved to the worker's port
  too (runbot would keep it); any other value is kept.
- **A daemon that dies without its cleanup** (`kill -9`, a crash, OOM) still leaves its Odoo, Chrome and git
  processes running: each runs in its own session. SIGTERM and SIGINT clean up as `/shutdown` does
  (2026-12-07). Also left: a run that ignores the cancel for over 30 s (`Executor.stop`'s join timeout) keeps
  its processes after the daemon exits. A fix: record the process groups in the data dir, kill them at startup.
- **Hot reload of `[general]`.** Not done: `odoo-ci daemon restart --when-idle` covers it (2026-11-11).
- **Untaggable modules with tests.** odoo-ci does not run the post_install tests of a module named
  `psae-x`. They could be selected by class (`:TestClass`, from the static index), at the cost of the same
  class name in other modules. No client module like this has tests today.
