# odoo-ci Step 0 + Phases 1–2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure whether a local runbot is worth it (Step 0), then build the core of `odoo-ci`: a local daemon + CLI that installs a client repo's dependency closure once into a cached template database and runs its Odoo tests (full, changed modules, chosen modules, tags, or previous failures) in parallel workers, with structured, AI-readable results.

**Architecture:** One daemon process (FastAPI on 127.0.0.1) owns a SQLite store, a single-run executor thread and a daily `git fetch` thread. A run resolves the project, exports source snapshots with `git archive` (never touching developer checkouts), builds or reuses a template DB keyed by source commits + client content + scope, clones it, upgrades changed modules, and shards test tags across N Odoo processes. Each Odoo process runs through `bootstrap.py` (stdlib only, inside the project venv), which patches Odoo's test result class to stream NDJSON events. The CLI (`--json` everywhere) is the only client in this plan; agents use it through an `odoo-ci` skill.

**Tech Stack:** Python ≥3.12, uv, FastAPI + uvicorn, httpx, Typer, psycopg 3, SQLite, pytest, git CLI, PostgreSQL, Odoo 16.0–19.0.

**Spec:** `docs/superpowers/specs/2026-10-02-odoo-ci-design.md` (rev 2). Read it before starting.

## Global Constraints

- Python ≥3.12 for odoo-ci itself, always a uv-managed interpreter (`--managed-python`): pyenv builds on dev machines can lack `sqlite3` (the case on this machine's 3.12.3). Odoo code always runs with the project's configured venv python, never odoo-ci's.
- Supported Odoo versions: 16.0–19.0 (`config init` ignores 15.0 and older).
- The tool never modifies developer checkouts: only read-only git commands, `git fetch`, and `git archive`.
- Every database odoo-ci creates or drops starts with `odooci_`; `PgAdmin` refuses any other name.
- Data lives in `~/.local/share/odoo-ci` (`data_dir`), config in `~/.config/odoo-ci/config.toml` (override with `ODOOCI_CONFIG`).
- The daemon binds 127.0.0.1 only; default port 8975.
- No MCP server. Every CLI command supports `--json`; the JSON shapes in `docs/cli-json.md` are a stable contract.
- `bootstrap.py` imports only the standard library at module level (it runs in the project venv).
- Default run mode in this plan is `changed` (tests of changed client modules + client modules depending on them). Phase 3 replaces it with `fast`.
- Commit after every task. Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

### Deliberate deviations from the spec (recorded in Task 4's spec update)
- Source snapshots are `git archive` exports (`data_dir/src/<name>@<sha12>`), not `git worktree`s: same isolation, no bookkeeping inside the developer's `.git`, works for submodules.
- Worker crash → the in-flight test is recorded as `error` and the run as `error`; automatic requeue is deferred to Phase 5 (needs the static index from Phase 3 to know which classes did not run).
- Template GC keeps the `max_templates` (default 6) most recently used templates instead of enforcing a disk cap, and runs automatically after each template build; the `odoo-ci gc` command is deferred.

## Review Focus

1. **Stray ERROR log lines outside any test** (view validation, a cron, a module logging `_logger.error`) — runbot turns the build red on these; odoo-ci must record them as `error` results named `log:<logger>`, not drop them. Pinned in Task 6 (unit + Odoo integration).
2. **`setUpClass` / `tearDownClass` failures** (no `startTest` call, unittest `_ErrorHolder`) — must appear as one `error` result for the class, not vanish. Pinned in Task 6.
3. **A repo shaped like al-gheena-pharma**: branch without a version prefix (`4828617-record-rules-salm`) and an uninitialized submodule — version comes from `.gitmodules`, export warns about the submodule instead of failing. Pinned in Tasks 3 and 4.
4. **A module that fails to install/upgrade** (XML ParseError in a changed or new module) — the run ends `error` with one `install` result carrying the traceback and log tail, never "0 tests, passed". Pinned in Task 9.
5. **Cancel / daemon restart mid-run** — run ends `cancelled`/`aborted`, Odoo process groups are killed, `odooci_run_*` databases are dropped (left-over clones would also block `CREATE DATABASE … TEMPLATE`). Pinned in Tasks 7, 10.

## File Structure

```
odoo-ci/
  pyproject.toml                 # package, deps, pytest markers
  README.md                      # install + usage (Task 13)
  docs/cli-json.md               # stable JSON contract (Task 13)
  docs/measurements/step0.md     # Step 0 results (Task 0.1–0.5)
  skill/odoo-ci/SKILL.md         # agent skill for psae-ai (Task 13)
  src/odoo_ci/
    __init__.py                  # __version__
    errors.py                    # exception hierarchy
    config.py                    # config.toml loading, odools.toml import
    manifest.py                  # manifests, addons index, module containers
    scope.py                     # client modules, dependency closure, dependents
    gitutil.py                   # git CLI wrappers (read, fetch, archive)
    project.py                   # project resolver
    sources.py                   # source snapshots, client tree exports, fetch
    store.py                     # SQLite persistence
    bootstrap.py                 # runs INSIDE the project venv; NDJSON events
    pgdb.py                      # PostgreSQL + filestore ops on odooci_* DBs
    odoo_cmd.py                  # OdooEnv + odoo-bin argument builder
    worker.py                    # spawn one Odoo process, stream events
    templates.py                 # template DB build/reuse/GC
    testspec.py                  # test-tag specs, changed-module mapping
    sharding.py                  # LPT sharding across workers (Task 12), class/method split (Task 12b)
    runner.py                    # executes one run end to end
    client.py                    # HTTP client + daemon autostart
    cli.py                       # Typer CLI
    daemon/__init__.py
    daemon/__main__.py           # `python -m odoo_ci.daemon`
    daemon/app.py                # FastAPI routes
    daemon/executor.py           # queue thread, startup cleanup
    daemon/fetcher.py            # daily git fetch
  tests/
    conftest.py                  # markers, shared fixtures
    helpers.py                   # git repo builders, make_config
    fixtures/addons/odooci_fixture/…      # tiny Odoo module with pass/fail/error/skip tests
    fixtures/addons/odooci_fixture_two/…  # depends on odooci_fixture
    test_*.py
```

---

## Step 0 — Measure before building

No product code. Results go in `docs/measurements/step0.md`. **Stop after Task 0.5 and get the user's go-ahead** before Task 1: the runbot facts can change the design (e.g. which modules runbot installs).

**Measured repo: psae-aimshee rather than al-gheena-pharma.** This differs from the spec. The user supplied a real runbot log for psae-aimshee (Task 0.1). That lets Tasks 0.2–0.3 rebuild **the exact sources of that runbot build** and compare result against result. Runbot names its source folders by **git tree hash**, not commit hash. The three tree hashes in the log resolve to these commits:

| repo | runbot folder (tree) | commit |
|---|---|---|
| psae-aimshee | `6d233525726b` | `8053638` (head of PR #28, `18.0-6527157-manual-vat-ahmn`) |
| odoo 18.0 | `02024715d946` | `2bce6a999c4e` (2026-10-01 08:09 UTC, same day as the build) |
| enterprise 18.0 | `f9deaad59ee6` | `cbe7b36fe9d` (2026-09-30) |

The local `odoo-18.0` / `enterprise-18.0` checkouts are at 2026-09-15, two weeks behind. Step 0 therefore exports the runbot commits with `git archive` into `$M0/src` and never checks anything out. That is also how the product will work (Task 4).

Shared shell variables for Tasks 0.2–0.3 (paste into the shell first):

```bash
export M0=$HOME/.cache/odoo-ci-step0
mkdir -p $M0/src
export PY=/home/odoo/odoo-dev/venv-18.0/bin/python
export MODS=aimshee_gold_lot_costing,psae_barcode_tags,psae_gold_exchange,psae_gold_invoice_vat,psae_tiered_loyalty
export ODOO=$M0/src/odoo ENT=$M0/src/enterprise REPO=$M0/src/psae-aimshee
export EXCL='-.test_unit_desktop[@html_editor/toolbar/should not close cropper while loading media],-.test_unit_mobile[@html_editor/toolbar/should not close cropper while loading media],-/stock/tests/test_report_tours.py:TestStockReportTour.test_context_from_warehouse_filter'
# once: export the runbot's exact sources (read-only git commands; developer checkouts untouched)
for spec in "odoo:/home/odoo/odoo-dev/odoo-18.0:2bce6a999c4e" "enterprise:/home/odoo/odoo-dev/enterprise-18.0:cbe7b36fe9d" "psae-aimshee:/home/odoo/Dev/custom/psae-aimshee:8053638"; do
  IFS=: read name src rev <<< "$spec"
  [ -d $M0/src/$name ] || { mkdir -p $M0/src/$name && git -C $src archive $rev | tar -x -C $M0/src/$name; }
  echo "$name $(git -C $src rev-parse $rev^{tree} | cut -c1-12)"   # must print the runbot folder hash above
done
```

If a commit is missing locally, run `git -C <src> fetch origin` first (a fetch is allowed; it does not touch the working tree).

### Task 0.1: Runbot facts from a real build log

**Files:**
- Create: `docs/measurements/step0.md`

- [ ] **Step 1: Collect the logs.** The user supplied these runbot logs. They are copied to `/home/odoo/Dev/claude-session-recovery/runbot-logs/`, 0.2–21 MB each: grep them, never open one whole.

| file | build | what it is |
|---|---|---|
| `aimshee-pr28-b789451-18.0-at_install.log` | 789451 | psae-aimshee PR #28, at_install build |
| `aimshee-pr28-b789454-18.0-post_install.log` | 789454 | psae-aimshee PR #28, post_install build |
| `aimshee-staging-b789461-master-post_install.log` | 789461 | psae-aimshee `staging`, built against **Odoo master (20.1a1)**, not 18.0 |
| `sharjah-pr116-b790477-18.0-post_install.log` | 790477 | psae-sharjah-government PR #116 (head `fa936df`) |
| `sharjah-pr115-b790471-18.0-post_install.log` | 790471 | psae-sharjah-government PR #115 (head `e97f84e`) |
| `alan-pr44-b788595-19.0-post_install.log` | 788595 | psae-alan-technology-llc PR #44 |
| `alan-pr44-b788593-19.0-at_install.log` | 788593 | psae-alan-technology-llc PR #44, at_install |
| `sharjah-pr116-b790473-18.0-at_install.log` | 790473 | psae-sharjah-government PR #116, at_install |
| `sharjah-pr115-b790467-18.0-at_install.log` | 790467 | psae-sharjah-government PR #115, at_install |
| `aimshee-staging-b789459-master-at_install.log` | 789459 | psae-aimshee `staging`, at_install against Odoo master |

Each log's sources were matched to its PR by comparing the source-folder tree hashes with the GitHub API (2026-10-02).

```bash
cp /home/odoo/Dev/claude-session-recovery/runbot-logs/aimshee-pr28-b789454-18.0-post_install.log $M0/runbot-postinstall.log
cp /home/odoo/Dev/claude-session-recovery/runbot-logs/aimshee-pr28-b789451-18.0-at_install.log $M0/runbot-atinstall.log
```

- [ ] **Step 2: Record the post-install facts.** These were already extracted from the post-install log (2026-10-02). Write them into `docs/measurements/step0.md` as they are:

```markdown
## Runbot facts

### Post-install step — build 789454 (psae-aimshee, PR #28 branch, 2026-10-01)
- Command (Docker, Python 3.12): `python3 odoo/odoo-bin --addons-path psae-aimshee,odoo/addons,odoo/odoo/addons,enterprise -d 789454-18-0-all --test-enable --test-tags "-at_install,<exclusions>" --stop-after-init --log-level=test --max-cron-threads=0`
- **Runbot splits a client branch into separate builds, each with its own database**: an *at_install* build (below) and this *post_install* build. Here the DB is already installed: no `-i`/`-u`, and the tags include `-at_install`, so only post_install tests run. Odoo 16–19 *would* also run at_install tests here without `-at_install` (`odoo/modules/loading.py` runs them when `test_enable and (needs_update or not updating)`). This log does not show how the DB was installed.
- Runbot excludes known-broken tests (18.0) with `-` tags:
  - `-.test_unit_desktop[@html_editor/toolbar/should not close cropper while loading media]`
  - `-.test_unit_mobile[@html_editor/toolbar/should not close cropper while loading media]`
  - `-/stock/tests/test_report_tours.py:TestStockReportTour.test_context_from_warehouse_filter`

  A `-` tag with a `[…]` parameter does not exclude the Python test. It passes a negative filter to the JS (hoot) suite.
- Sources are read-only mounts named by **git tree hash**: odoo `02024715d946` (commit `2bce6a999c4e`), enterprise `f9deaad59ee6` (commit `cbe7b36fe9d`), psae-aimshee `6d233525726b` (commit `8053638`, PR head).
- 119 modules loaded, 67 of them with tests. Result: `67 failed, 24 error(s) of 3320 tests`.
- Wall time 12:03:56 → 13:25:57 = **82 min** in one process. The `odoo.tests.stats` module times add up to 4884 s.
- Failing tests by module: sale_loyalty 72, sale_stock 8, sale_management 4, sale 3, account_avatax_stock 3, mail 2, base 2. The tracebacks point into the client modules `aimshee_gold_lot_costing` (`models/sale_order_line.py` lines 22 and 38) and `psae_tiered_loyalty`, not into the PR's module.
- The PR's own module `psae_gold_invoice_vat` (4 tests, all pass) adds a problem through **`base`**. `TestInvisibleField.test_uncommented_invisible_field` passes, but it logs an ERROR for `<field name="sale_order_id" invisible="1"/>` in `view_sale_order_gold_vat_wizard_form`. That line is not among the 67 + 24 counted results (the FAIL/ERROR lines add up to exactly 91); it is a stray ERROR line, which runbot reports as a build error (Review Focus 1). "Tests of changed modules" would miss it: a generic `base` test checks every view. The log has 3 more stray ERROR lines, from 2 tour failures and an `odoo.http` exception.

### Time by module (runbot `odoo.tests.stats` lines)
| module | tests | s |
|---|---|---|
| web | 95 | 1492 |
| account | 1017 | 909 |
| stock_barcode | 168 | 476 |
| account_accountant | 229 | 262 |
| mail | 286 | 225 |
| account_edi_ubl_cii | 234 | 196 |
| purchase_stock | 161 | 166 |
| sale | 289 | 162 |
| sale_stock | 148 | 122 |
| purchase | 114 | 110 |

### Time by class and by test (gaps between consecutive `Starting …` lines)
| class | s | | test | s |
|---|---|---|---|---|
| web:WebSuite | 979 | | web:WebSuite.test_unit_desktop | 924 |
| web:MobileWebSuite | 445 | | web:MobileWebSuite.test_unit_mobile | 439 |
| stock_barcode:TestPickingBarcodeClientAction | 386 | | web_editor:TestOdooEditor.test_odoo_editor_suite | 103 |
| account_accountant:TestBankRecWidget | 138 | | web:WebSuite.test_qunit_desktop | 51 |
| web_editor:TestOdooEditor | 103 | | account:TestCompanyBranch.test_lock_dates | 44 |
| stock_barcode:TestInventoryAdjustmentBarcodeClientAction | 89 | | account_accountant:TestBankRecWidget.test_tour_bank_rec_widget_ui | 34 |
| purchase_stock:TestStockValuationWithCOA | 81 | | web:TestLogsAssetsGenerateTime.test_logs_assets_generate_time | 32 |
| account:TestAccountMoveReconcile | 74 | | account:TestAccountMoveInInvoiceOnchanges.test_payment_move_state | 24 |
| account:TestAccountMoveInalterableHash | 74 | | mail:TestBusPresence.test_receive_presences_as_portal | 21 |
| account:TestAccountMoveOutInvoiceOnchanges | 72 | | mail:TestBusPresence.test_receive_presences_as_guest | 20 |

### What the timings mean for sharding
- If whole modules are the unit, no worker count can finish before `web` (1492 s ≈ 25 min). An even split over 5 workers would be 4884 / 5 ≈ 977 s.
- Splitting by class and test lowers that floor to `web:WebSuite.test_unit_desktop`, one JS suite of 924 s ≈ 15 min. This is Task 12b.
- Counting test methods is a poor stand-in for duration: web has 95 tests and takes 1492 s; account has 1017 tests and takes 909 s.
- Odoo logs these `module: N tests Xs Q queries` lines at INFO after every test run. With `--log-handler odoo.tests.stats:DEBUG` it logs a "Detailed Tests Report" per class and per test method instead (`odoo/tests/result.py`, `log_stats`).
```

- [ ] **Step 3: Record the at_install facts and the other builds.** These were already extracted (2026-10-02). Append them to `step0.md` as they are:

```markdown
### at_install build — build 789451 (same sources as 789454)
- Command: `python3 odoo/odoo-bin --addons-path psae-aimshee,odoo/addons,odoo/odoo/addons,enterprise -d 789451-18-0-all -i aimshee_gold_lot_costing,psae_barcode_tags,psae_gold_exchange,psae_gold_invoice_vat,psae_tiered_loyalty --test-enable --test-tags "-post_install,<same 3 exclusions>" --stop-after-init --log-level=test --max-cron-threads=0`
- A fresh DB (`init db`) with **demo data** (`base/data/ir_demo_data.xml` is loaded). `-i` names the repo-root client modules only; Odoo pulls in the closure + auto_install: **119 modules**, the same count as the post_install build.
- Every at_install test of every module in the closure runs right after that module installs, so a module only sees what was loaded before it. 2280 tests; install + tests took **8 min** (12:02:55 → 12:10:58); the at_install test time adds up to only 366 s (stock 131 s, stock_account 79 s, base 40 s).
- Result: `2 failed, 0 error(s) of 2279 tests`, both in **standard** `sale_purchase_stock` (`TestSalePurchaseStockFlow.test_cancel_so_with_draft_po`, `test_mto_cancel_reset_to_quotation_and_update`). The traceback ends in client code: `aimshee_gold_lot_costing/models/sale_order_line.py:22` `_compute_stone_value` → `AssertionError: convert amount from unknown currency`. Load order matters: `aimshee_gold_lot_costing` is module 111/119 and `sale_purchase_stock` is 115/119.
- The same 3 exclusions are passed to both builds. The 19.0 (alan) and master builds pass a bare `-at_install` → the exclusions are per version.

### Other builds
- **Staging is also built against Odoo master.** Build 789461 (`789461-master-all`, Odoo 20.1a1) on aimshee `staging` (`f9713f5`, the parent of PR #28) loads only 22 modules, so the 18.0 client modules are not installed. 520 tests, 1 failure (`web` `WebSuite.test_unit_desktop`). It is a forward-compatibility check, out of scope for odoo-ci, and **not** an 18.0 baseline.
- **Master builds install none of the client modules.** In the master at_install build (789459), Odoo logs `The module aimshee_gold_lot_costing has an incompatible version, setting installable=False` for each client module (18.0 manifests on Odoo 20.1). Only 22 standard modules load: 549 at_install tests pass, 520 post_install tests with 1 failure. This is why no 18.0 staging log of aimshee exists to compare against; Task 0.4 gets that baseline locally.
- **Runbot does not mount git submodules.** alan PR #44 (19.0) at_install build 788593 fails before any client module installs: `UserError: You try to install module "alan_account_reports" that depends on module "pdc_management". But the latter module is not available in your system.` `pdc_management` is in the repo's `psae-internal` submodule (branch 19.0, pinned at `8b838645`). But runbot mounts only the repo, odoo and enterprise, and its `--addons-path` is `psae-alan-technology-llc,odoo/addons,odoo/odoo/addons,enterprise`. So every build of this repo fails, whatever the PR changes; PR #44 (paperformat XML) is not the cause.
- **An install failure cascades.** alan's post_install build (788595) then runs on a DB holding only `base` (`loading 1 modules`). 157 of 280 `base` tests error with `NotImplementedError: onchange() is implemented in module 'web'`, in 27 s. odoo-ci must stop at an install failure and report it, not run tests on a half-installed DB (Review Focus 4).
- **sharjah at_install builds** (PR #116 790473 / PR #115 790467): 211 / 186 modules, 24 client modules passed to `-i`, `0 failed, 26 error(s) of 2326` / `1 failed, 14 error(s) of 2298`, 11.5 / 10 min. 12 failing classes are shared (`hr_work_entry_holidays`, `planning_holidays`, `planning_contract`, `hr_holidays_contract_gantt`), all `IndexError: string index out of range`, from `sharjah_hr_holidays/models/hr_employee.py:25`. PR #116 adds 12 more in the payroll stack (same error; in scope only on staging). PR #115 adds 1 of its own (Task 0.4).
- **sharjah PR #116 / #115 post_install** (18.0, odoo `8c0aa46c49ab`, enterprise `2d2f00c18e60` trees): 211 / 186 modules, `40 failed, 52 error(s) of 3306` / `36 failed, 28 error(s) of 3264`, **119 / 116 min**. Failures by test are analysed in Task 0.4. Time by module (PR #116): website 1961 s, web 1613 s, account 808 s, account_reports 370 s, website_slides 313 s; total 7092 s. By class: web:WebSuite 1000 s (test_unit_desktop 997 s), website:TestUi 827 s, website:TestSnippets 632 s, web:MobileWebSuite 459 s.
- Timing caveat: tests that freeze the clock (freezegun) log fake timestamps (2020-12-01 …), so the gaps between `Starting …` lines are only rough. Task 0.3 uses Odoo's own per-test stats report instead.
```

- [ ] **Step 4: Commit**

```bash
cd /home/odoo/Dev/odoo-ci
git add docs/measurements/step0.md
git commit -m "Step 0: runbot facts

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 0.2: Time the template install

**Files:**
- Modify: `docs/measurements/step0.md`

- [ ] **Step 1: Install the scope once, no tests**

```bash
dropdb --if-exists odooci_m0_tpl
cd $ODOO && /usr/bin/time -f "%e s elapsed, %M KB max RSS" \
  $PY odoo-bin -d odooci_m0_tpl --addons-path=$REPO,$ODOO/addons,$ENT \
  --data-dir $M0/data -i $MODS --stop-after-init --no-http --max-cron-threads 0 \
  --logfile $M0/install.log 2> $M0/install.time
cat $M0/install.time
```

Expected: last line like `400 s elapsed, …` (runbot's install *with* at_install tests took 8 min). If it exits non-zero, read `tail -50 $M0/install.log` and record the error (it is a finding, not a blocker).

- [ ] **Step 2: Record size and module count**

```bash
psql -Atc "select count(*) from ir_module_module where state='installed'" odooci_m0_tpl
psql -Atc "select pg_size_pretty(pg_database_size('odooci_m0_tpl'))" postgres
du -sh $M0/data/filestore/odooci_m0_tpl
grep -c " ERROR " $M0/install.log
time createdb -T odooci_m0_tpl odooci_m0_clone && dropdb odooci_m0_clone
```

Write under `## Template install`: elapsed seconds, installed module count, DB size, filestore size, ERROR count and clone time. Runbot loaded 119 modules for the same sources. A different count means the scope rule (closure + auto_install) or the demo flag is off: record which modules differ.

- [ ] **Step 3: Replay runbot's at_install build.** Same command as runbot build 789451, on a fresh DB:

```bash
dropdb --if-exists odooci_m0_ati
cd $ODOO && /usr/bin/time -f "%e s elapsed" -o $M0/atinstall.time \
  $PY odoo-bin -d odooci_m0_ati --addons-path=$REPO,$ODOO/addons,$ENT \
  --data-dir $M0/data -i $MODS --test-enable --test-tags "-post_install,$EXCL" \
  --stop-after-init --max-cron-threads 0 --http-interface 127.0.0.1 --http-port 18069 \
  --logfile $M0/atinstall.log
cat $M0/atinstall.time
grep -E "tests when loading database" $M0/atinstall.log
grep -hE " (FAIL|ERROR): " $M0/atinstall.log | sed -E 's/.* (FAIL|ERROR): /\1 /' | sort -u
dropdb odooci_m0_ati; rm -rf $M0/data/filestore/odooci_m0_ati
```

Expected: about 8 min and `2 failed, 0 error(s) of 2279 tests`, with the same two `sale_purchase_stock` failures as runbot (Task 0.1). Write under `## at_install build`: elapsed time against Step 1's install without tests (the cost of the at_install tests), the result line, and any difference from runbot.

- [ ] **Step 4: Commit** (same command as Task 0.1 Step 4, message `Step 0: template install timing`).

### Task 0.3: Time the full suite on 5 parallel workers

**Files:**
- Modify: `docs/measurements/step0.md`

- [ ] **Step 1: Split installed modules into 5 groups by expected duration.** A module's weight is its runbot time from the post-install log (Task 0.1). A module not in that log falls back to `0.5 + 2 × test methods`. The test-count heuristic alone would put `web` (95 tests, 1492 s) among the light modules.

```bash
psql -Atc "select name from ir_module_module where state='installed' order by name" odooci_m0_tpl > $M0/installed.txt
$PY - <<'EOF'
import os, pathlib, re
m0 = pathlib.Path(os.environ["M0"])
runbot = {m: float(s) for m, s in re.findall(r"odoo\.tests\.stats: (\w+): \d+ tests ([\d.]+)s",
                                             m0.joinpath("runbot-postinstall.log").read_text(errors="ignore"))}
dirs = [pathlib.Path(os.environ[k]) for k in ("REPO",)] + [pathlib.Path(os.environ["ODOO"]) / "addons", pathlib.Path(os.environ["ODOO"]) / "odoo" / "addons", pathlib.Path(os.environ["ENT"])]
weights = {}
for name in m0.joinpath("installed.txt").read_text().split():
    for d in dirs:
        tests = d / name / "tests"
        if (d / name / "__manifest__.py").exists():
            heuristic = 0.5 + 2 * sum(f.read_text(errors="ignore").count("def test_") for f in tests.rglob("*.py")) if tests.is_dir() else 0.5
            weights[name] = runbot.get(name, heuristic)
            break
bins, loads = [[] for _ in range(5)], [0.0] * 5
for name in sorted(weights, key=lambda n: -weights[n]):
    i = loads.index(min(loads)); bins[i].append(name); loads[i] += weights[name]
for i, b in enumerate(bins):
    m0.joinpath(f"group{i}.txt").write_text(",".join("/" + n for n in b))
    print(i, len(b), round(loads[i]))
EOF
```

Expected: five lines `index module_count weight`. The group holding `web` weighs about 1500 and holds little else. That is expected at module granularity: no group can be lighter than its heaviest module.

- [ ] **Step 2: Run the 5 workers concurrently and sample memory.** The tags mirror runbot's post-install step: `-at_install` plus runbot's exclusions (`$EXCL`). Without `-at_install`, Odoo would also run every at_install test of these modules on the already-installed DB (Task 0.1). `--log-handler odoo.tests.stats:DEBUG` makes each worker log a per-class and per-test time report for Step 4.

```bash
(while sleep 10; do free -m | awk '/Mem/{print $3}'; done > $M0/mem.txt) & MEMPID=$!
start=$(date +%s)
for i in 0 1 2 3 4; do
  dropdb --if-exists odooci_m0_w$i; createdb -T odooci_m0_tpl odooci_m0_w$i
  rm -rf $M0/data/filestore/odooci_m0_w$i; cp -a $M0/data/filestore/odooci_m0_tpl $M0/data/filestore/odooci_m0_w$i
  (cd $ODOO && /usr/bin/time -f "%e" -o $M0/w$i.time $PY odoo-bin -d odooci_m0_w$i \
     --addons-path=$REPO,$ODOO/addons,$ENT --data-dir $M0/data --stop-after-init \
     --max-cron-threads 0 --http-interface 127.0.0.1 --http-port $((18069+i)) \
     --test-enable --test-tags "-at_install,$EXCL,$(cat $M0/group$i.txt)" \
     --log-handler odoo.tests.stats:DEBUG --logfile $M0/w$i.log) &
done
wait $(jobs -p | grep -v $MEMPID) 2>/dev/null; wait
end=$(date +%s); kill $MEMPID
echo "wall: $((end-start)) s"; cat $M0/w*.time; sort -n $M0/mem.txt | tail -1
```

This takes a long time. Runbot's single process took 82 min. Expect at least 25 min here, because the group holding `web` cannot finish faster. Run it when the machine is otherwise idle.

- [ ] **Step 3: Count results**

```bash
grep -h "tests when loading database\|post-tests in\|at-install tests" $M0/w*.log | tail -10
grep -hE " (ERROR|CRITICAL) " $M0/w*.log | grep -cE "(FAIL|ERROR): "
grep -hE " (ERROR|CRITICAL) " $M0/w*.log | grep -vcE "(FAIL|ERROR): "
grep -hE " (FAIL|ERROR): " $M0/w*.log | sed -E 's/.* (FAIL|ERROR): /\1 /' | sort -u > $M0/local-failures.txt
grep -hE " (FAIL|ERROR): " $M0/runbot-postinstall.log | sed -E 's/.* (FAIL|ERROR): /\1 /' | sort -u > $M0/runbot-failures.txt
diff $M0/runbot-failures.txt $M0/local-failures.txt
for i in 0 1 2 3 4; do dropdb odooci_m0_w$i; rm -rf $M0/data/filestore/odooci_m0_w$i; done
```

Write under `## Full suite`:
- wall time;
- per-worker times (their sum ≈ single-process time);
- peak used memory (MB);
- number of test failures and number of ERROR lines outside tests;
- the comparison with runbot (`67 failed, 24 error(s) of 3320 tests`, same sources): the `diff` output, with a likely cause for each difference. Causes to check: demo data, Chrome/tours, the exclusions, timing-dependent tests.

- [ ] **Step 4: Time per module, per class and per test, top 10.** Read the "Detailed Tests Report" that each worker logged at DEBUG. It has one line per key, in the form `<tab>key: 12.34s 567 queries`. A key is `module`, `module.Class` or `module.Class.method`.

```bash
$PY - <<'EOF'
import os, pathlib, re
m0 = pathlib.Path(os.environ["M0"])
levels = {0: {}, 1: {}, 2: {}}  # dots in the key -> {key: seconds}
for log in sorted(m0.glob("w[0-9].log")):
    parts = log.read_text(errors="ignore").split("Detailed Tests Report:\n", 1)
    if len(parts) < 2:
        print("no detailed report in", log.name)
        continue
    for key, secs in re.findall(r"^\t([\w.]+): ([\d.]+)s \d+ queries$", parts[1], re.M):
        level = levels[min(key.count("."), 2)]
        level[key] = level.get(key, 0.0) + float(secs)
total = sum(levels[0].values())
for level, title in ((0, "module"), (1, "class"), (2, "test")):
    print(f"\n| {title} | s | share |\n|---|---|---|")
    for key, secs in sorted(levels[level].items(), key=lambda kv: -kv[1])[:10]:
        print(f"| {key} | {secs:.0f} | {100 * secs / total:.0f}% |")
floors = {t: max(levels[l].values(), default=0) for l, t in ((0, "module"), (1, "class"), (2, "test"))}
print(f"\ntotal {total:.0f} s; even split on 5 workers {total / 5:.0f} s; "
      + "; ".join(f"heaviest {t} {s:.0f} s" for t, s in floors.items()))
EOF
```

Expected: three top-10 tables. Going by runbot (Task 0.1), they should be led by `web` / `web.WebSuite` / `web.WebSuite.test_unit_desktop`. Write the tables and the last line under `## Timing breakdown`, then compare them with runbot's tables: the same leaders, and the local/runbot time ratio for the top 3 modules. End the section with one line: **Task 12b: in scope** if the heaviest module takes longer than the even split on 5 workers, otherwise **not needed**. Runbot's numbers already give 1492 s > 977 s, so it is in scope unless the local run disagrees.

- [ ] **Step 5: Commit** (message `Step 0: full suite timing`).

### Task 0.4: Replay past red PRs against the static rules

**Files:**
- Modify: `docs/measurements/step0.md`

- [ ] **Step 1: Collect the failure lists.** The user supplied four PRs. `gh` shows a red `ci/psxrunbot` check on each (read 2026-10-02):

| PR | branch → base | version | change | psxrunbot build |
|---|---|---|---|---|
| odoo-ps/psae-aimshee#28 (open) | `18.0-6527157-manual-vat-ahmn` → `staging` | 18.0 | new module `psae_gold_invoice_vat` (19 files, +296) | https://psxrunbot.odoo.com/runbot/batch/682795/build/789373 |
| odoo-ps/psae-sharjah-government#116 (merged) | `18.0-4862482-appraisal-grievance-pjhe` → `staging` | 18.0 | new module `sharjah_hr_appraisal_grievance` (17 files, +2090) | https://psxrunbot.odoo.com/runbot/batch/683254/build/790315 |
| odoo-ps/psae-sharjah-government#115 (open) | `18.0-6559490-enhancements-pjhe` → `pre-production` | 18.0 | 29 files in `sharjah_base`, `sharjah_dashboard`, `sharjah_employee_update`, `sharjah_hr`, `sharjah_hr_attendance`, …: fonts/SCSS, report templates, views, a JS widget, models | https://psxrunbot.odoo.com/runbot/batch/683244/build/790290 |
| odoo-ps/psae-alan-technology-llc#44 (merged) | `19.0-6175232-custom-invoice-shob` → `staging` | 19.0 | `report/paperformat.xml` and manifests in `alan_account`, `alan_sale` (4 files, +6 −6) | https://psxrunbot.odoo.com/runbot/batch/682292/build/788264 |

The listed builds are batch parents that ran for 17–150 s; the tests run in child builds. Child logs already supplied: see Task 0.1 Step 1, in `/home/odoo/Dev/claude-session-recovery/runbot-logs/`. All four PRs now have both builds' logs, except an 18.0 build of aimshee `staging`: psxrunbot builds that branch only against master, where the client modules are not installable (Task 0.1). Step 2 gets the aimshee baseline locally instead.

Clone the repos that are not on this machine into `$M0/repos` with `gh repo clone odoo-ps/<repo> $M0/repos/<repo>`.

What the logs already show (preliminary, 2026-10-02). Check each line against the diff in Step 2:
- **aimshee#28** (post_install 67 failed + 24 errors, at_install 2 failed):
  - One problem is caused by the PR, and it is a stray ERROR log line rather than a counted failure: `base` `TestInvisibleField.test_uncommented_invisible_field` (which passes) flags `invisible="1"` on `sale_order_id` in the new wizard view. Rule (a) selects only `psae_gold_invoice_vat`'s own 4 tests, which pass, so **the rules miss it**. Candidate rule (d): an added or changed XML view → `base`'s tests that check every view (grep `$ODOO/odoo/addons/base/tests/test_views.py` for classes that loop over all views).
  - All 91 counted post_install failures/errors and both at_install failures trace into `aimshee_gold_lot_costing` and `psae_tiered_loyalty`, which the PR does not touch → probably baseline. Confirm with the 18.0 staging logs.
- **sharjah#115 vs #116** (64 vs 92 failing tests): **61 fail in both builds**, on two different branches (`pre-production` / `staging` bases) → baseline candidates, not misses. Most trace into `sharjah_hr_holidays/models/hr_employee.py:25`.
  - Only in #116 (31): 27 are in the payroll stack (`hr_payroll*`, `l10n_us_hr_payroll_account`). These modules are in scope only on the staging side (`sharjah_payroll_civilian`; 211 modules vs 186), and they fail in `sharjah_hr_holidays` code the PR does not touch → baseline of `staging`. Three are `calendar` tours, cause unknown (flaky?). One is probably the PR's: `hr_appraisal` tour `test_send_appraisal_request_by_email_flow` cannot find `button[name='action_send_appraisal_request']` — check `sharjah_hr_appraisal_grievance/views/hr_appraisal_views.xml`. That would be rule (b), via `hr.appraisal`.
  - Only in #115 (3), all probably the PR's:
    - `planning` `TestUserAccess.test_user_can_archive_another_employee`: traceback in `sharjah_hr/models/hr_employee.py:185/212`, a file the PR changes → rule (b), via `hr.employee`.
    - `web` `MobileWebSuite.test_qunit_mobile`: 4/347 JS tests fail, and the PR changes a JS widget and SCSS → candidate rule (e): a changed JS/SCSS/asset file → the `web` JS suites.
    - `base` `TestNeutralize.test_10_neutralize`: a neutralize SQL statement references a missing column `sms_sharjah_applicationid` → another `base` all-module check, like (d).
- **sharjah at_install**: every error in both builds is the same `IndexError` from `sharjah_hr_holidays/models/hr_employee.py:25` → baseline. The exception is PR #115's `sharjah_employee_update` `TestHrEmployeeUpdate.test_inverse_work_contact_details` (`'existing@test.com' != 'updated1@test.com'`); the PR changes `sharjah_employee_update/models/hr_employee_update.py` → rule (a) hit.
- **alan#44**: red for a reason unrelated to the PR. The install fails because `pdc_management` lives in the `psae-internal` submodule, which runbot does not mount (Task 0.1). No test signal; count it as "baseline (install)", not as a hit or a miss.

- [ ] **Step 2: For each PR, apply the static rules from spec §5 by hand**

```bash
cd <repo>
git fetch origin
BASE=$(git merge-base origin/<branch> origin/<base>)
git diff --stat $BASE origin/<branch>
git diff $BASE origin/<branch> -- '*.py' | grep -E "^\+.*(_inherit|_name|def (create|write|unlink|_compute)|required=True)"
git diff --name-only $BASE origin/<branch> -- '*.xml' '*.csv'
```

For each failing runbot test, write a row: `test | module | selected by rule? (which rule) | baseline? | miss reason`. The rules:
- (a) tests of changed modules and of client modules that depend on them;
- (b) post_install tests of scope modules that define or `_inherit` a model touched by the diff;
- (c) a high-blast-radius change (create/write/unlink/compute override, new required field, ACL/record rule, manifest depends) → every module touching that model;
- (d), a candidate from aimshee#28: an added or changed view → `base`'s all-view tests.
- (e), a candidate from sharjah#115: a changed JS/SCSS/asset file → the `web` JS suites (`WebSuite`, `MobileWebSuite`), which run every installed module's JS tests;
- (f), also a candidate: a changed `data/neutralize.sql` or a model with `_neutralize` → `base` `TestNeutralize`.

Mark a failure "baseline" when it also fails on the base branch: it is not a miss.

For aimshee#28, check the baseline locally. Its base is `staging` = `f9713f5`, the parent of the PR head. Export it, install it, and run only the PR build's failing tests:

```bash
mkdir -p $M0/src/aimshee-staging && git -C /home/odoo/Dev/custom/psae-aimshee archive f9713f5 | tar -x -C $M0/src/aimshee-staging
STAGING_MODS=aimshee_gold_lot_costing,psae_barcode_tags,psae_gold_exchange,psae_tiered_loyalty
TAGS=$(grep -hE " (FAIL|ERROR): " $M0/runbot-postinstall.log | sed -E 's/.*odoo\.addons\.([a-z_0-9]+)\..* (FAIL|ERROR): (Subtest )?([A-Za-z0-9_]+)\.([A-Za-z0-9_]+).*/\/\1:\4.\5/' | sort -u | paste -sd,)
dropdb --if-exists odooci_m0_stg
cd $ODOO && $PY odoo-bin -d odooci_m0_stg --addons-path=$M0/src/aimshee-staging,$ODOO/addons,$ENT \
  --data-dir $M0/data -i $STAGING_MODS --stop-after-init --max-cron-threads 0 --logfile $M0/stg-install.log
cd $ODOO && $PY odoo-bin -d odooci_m0_stg --addons-path=$M0/src/aimshee-staging,$ODOO/addons,$ENT \
  --data-dir $M0/data --test-enable --test-tags "-at_install,$TAGS" --stop-after-init --max-cron-threads 0 \
  --http-interface 127.0.0.1 --http-port 18069 --logfile $M0/stg-tests.log
grep -E "tests when loading database" $M0/stg-tests.log
grep -hE " (FAIL|ERROR): " $M0/stg-tests.log | sed -E 's/.* (FAIL|ERROR): /\1 /' | sort -u > $M0/stg-failures.txt
comm -13 <(LC_ALL=C sort $M0/stg-failures.txt) <(LC_ALL=C sort $M0/runbot-failures.txt)   # failing on the PR only = not baseline
dropdb odooci_m0_stg; rm -rf $M0/data/filestore/odooci_m0_stg
```

Expected: the `comm` output is empty, meaning all 91 also fail on staging, so they are baseline. The PR's only own problem, the stray ERROR from `TestInvisibleField`, is not in this list: it needs the new module installed. (`$M0/runbot-failures.txt` comes from Task 0.3 Step 3.)

- [ ] **Step 3: Summarize** under `## Replay`: per PR, the hits out of the failing tests the PR caused (baseline failures excluded) with rules (a)–(c) only and with (d)–(f) added, the misses with their reason, and the number of baseline failures.

- [ ] **Step 4: Commit** (message `Step 0: replay of red PRs`).

### Task 0.5: Decision gate

**Files:**
- Modify: `docs/measurements/step0.md`
- Modify (only if facts contradict it): `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`

- [ ] **Step 1: Write `## Decision`** in `step0.md`. Include: template install cost; full-suite wall time on 5 workers; peak memory; the heaviest module, class and test and whether Task 12b is in scope; the replay hit rate with rules (a)–(c) and with (d)–(f); and the recommendation. Recommend (1) building Phase 3 selection as designed if the replay hit rate is high, (2) otherwise shipping Phases 1–2 and treating selection as optional.

- [ ] **Step 2: Reconcile the spec** with the Task 0.1 facts. Any of these that differ from the plan must be fixed before Task 1, in this plan and in the spec: which modules are installed (repo-root modules only? psae-internal modules too?), the demo data default, the test tags used, and the Odoo commit runbot used. The plan's defaults are: repo-root installable modules, Odoo's own demo default per version, tags `/module` per installed module, and the tracked branch head. The post-install log already decides three of these, and each needs a plan change before Task 1. Put each to the user with the default proposed here:
  1. **at_install tests.** Runbot runs them in their own build: a fresh DB, `-i <client modules> --test-tags "-post_install,<exclusions>"`. Every at_install test of the whole closure runs right after its module installs, so it only sees the modules loaded before it. For aimshee that took 8 min for 2280 tests, and 2 **standard** tests (`sale_purchase_stock`) failed because of client code loaded earlier. The post_install build is separate and uses `-at_install`. As written, the plan gets this wrong in two ways:
     - The workers pass `--test-tags /m,…` to a DB that is already installed. Odoo then runs at_install tests too (`loading.py`: `test_enable and (needs_update or not updating)`), with every module installed — not what runbot does.
     - No at_install test runs during an install. The spec (§6) says *prepare* "runs selected at_install tests"; Task 9 does not.

     Proposed default:
     - **Workers** always prefix `-at_install` (Task 9 `_run_tests`), as runbot's post_install build does.
     - **`full` mode** adds an **at_install part** that mirrors runbot's at_install build: a fresh DB at the developer's revision with `-i <client modules> --test-enable --test-tags "-post_install,<exclusions>"`. It is one process, because the tests run in install order. It runs in parallel with the post_install workers (it costs about as long as building a template), records results like a worker with test ids under their module, and drops its DB at the end. An install failure there ends the run as `error` (the alan#44 cascade).
     - **Other modes**: `_prepare` runs the at_install tests of the modules it installs or updates (`-i/-u … --test-enable --test-tags "/m1,/m2,-post_install,<exclusions>"`). A standard module's at_install test broken by client code (like `sale_purchase_stock`) is caught only by `full`; `explain` says so.
     - Code impact: Tasks 7 (`odoo_args`), 9 (`_prepare`, `_run_tests`, a new `_at_install_part`) and the spec §6/§7.
  2. **Exclusions.** Runbot excludes known-broken tests per version (the three 18.0 `-` tags in Task 0.1). Proposed default: an `exclude_tests` list per version in `config.toml`, seeded for 18.0 with those three tags (none for 19.0, whose builds use a bare `-at_install`) and appended to every `--test-tags` odoo-ci passes: workers, the at_install part, `_prepare` (Tasks 1 `VersionConfig` and 9). Otherwise odoo-ci reports failures that runbot hides.
  3. **Odoo commit.** Runbot built against the odoo/enterprise heads of the build day; folders are named by tree hash (Task 0.1). This matches the plan's "tracked branch head + daily fetch". No change is needed, but record it in the spec's assumptions as confirmed.
  4. **Submodules.** Runbot does not mount client-repo submodules (alan: `psae-internal`). Its addons path is the repo root + odoo + enterprise, and `-i` lists only repo-root modules. The plan instead puts submodule module containers on the addons path (spec §1, Tasks 2–4: `module_containers`, `export_tree` with submodules), so a branch that runbot cannot install would install locally and look green. Proposed default: mirror runbot.
     - The addons path is the repo root only (plus odoo/enterprise).
     - Before the template build, if the scope needs a module found only in a submodule, end the run as `error` with one `install` result: `runbot will fail: <module> (needed by <client module>) is only in submodule <path>, which runbot does not mount`.
     - A per-repo `.odoo-ci.toml` `submodules = true` restores today's behaviour for repos where runbot is configured to provide them.
     - Code impact: Tasks 2 (`module_containers`), 4 (`export_tree` keeps submodules only when enabled) and 9, and the spec §1/§4.

     Confirm with the PS runbot owners that this is intended, rather than a runbot config gap to fix on their side.

- [ ] **Step 3: Commit** (message `Step 0: decision`), then **report to the user and wait for go-ahead.**

---

## Phase 1 — Core runner, store, daemon, CLI

### Task 1: Project skeleton and configuration

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/odoo_ci/__init__.py`, `src/odoo_ci/errors.py`, `src/odoo_ci/config.py`
- Create: `tests/conftest.py`, `tests/helpers.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `odoo_ci.errors`: `OdooCiError`, `ConfigError`, `ProjectError`, `ScopeError`, `SourceError`, `GitError`, `TemplateError`, `RunError` (all subclass `OdooCiError`), `RunCancelled(Exception)`.
- Produces: `odoo_ci.config`: `CONFIG_PATH: Path`, `SourceRepo(name: str, path: Path, branch: str)`, `VersionConfig(version: str, venv: Path, sources: dict[str, SourceRepo])` with `.python -> Path`, `PostgresConfig(host, port, user, password)` with `.conninfo(dbname="postgres") -> str` and `.odoo_args() -> list[str]`, `Config(data_dir, workers, daemon_port, http_port_base, run_timeout, max_templates, fetch_interval_hours, postgres, versions)`, `load_config(path=CONFIG_PATH) -> Config`, `config_from_odools(odools_path: Path) -> str`.
- Produces: `tests/helpers.py`: `git(cwd, *args) -> str`, `write_files(root, files: dict[str, str])`, `make_repo(path, files, branch="main") -> Path`, `commit_all(repo, msg) -> str`, `add_origin(repo, bare, branches: list[str])`, `manifest(**fields) -> str`, `make_config(data_dir, versions=None, **overrides) -> Config`.

- [ ] **Step 1: Create the package skeleton**

`pyproject.toml`:

```toml
[project]
name = "odoo-ci"
version = "0.1.0"
description = "Local, change-aware runbot for Odoo PS client repos"
requires-python = ">=3.12"
dependencies = [
    "fastapi>=0.115",
    "uvicorn>=0.30",
    "httpx>=0.27",
    "typer>=0.12",
    "psycopg[binary]>=3.2",
]

[project.optional-dependencies]
dev = ["pytest>=8", "ruff>=0.6"]

[project.scripts]
odoo-ci = "odoo_ci.cli:app"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/odoo_ci"]

[tool.pytest.ini_options]
testpaths = ["tests"]
markers = [
    "pg: needs a local PostgreSQL where the current user can create databases",
    "odoo: needs a real Odoo checkout + venv (ODOOCI_TEST_ODOO, ODOOCI_TEST_VENV)",
]

[tool.ruff]
line-length = 100
```

`.gitignore`:

```
.venv/
__pycache__/
.pytest_cache/
*.egg-info/
dist/
```

`src/odoo_ci/__init__.py`:

```python
"""odoo-ci: a local, change-aware runbot for Odoo PS client repos."""

__version__ = "0.1.0"
```

`src/odoo_ci/errors.py`:

```python
"""Exception hierarchy. Every OdooCiError message is shown to users and agents as-is."""


class OdooCiError(Exception):
    """Base class for expected, user-facing errors."""


class ConfigError(OdooCiError):
    pass


class ProjectError(OdooCiError):
    pass


class ScopeError(OdooCiError):
    pass


class SourceError(OdooCiError):
    pass


class GitError(OdooCiError):
    pass


class TemplateError(OdooCiError):
    pass


class RunError(OdooCiError):
    pass


class RunCancelled(Exception):
    """Raised inside a run when its cancel event is set."""
```

Run: `cd /home/odoo/Dev/odoo-ci && uv sync --extra dev --managed-python --python 3.12`
Expected: creates `.venv`, installs deps, exit 0. Check: `.venv/bin/python -c "import sqlite3"` succeeds.

- [ ] **Step 2: Write test helpers and conftest**

`tests/helpers.py`:

```python
"""Builders for throwaway git repos and configs used across tests."""
from __future__ import annotations

import subprocess
from pathlib import Path

from odoo_ci.config import Config, PostgresConfig, VersionConfig


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return proc.stdout.strip()


def write_files(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def commit_all(repo: Path, msg: str) -> str:
    git(repo, "add", "-A")
    git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


def make_repo(path: Path, files: dict[str, str], branch: str = "main") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", branch)
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "user.name", "test")
    write_files(path, files)
    commit_all(path, "initial")
    return path


def add_origin(repo: Path, bare: Path, branches: list[str]) -> None:
    """Create a bare `origin` for `repo` and push HEAD to each of `branches`."""
    git(bare.parent, "init", "-q", "--bare", bare.name)
    git(repo, "remote", "add", "origin", str(bare))
    for branch in branches:
        git(repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    git(repo, "fetch", "-q", "origin")


def manifest(**fields) -> str:
    data = {"name": "Test", "version": "1.0", "depends": ["base"]}
    data.update(fields)
    return repr(data)


def make_config(data_dir: Path, versions: dict[str, VersionConfig] | None = None, **overrides) -> Config:
    values = dict(
        data_dir=data_dir,
        workers=2,
        daemon_port=18975,
        http_port_base=28069,
        run_timeout=3600,
        max_templates=3,
        fetch_interval_hours=24,
        postgres=PostgresConfig(),
        versions=versions or {},
    )
    values.update(overrides)
    return Config(**values)
```

`tests/conftest.py`:

```python
import os
import shutil
from pathlib import Path

import pytest

# Fixture Odoo modules contain test_*.py files that import odoo: never collect them.
collect_ignore_glob = ["fixtures/*"]


def pytest_collection_modifyitems(config, items):
    have_pg = shutil.which("psql") is not None and os.environ.get("ODOOCI_SKIP_PG") != "1"
    have_odoo = bool(os.environ.get("ODOOCI_TEST_ODOO")) and bool(os.environ.get("ODOOCI_TEST_VENV"))
    for item in items:
        if "pg" in item.keywords and not have_pg:
            item.add_marker(pytest.mark.skip(reason="no local PostgreSQL"))
        if "odoo" in item.keywords and not have_odoo:
            item.add_marker(pytest.mark.skip(reason="set ODOOCI_TEST_ODOO and ODOOCI_TEST_VENV"))


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"
```

- [ ] **Step 3: Write the failing config tests**

`tests/test_config.py`:

```python
from pathlib import Path

import pytest

from odoo_ci.config import config_from_odools, load_config
from odoo_ci.errors import ConfigError

ODOOLS = """
[[config]]
name = "15.0"
odoo_path = "/src/odoo-15.0"
addons_paths = ["/src/odoo-15.0/addons", "/src/enterprise-15.0"]
python_path = "/venvs/venv-15.0/bin/python"

[[config]]
name = "18.0"
odoo_path = "/src/odoo-18.0"
addons_paths = ["/src/odoo-18.0/addons", "/src/enterprise-18.0", "/src/design-themes-18.0"]
python_path = "/venvs/venv-18.0/bin/python"

[[config]]
name = "psae-acme"
odoo_path = "/src/odoo-18.0"
addons_paths = ["/src/odoo-18.0/addons", "/clients/psae-acme"]
python_path = "/venvs/venv-18.0/bin/python"
"""

MINIMAL = '[versions."17.0"]\nvenv = "/v"\n[versions."17.0".sources.odoo]\npath = "/o"\n'


def test_config_from_odools_keeps_supported_version_profiles_only(tmp_path):
    odools = tmp_path / "odools.toml"
    odools.write_text(ODOOLS)
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(config_from_odools(odools))

    cfg = load_config(cfg_path)

    assert list(cfg.versions) == ["18.0"]
    v18 = cfg.versions["18.0"]
    assert v18.venv == Path("/venvs/venv-18.0")
    assert v18.python == Path("/venvs/venv-18.0/bin/python")
    assert {n: (s.path, s.branch) for n, s in v18.sources.items()} == {
        "odoo": (Path("/src/odoo-18.0"), "origin/18.0"),
        "enterprise": (Path("/src/enterprise-18.0"), "origin/18.0"),
        "design-themes": (Path("/src/design-themes-18.0"), "origin/18.0"),
    }


def test_load_config_defaults(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)

    cfg = load_config(path)

    assert cfg.daemon_port == 8975
    assert cfg.http_port_base == 18069
    assert cfg.max_templates == 6
    assert cfg.fetch_interval_hours == 24
    assert cfg.run_timeout == 6 * 3600
    assert 1 <= cfg.workers <= 5
    assert cfg.data_dir == Path("~/.local/share/odoo-ci").expanduser()
    assert cfg.versions["17.0"].sources["odoo"].branch == "origin/17.0"


def test_missing_config_tells_how_to_create_it(tmp_path):
    with pytest.raises(ConfigError, match="odoo-ci config init"):
        load_config(tmp_path / "missing.toml")


def test_version_without_odoo_source_is_rejected(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[versions."18.0"]\nvenv = "/v"\n')
    with pytest.raises(ConfigError, match="sources.odoo"):
        load_config(path)


def test_postgres_settings_feed_odoo_and_psycopg(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[postgres]\nhost = "db"\nport = 5433\nuser = "u"\n' + MINIMAL)

    cfg = load_config(path)

    assert cfg.postgres.odoo_args() == ["--db_host", "db", "--db_port", "5433", "--db_user", "u"]
    info = cfg.postgres.conninfo("x")
    assert "host=db" in info and "dbname=x" in info and "port=5433" in info
```

- [ ] **Step 4: Run tests to verify they fail**

Run: `uv run pytest tests/test_config.py -v`
Expected: FAIL / collection error — `ModuleNotFoundError: No module named 'odoo_ci.config'`.

- [ ] **Step 5: Implement `src/odoo_ci/config.py`**

```python
"""User configuration: ~/.config/odoo-ci/config.toml."""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from psycopg.conninfo import make_conninfo

from .errors import ConfigError

CONFIG_PATH = Path(os.environ.get("ODOOCI_CONFIG", "~/.config/odoo-ci/config.toml")).expanduser()
SUPPORTED_VERSION = re.compile(r"^(1[6-9]|[2-9]\d)\.0$")
SOURCE_PREFIXES = {"enterprise": "enterprise", "design-themes": "design-themes"}


@dataclass(frozen=True)
class SourceRepo:
    name: str
    path: Path
    branch: str


@dataclass(frozen=True)
class VersionConfig:
    version: str
    venv: Path
    sources: dict[str, SourceRepo]

    @property
    def python(self) -> Path:
        return self.venv / "bin" / "python"


@dataclass(frozen=True)
class PostgresConfig:
    host: str | None = None
    port: int | None = None
    user: str | None = None
    password: str | None = None

    def conninfo(self, dbname: str = "postgres") -> str:
        params = {"dbname": dbname, "host": self.host, "port": self.port,
                  "user": self.user, "password": self.password}
        return make_conninfo(**{k: v for k, v in params.items() if v is not None})

    def odoo_args(self) -> list[str]:
        args: list[str] = []
        for flag, value in (("--db_host", self.host), ("--db_port", self.port),
                            ("--db_user", self.user), ("--db_password", self.password)):
            if value is not None:
                args += [flag, str(value)]
        return args


@dataclass(frozen=True)
class Config:
    data_dir: Path
    workers: int
    daemon_port: int
    http_port_base: int
    run_timeout: int
    max_templates: int
    fetch_interval_hours: int
    postgres: PostgresConfig
    versions: dict[str, VersionConfig]


def _default_workers() -> int:
    return max(1, min((os.cpu_count() or 2) // 2, 5))


def load_config(path: Path = CONFIG_PATH) -> Config:
    if not path.exists():
        raise ConfigError(f"no config at {path}; run `odoo-ci config init`")
    try:
        raw = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from e

    versions: dict[str, VersionConfig] = {}
    for version, entry in raw.get("versions", {}).items():
        sources = {
            name: SourceRepo(name, Path(src["path"]).expanduser(), src.get("branch", f"origin/{version}"))
            for name, src in entry.get("sources", {}).items()
        }
        if "odoo" not in sources:
            raise ConfigError(f"{path}: versions.{version} needs a sources.odoo entry")
        if "venv" not in entry:
            raise ConfigError(f"{path}: versions.{version} needs a venv")
        versions[version] = VersionConfig(version, Path(entry["venv"]).expanduser(), sources)

    general = raw.get("general", {})
    pg = raw.get("postgres", {})
    return Config(
        data_dir=Path(general.get("data_dir", "~/.local/share/odoo-ci")).expanduser(),
        workers=int(general.get("workers", _default_workers())),
        daemon_port=int(general.get("daemon_port", 8975)),
        http_port_base=int(general.get("http_port_base", 18069)),
        run_timeout=int(general.get("run_timeout", 6 * 3600)),
        max_templates=int(general.get("max_templates", 6)),
        fetch_interval_hours=int(general.get("fetch_interval_hours", 24)),
        postgres=PostgresConfig(pg.get("host"), pg.get("port"), pg.get("user"), pg.get("password")),
        versions=versions,
    )


def config_from_odools(odools_path: Path) -> str:
    """Build config.toml text from the version profiles in an odools.toml."""
    raw = tomllib.loads(odools_path.read_text())
    lines = [
        "# Generated by `odoo-ci config init`. Edit freely.",
        "[general]",
        "# workers = 5",
        "",
        "[postgres]",
        '# host = "localhost"',
        "",
    ]
    for entry in raw.get("config", []):
        version = entry.get("name", "")
        if not SUPPORTED_VERSION.match(version):
            continue
        venv = Path(entry["python_path"]).parent.parent
        lines += [f'[versions."{version}"]', f'venv = "{venv}"', ""]
        sources = {"odoo": entry["odoo_path"]}
        for addons in entry.get("addons_paths", []):
            for key, prefix in SOURCE_PREFIXES.items():
                if Path(addons).name.startswith(prefix):
                    sources.setdefault(key, addons)
        for key, src_path in sources.items():
            lines += [f'[versions."{version}".sources.{key}]', f'path = "{src_path}"',
                      f'branch = "origin/{version}"', ""]
    return "\n".join(lines)
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `uv run pytest tests/test_config.py -v`
Expected: 5 passed.

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml uv.lock .gitignore src tests
git commit -m "Add package skeleton and configuration

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 2: Manifests, addons index and scope

**Files:**
- Create: `src/odoo_ci/manifest.py`, `src/odoo_ci/scope.py`
- Test: `tests/test_manifest_scope.py`

**Interfaces:**
- Consumes: `odoo_ci.errors.ScopeError`.
- Produces: `odoo_ci.manifest`: `MANIFEST = "__manifest__.py"`, `read_manifest(path: Path) -> dict`, `ModuleInfo(name: str, path: Path, depends: tuple[str, ...], auto_install: bool | tuple[str, ...], installable: bool)`, `module_info(module_dir: Path) -> ModuleInfo`, `is_module(d: Path) -> bool`, `scan_addons(dirs: list[Path]) -> dict[str, ModuleInfo]` (first directory wins), `module_containers(tree: Path) -> list[Path]`.
- Produces: `odoo_ci.scope`: `client_modules(tree: Path, modules: tuple[str, ...] | None = None, exclude: tuple[str, ...] = ()) -> list[str]`, `compute_scope(roots: Iterable[str], index: dict[str, ModuleInfo]) -> list[str]` (sorted, always contains `base`), `dependents(changed: set[str], candidates: Iterable[str], index) -> set[str]`.

- [ ] **Step 1: Write the failing tests**

`tests/test_manifest_scope.py`:

```python
from pathlib import Path

import pytest

from odoo_ci.errors import ScopeError
from odoo_ci.manifest import module_containers, read_manifest, scan_addons
from odoo_ci.scope import client_modules, compute_scope, dependents


def mod(root: Path, name: str, **manifest) -> Path:
    d = root / name
    d.mkdir(parents=True)
    data = {"name": name, "version": "1.0"}
    data.update(manifest)
    (d / "__manifest__.py").write_text(repr(data))
    return d


@pytest.fixture
def std(tmp_path):
    root = tmp_path / "std"
    mod(root, "base", depends=[])
    mod(root, "product", depends=["base"])
    mod(root, "stock", depends=["product"])
    mod(root, "sale", depends=["product"])
    return root


def test_scope_is_dependency_closure_plus_base(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "acme_stock", depends=["stock"])
    index = scan_addons([client, std])
    assert compute_scope(["acme_stock"], index) == ["acme_stock", "base", "product", "stock"]


def test_auto_install_true_needs_all_depends(tmp_path, std):
    mod(std, "sale_stock", depends=["sale", "stock"], auto_install=True)
    client = tmp_path / "client"
    mod(client, "both", depends=["sale", "stock"])
    mod(client, "only_stock", depends=["stock"])
    index = scan_addons([client, std])
    assert "sale_stock" in compute_scope(["both"], index)
    assert "sale_stock" not in compute_scope(["only_stock"], index)


def test_auto_install_list_triggers_on_subset_and_pulls_its_depends(tmp_path, std):
    mod(std, "stock_bridge", depends=["stock", "sale"], auto_install=["stock"])
    client = tmp_path / "client"
    mod(client, "acme", depends=["stock"])
    scope = compute_scope(["acme"], scan_addons([client, std]))
    assert "stock_bridge" in scope and "sale" in scope


def test_missing_dependency_names_the_chain(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "acme", depends=["ghost"])
    with pytest.raises(ScopeError, match="'ghost'.*acme -> ghost"):
        compute_scope(["acme"], scan_addons([client, std]))


def test_not_installable_dependency_is_an_error(tmp_path, std):
    mod(std, "old", depends=["base"], installable=False)
    client = tmp_path / "client"
    mod(client, "acme", depends=["old"])
    with pytest.raises(ScopeError, match="'old'"):
        compute_scope(["acme"], scan_addons([client, std]))


def test_first_addons_dir_wins(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "sale", depends=["base"])
    assert scan_addons([client, std])["sale"].path == client / "sale"


def test_module_without_depends_depends_on_base(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "bare")
    assert scan_addons([client, std])["bare"].depends == ("base",)


def test_client_modules_lists_installable_root_modules(tmp_path):
    client = tmp_path / "client"
    mod(client, "a")
    mod(client, "b", installable=False)
    (client / "docs").mkdir()
    mod(client / "psae-internal", "inner")
    assert client_modules(client) == ["a"]
    assert client_modules(client, modules=("x", "y"), exclude=("y",)) == ["x"]
    assert client_modules(client, exclude=("a",)) == []


def test_module_containers_finds_dirs_holding_modules(tmp_path):
    client = tmp_path / "client"
    mod(client, "a")
    mod(client / "psae-internal", "inner")
    (client / "empty-submodule").mkdir()
    (client / ".git").mkdir()
    assert module_containers(client) == [client / "psae-internal"]


def test_dependents_include_changed_and_transitive_users(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "a", depends=["stock"])
    mod(client, "b", depends=["a"])
    mod(client, "c", depends=["sale"])
    index = scan_addons([client, std])
    assert dependents({"a"}, ["a", "b", "c"], index) == {"a", "b"}
    assert dependents({"product"}, ["a", "b", "c"], index) == {"a", "b", "c"}


def test_bad_manifest_raises_scope_error(tmp_path):
    d = tmp_path / "broken"
    d.mkdir()
    (d / "__manifest__.py").write_text("{'name': ")
    with pytest.raises(ScopeError, match="cannot parse"):
        read_manifest(d / "__manifest__.py")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_manifest_scope.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'odoo_ci.manifest'`.

- [ ] **Step 3: Implement `src/odoo_ci/manifest.py`**

```python
"""Odoo module manifests and addons-directory indexing."""
from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from .errors import ScopeError

MANIFEST = "__manifest__.py"


def read_manifest(path: Path) -> dict:
    try:
        data = ast.literal_eval(path.read_text())
    except (SyntaxError, ValueError) as e:
        raise ScopeError(f"cannot parse {path}: {e}") from e
    if not isinstance(data, dict):
        raise ScopeError(f"cannot parse {path}: not a dict")
    return data


@dataclass(frozen=True)
class ModuleInfo:
    name: str
    path: Path
    depends: tuple[str, ...]
    auto_install: bool | tuple[str, ...]
    installable: bool


def is_module(d: Path) -> bool:
    return (d / MANIFEST).is_file()


def module_info(module_dir: Path) -> ModuleInfo:
    data = read_manifest(module_dir / MANIFEST)
    name = module_dir.name
    depends = tuple(data.get("depends") or ())
    if not depends and name != "base":
        depends = ("base",)
    auto = data.get("auto_install", False)
    auto = tuple(auto) if isinstance(auto, (list, tuple)) else bool(auto)
    return ModuleInfo(name, module_dir, depends, auto, bool(data.get("installable", True)))


def scan_addons(dirs: list[Path]) -> dict[str, ModuleInfo]:
    """Index every module in `dirs`; like Odoo's addons_path, the first directory wins."""
    index: dict[str, ModuleInfo] = {}
    for d in dirs:
        if not d.is_dir():
            continue
        for child in sorted(d.iterdir()):
            if child.name not in index and child.is_dir() and is_module(child):
                index[child.name] = module_info(child)
    return index


def module_containers(tree: Path) -> list[Path]:
    """Sub-directories of a client repo that hold modules (typically git submodules)."""
    return [
        d for d in sorted(tree.iterdir())
        if d.is_dir() and not d.name.startswith(".") and not is_module(d)
        and any(c.is_dir() and is_module(c) for c in d.iterdir())
    ]
```

- [ ] **Step 4: Implement `src/odoo_ci/scope.py`**

```python
"""Which modules a project installs (its scope) and which modules depend on others."""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from .errors import ScopeError
from .manifest import ModuleInfo, is_module, module_info


def client_modules(tree: Path, modules: tuple[str, ...] | None = None,
                   exclude: tuple[str, ...] = ()) -> list[str]:
    """Modules runbot installs for this repo: installable modules at the repo root by default."""
    if modules is not None:
        names = list(modules)
    else:
        names = [d.name for d in sorted(tree.iterdir())
                 if d.is_dir() and is_module(d) and module_info(d).installable]
    return [n for n in names if n not in exclude]


def compute_scope(roots: Iterable[str], index: dict[str, ModuleInfo]) -> list[str]:
    """Dependency closure of `roots` plus every auto_install module it triggers."""
    scope: set[str] = set()

    def add(name: str, chain: list[str]) -> None:
        if name in scope:
            return
        info = index.get(name)
        if info is None or not info.installable:
            raise ScopeError(f"module {name!r} (required by {' -> '.join(chain)}) "
                             "is not available or not installable")
        scope.add(name)
        for dep in info.depends:
            add(dep, [*chain, dep])

    for root in ["base", *roots]:
        add(root, [root])

    changed = True
    while changed:
        changed = False
        for name, info in sorted(index.items()):
            if name in scope or not info.installable or not info.auto_install:
                continue
            trigger = set(info.depends) if info.auto_install is True else set(info.auto_install)
            if trigger <= scope:
                add(name, [name])
                changed = True
    return sorted(scope)


def dependents(changed: set[str], candidates: Iterable[str],
               index: dict[str, ModuleInfo]) -> set[str]:
    """Candidates that are in `changed` or depend on one of them, directly or not."""
    memo: dict[str, bool] = {}

    def hits(name: str, seen: frozenset[str]) -> bool:
        if name in memo:
            return memo[name]
        if name in changed:
            memo[name] = True
            return True
        info = index.get(name)
        if info is None or name in seen:
            return False
        result = any(hits(dep, seen | {name}) for dep in info.depends)
        memo[name] = result
        return result

    return {c for c in candidates if hits(c, frozenset())}
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_manifest_scope.py -v`
Expected: 11 passed.

- [ ] **Step 6: Commit**

```bash
git add src/odoo_ci/manifest.py src/odoo_ci/scope.py tests/test_manifest_scope.py
git commit -m "Add manifest index and scope closure

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 3: Git helpers and project resolver

**Files:**
- Create: `src/odoo_ci/gitutil.py`, `src/odoo_ci/project.py`
- Test: `tests/test_gitutil.py`, `tests/test_project.py`

**Interfaces:**
- Consumes: `read_manifest` (Task 2), `Config` (Task 1), errors.
- Produces: `odoo_ci.gitutil`: `git(repo, *args, check=True) -> str`, `repo_root(path) -> Path`, `rev_parse(repo, ref) -> str | None`, `current_branch(repo) -> str | None`, `merge_base(repo, a, b) -> str`, `is_dirty(repo) -> bool`, `changed_paths(repo, base_sha) -> list[str]`, `submodules(repo, sha) -> list[tuple[str, str]]`, `export_tree(repo, sha, dest) -> list[str]` (warnings), `fetch(repo, ref) -> None` (`ref` like `origin/18.0`), `content_key(repo, sha) -> str`.
- Produces: `odoo_ci.project`: `SETTINGS_FILE = ".odoo-ci.toml"`, `RepoSettings(base_branch, modules, exclude_modules, demo)`, `Project(root: Path, name: str, version: str, base_ref: str, settings: RepoSettings)`, `load_settings(root) -> RepoSettings`, `detect_version(root) -> str`, `resolve_base_ref(root, version, settings) -> str`, `resolve_project(path: Path, cfg: Config) -> Project`.

- [ ] **Step 1: Write the failing git tests**

`tests/test_gitutil.py`:

```python
from odoo_ci.gitutil import (changed_paths, content_key, export_tree, fetch, merge_base,
                             rev_parse)
from tests.helpers import add_origin, commit_all, git, make_repo, manifest, write_files


def test_changed_paths_include_uncommitted_and_untracked(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest(), "b/x.py": "1"})
    base = rev_parse(repo, "HEAD")
    write_files(repo, {"a/models.py": "2"})
    commit_all(repo, "change a")
    write_files(repo, {"b/x.py": "changed"})
    write_files(repo, {"c/new.py": "3"})
    write_files(repo, {"a/__pycache__/models.cpython-312.pyc": "bytecode"})
    assert changed_paths(repo, base) == ["a/models.py", "b/x.py", "c/new.py"]


def test_merge_base_and_fetch_update_only_remote_tracking_refs(tmp_path):
    a = make_repo(tmp_path / "a", {"f": "1"})
    add_origin(a, tmp_path / "origin.git", ["main"])
    b = tmp_path / "b"
    git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), "b")
    b_head = rev_parse(b, "HEAD")
    write_files(a, {"f": "2"})
    new = commit_all(a, "more")
    git(a, "push", "-q", "origin", "HEAD:main")

    fetch(b, "origin/main")

    assert rev_parse(b, "origin/main") == new
    assert rev_parse(b, "HEAD") == b_head
    assert merge_base(b, "HEAD", "origin/main") == b_head


def test_export_tree_includes_initialized_submodules(tmp_path):
    sub = make_repo(tmp_path / "sub", {"inner/__manifest__.py": manifest()})
    parent = make_repo(tmp_path / "parent", {"top/__manifest__.py": manifest()})
    git(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "internal")
    sha = commit_all(parent, "add submodule")

    warnings = export_tree(parent, sha, tmp_path / "out")

    assert warnings == []
    assert (tmp_path / "out/top/__manifest__.py").exists()
    assert (tmp_path / "out/internal/inner/__manifest__.py").exists()


def test_export_tree_warns_about_uninitialized_submodule(tmp_path):
    sub = make_repo(tmp_path / "sub", {"inner/__manifest__.py": manifest()})
    parent = make_repo(tmp_path / "parent", {"top/__manifest__.py": manifest()})
    git(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "internal")
    commit_all(parent, "add submodule")
    git(tmp_path, "clone", "-q", str(parent), "clone")  # no --recurse-submodules
    clone = tmp_path / "clone"

    warnings = export_tree(clone, rev_parse(clone, "HEAD"), tmp_path / "out")

    assert len(warnings) == 1 and "internal is not initialized" in warnings[0]
    assert (tmp_path / "out/top/__manifest__.py").exists()


def test_content_key_ignores_top_level_files_but_not_modules(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest(), "README.md": "x"})
    k1 = content_key(repo, rev_parse(repo, "HEAD"))
    write_files(repo, {"README.md": "changed"})
    k2 = content_key(repo, commit_all(repo, "readme"))
    write_files(repo, {"a/models.py": "1"})
    k3 = content_key(repo, commit_all(repo, "module"))
    assert k1 == k2 != k3
```

Note: tests import `tests.helpers`; add an empty `tests/__init__.py` so that import works.

- [ ] **Step 2: Run to verify failure**

Run: `touch tests/__init__.py && uv run pytest tests/test_gitutil.py -v`
Expected: FAIL — `No module named 'odoo_ci.gitutil'`.

- [ ] **Step 3: Implement `src/odoo_ci/gitutil.py`**

```python
"""Thin wrappers around the git CLI.

Never modifies a working tree: read-only commands, `fetch` and `archive` only.
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

from .errors import GitError


def git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed in {repo}: {proc.stderr.strip()}")
    return proc.stdout.strip()


def repo_root(path: Path) -> Path:
    try:
        return Path(git(path, "rev-parse", "--show-toplevel"))
    except GitError as e:
        raise GitError(f"{path} is not inside a git repository") from e


def rev_parse(repo: Path, ref: str) -> str | None:
    out = git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    return out or None


def current_branch(repo: Path) -> str | None:
    out = git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    return out or None


def merge_base(repo: Path, a: str, b: str) -> str:
    return git(repo, "merge-base", a, b)


def is_dirty(repo: Path) -> bool:
    return bool(git(repo, "status", "--porcelain"))


def changed_paths(repo: Path, base_sha: str) -> list[str]:
    """Paths differing between `base_sha` and the working tree, untracked files included.

    Bytecode is ignored: running Odoo from the working tree writes __pycache__ into it.
    """
    tracked = git(repo, "diff", "--name-only", base_sha).splitlines()
    untracked = git(repo, "ls-files", "--others", "--exclude-standard").splitlines()
    return sorted({p for p in tracked + untracked
                   if p and "__pycache__" not in p.split("/") and not p.endswith(".pyc")})


def submodules(repo: Path, sha: str) -> list[tuple[str, str]]:
    subs = []
    for line in git(repo, "ls-tree", "-r", sha).splitlines():
        meta, path = line.split("\t", 1)
        _mode, kind, obj = meta.split()
        if kind == "commit":
            subs.append((path, obj))
    return subs


def export_tree(repo: Path, sha: str, dest: Path) -> list[str]:
    """Write the files of `repo` at `sha` (and its submodules) into `dest`. Returns warnings."""
    dest.mkdir(parents=True, exist_ok=True)
    archive = subprocess.Popen(["git", "-C", str(repo), "archive", "--format=tar", sha],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    untar = subprocess.run(["tar", "-x", "-C", str(dest)], stdin=archive.stdout, capture_output=True)
    archive.stdout.close()
    err = archive.stderr.read().decode().strip()
    archive.wait()
    if archive.returncode or untar.returncode:
        raise GitError(f"exporting {repo}@{sha[:12]} failed: {err or untar.stderr.decode().strip()}")

    warnings: list[str] = []
    for path, sub_sha in submodules(repo, sha):
        sub_repo = repo / path
        if not (sub_repo / ".git").exists():
            warnings.append(f"submodule {path} is not initialized in {repo}; "
                            "its modules are not available")
            continue
        if rev_parse(sub_repo, sub_sha) is None:
            warnings.append(f"submodule {path} commit {sub_sha[:12]} is missing locally "
                            f"(run `git submodule update` in {repo})")
            continue
        warnings += export_tree(sub_repo, sub_sha, dest / path)
    return warnings


def fetch(repo: Path, ref: str) -> None:
    """`fetch(repo, "origin/18.0")` runs `git fetch origin 18.0`: remote-tracking refs only."""
    remote, _, branch = ref.partition("/")
    if not branch:
        raise GitError(f"{ref!r} is not a remote branch like origin/18.0")
    git(repo, "fetch", "--quiet", remote, branch)


def content_key(repo: Path, sha: str) -> str:
    """Hash of top-level directories and submodule pointers at `sha` (top-level files ignored)."""
    entries = [line for line in git(repo, "ls-tree", sha).splitlines()
               if line.split()[1] in ("tree", "commit")]
    return hashlib.sha256("\n".join(entries).encode()).hexdigest()[:16]
```

- [ ] **Step 4: Run git tests**

Run: `uv run pytest tests/test_gitutil.py -v`
Expected: 5 passed.

- [ ] **Step 5: Write the failing project tests**

`tests/test_project.py`:

```python
import pytest

from odoo_ci.config import SourceRepo, VersionConfig
from odoo_ci.errors import ProjectError
from odoo_ci.project import detect_version, resolve_base_ref, resolve_project, RepoSettings
from tests.helpers import add_origin, git, make_config, make_repo, manifest


def cfg_for(tmp_path, *versions):
    return make_config(tmp_path / "data", {
        v: VersionConfig(v, tmp_path / "venv", {"odoo": SourceRepo("odoo", tmp_path / "odoo", f"origin/{v}")})
        for v in versions
    })


def test_version_from_branch_prefix(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest()}, branch="18.0-123-feature-abc")
    assert detect_version(repo) == "18.0"


def test_version_from_gitmodules_when_branch_has_no_prefix(tmp_path):
    files = {".gitmodules": '[submodule "psae-internal"]\n\tpath = psae-internal\n'
                            '\turl = git@github.com:odoo-ps/psae-internal.git\n\tbranch = 18.0\n',
             "a/__manifest__.py": manifest()}
    repo = make_repo(tmp_path / "r", files, branch="4828617-record-rules-salm")
    assert detect_version(repo) == "18.0"


def test_version_from_manifests_as_last_resort(tmp_path):
    files = {"a/__manifest__.py": manifest(version="17.0.1.0.0"),
             "b/__manifest__.py": manifest(version="17.0.2.0.0")}
    repo = make_repo(tmp_path / "r", files, branch="feature")
    assert detect_version(repo) == "17.0"


def test_version_undetectable_is_an_error(tmp_path):
    repo = make_repo(tmp_path / "r", {"README": "x"}, branch="feature")
    with pytest.raises(ProjectError, match="Odoo version"):
        detect_version(repo)


def test_base_ref_prefers_staging_then_version_branch(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest()}, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["18.0"])
    assert resolve_base_ref(repo, "18.0", RepoSettings()) == "origin/18.0"
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/staging")
    git(repo, "fetch", "-q", "origin")
    assert resolve_base_ref(repo, "18.0", RepoSettings()) == "origin/staging"


def test_base_ref_from_settings_must_exist(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest()}, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["18.0"])
    assert resolve_base_ref(repo, "18.0", RepoSettings(base_branch="18.0")) == "origin/18.0"
    with pytest.raises(ProjectError, match="base branch origin/dev"):
        resolve_base_ref(repo, "18.0", RepoSettings(base_branch="dev"))


def test_resolve_project_reads_settings_and_checks_version_is_configured(tmp_path):
    files = {"a/__manifest__.py": manifest(), ".odoo-ci.toml": 'exclude_modules = ["a"]\ndemo = false\n'}
    repo = make_repo(tmp_path / "psae-acme", files, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])

    project = resolve_project(repo / "a", cfg_for(tmp_path, "18.0"))

    assert project.root == repo and project.name == "psae-acme"
    assert project.version == "18.0" and project.base_ref == "origin/staging"
    assert project.settings.exclude_modules == ("a",) and project.settings.demo is False
    with pytest.raises(ProjectError, match="Odoo 18.0 is not configured"):
        resolve_project(repo, cfg_for(tmp_path, "17.0"))
```

- [ ] **Step 6: Run to verify failure**

Run: `uv run pytest tests/test_project.py -v`
Expected: FAIL — `No module named 'odoo_ci.project'`.

- [ ] **Step 7: Implement `src/odoo_ci/project.py`**

```python
"""Project resolver: turns "I'm in this folder" into everything needed to run its tests."""
from __future__ import annotations

import re
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .errors import GitError, OdooCiError, ProjectError
from .gitutil import current_branch, repo_root, rev_parse
from .manifest import read_manifest

SETTINGS_FILE = ".odoo-ci.toml"
VERSION_IN_BRANCH = re.compile(r"^(?:saas-)?(\d{2}\.\d)(?:$|[-_/])")
VERSION_IN_GITMODULES = re.compile(r"^\s*branch\s*=\s*(?:saas-)?(\d{2}\.\d)\s*$", re.M)
VERSION_IN_MANIFEST = re.compile(r"^(\d{2}\.\d)\.\d+\.\d+")
BASE_CANDIDATES = ("origin/staging", "origin/{version}", "origin/main", "origin/master")


@dataclass(frozen=True)
class RepoSettings:
    base_branch: str | None = None
    modules: tuple[str, ...] | None = None
    exclude_modules: tuple[str, ...] = ()
    demo: bool | None = None


@dataclass(frozen=True)
class Project:
    root: Path
    name: str
    version: str
    base_ref: str
    settings: RepoSettings


def load_settings(root: Path) -> RepoSettings:
    path = root / SETTINGS_FILE
    if not path.exists():
        return RepoSettings()
    try:
        raw = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        raise ProjectError(f"{path}: {e}") from e
    modules = raw.get("modules")
    return RepoSettings(
        base_branch=raw.get("base_branch"),
        modules=tuple(modules) if modules is not None else None,
        exclude_modules=tuple(raw.get("exclude_modules", ())),
        demo=raw.get("demo"),
    )


def detect_version(root: Path) -> str:
    branch = current_branch(root)
    if branch and (m := VERSION_IN_BRANCH.match(branch)):
        return m.group(1)
    gitmodules = root / ".gitmodules"
    if gitmodules.exists() and (m := VERSION_IN_GITMODULES.search(gitmodules.read_text())):
        return m.group(1)
    seen: Counter[str] = Counter()
    for path in root.glob("*/__manifest__.py"):
        try:
            version = str(read_manifest(path).get("version", ""))
        except OdooCiError:
            continue
        if m := VERSION_IN_MANIFEST.match(version):
            seen[m.group(1)] += 1
    if seen:
        return seen.most_common(1)[0][0]
    raise ProjectError(f"cannot tell the Odoo version of {root}: no version in the branch name, "
                       ".gitmodules or module manifests")


def resolve_base_ref(root: Path, version: str, settings: RepoSettings) -> str:
    if settings.base_branch:
        ref = settings.base_branch if "/" in settings.base_branch else f"origin/{settings.base_branch}"
        if rev_parse(root, ref) is None:
            raise ProjectError(f"base branch {ref} (from {SETTINGS_FILE}) not found; run `git fetch`")
        return ref
    tried = [c.format(version=version) for c in BASE_CANDIDATES]
    for ref in tried:
        if rev_parse(root, ref):
            return ref
    raise ProjectError(f"no base branch found in {root} (tried {', '.join(tried)}); "
                       f"set base_branch in {SETTINGS_FILE}")


def resolve_project(path: Path, cfg: Config) -> Project:
    try:
        root = repo_root(path)
    except GitError as e:
        raise ProjectError(str(e)) from e
    settings = load_settings(root)
    version = detect_version(root)
    if version not in cfg.versions:
        raise ProjectError(f'Odoo {version} is not configured; add [versions."{version}"] to your '
                           "config or run `odoo-ci config init`")
    return Project(root, root.name, version, resolve_base_ref(root, version, settings), settings)
```

- [ ] **Step 8: Run all tests**

Run: `uv run pytest -v`
Expected: all tests so far pass (config 5, scope 11, git 5, project 7).

- [ ] **Step 9: Commit**

```bash
git add src/odoo_ci/gitutil.py src/odoo_ci/project.py tests/__init__.py tests/test_gitutil.py tests/test_project.py
git commit -m "Add git helpers and project resolver

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 4: Source snapshots and client tree exports

**Files:**
- Create: `src/odoo_ci/sources.py`
- Modify: `docs/superpowers/specs/2026-10-02-odoo-ci-design.md` (Components §2 wording: exports instead of worktrees)
- Test: `tests/test_sources.py`

**Interfaces:**
- Consumes: `export_tree`, `fetch`, `rev_parse` (Task 3); `Config` (Task 1); `Project` (Task 3); `SourceError`.
- Produces: `odoo_ci.sources`: `SourceRev(name: str, sha: str, path: Path)`, `Snapshot(version: str, revs: dict[str, SourceRev])` with `.odoo_src -> Path`, `.shas() -> dict[str, str]`, `.addons_dirs() -> list[Path]` (odoo/addons, enterprise, design-themes), `.describe() -> str`; `SourceManager(cfg)` with `.current(version) -> Snapshot`, `.export_client_tree(project, sha) -> tuple[Path, list[str]]`, `.fetch_all() -> dict[str, str]` (`"18.0/odoo": "ok" | error`), `.status() -> dict[str, dict[str, dict]]`, `.gc(keep: set[Path]) -> list[Path]`.

- [ ] **Step 1: Write the failing tests**

`tests/test_sources.py`:

```python
import pytest

from odoo_ci.config import SourceRepo, VersionConfig
from odoo_ci.errors import SourceError
from odoo_ci.project import Project, RepoSettings
from odoo_ci.sources import SourceManager
from tests.helpers import add_origin, commit_all, git, make_config, make_repo, manifest, write_files


@pytest.fixture
def setup(tmp_path):
    odoo = make_repo(tmp_path / "odoo", {
        "odoo-bin": "#!/usr/bin/env python3\n",
        "odoo/addons/base/__manifest__.py": manifest(depends=[]),
        "addons/sale/__manifest__.py": manifest(),
    }, branch="18.0")
    add_origin(odoo, tmp_path / "odoo.git", ["18.0"])
    ent = make_repo(tmp_path / "enterprise", {"accountant/__manifest__.py": manifest()}, branch="18.0")
    add_origin(ent, tmp_path / "ent.git", ["18.0"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", odoo, "origin/18.0"),
        "enterprise": SourceRepo("enterprise", ent, "origin/18.0"),
    })})
    return cfg, odoo, ent


def test_current_exports_the_tracked_branch_once(setup):
    cfg, odoo, _ = setup
    sm = SourceManager(cfg)

    snap = sm.current("18.0")

    assert snap.revs["odoo"].sha == git(odoo, "rev-parse", "origin/18.0")
    assert (snap.odoo_src / "odoo/addons/base/__manifest__.py").exists()
    assert snap.addons_dirs() == [snap.odoo_src / "addons", snap.revs["enterprise"].path]
    marker = snap.odoo_src / ".odoo-ci-export.json"
    before = marker.stat().st_mtime_ns
    assert sm.current("18.0").odoo_src == snap.odoo_src
    assert marker.stat().st_mtime_ns == before


def test_local_commits_and_edits_in_the_checkout_do_not_leak(setup):
    cfg, odoo, _ = setup
    write_files(odoo, {"addons/sale/__manifest__.py": "garbage"})
    commit_all(odoo, "local only, not on origin/18.0")
    write_files(odoo, {"addons/sale/dirty.py": "x"})

    snap = SourceManager(cfg).current("18.0")

    assert "garbage" not in (snap.odoo_src / "addons/sale/__manifest__.py").read_text()
    assert not (snap.odoo_src / "addons/sale/dirty.py").exists()


def test_new_upstream_commit_after_fetch_gives_a_new_snapshot(setup, tmp_path):
    cfg, _, _ = setup
    sm = SourceManager(cfg)
    first = sm.current("18.0")
    git(tmp_path, "clone", "-q", "-b", "18.0", str(tmp_path / "odoo.git"), "upstream")
    upstream = tmp_path / "upstream"
    git(upstream, "config", "user.email", "t@example.com")
    git(upstream, "config", "user.name", "t")
    write_files(upstream, {"addons/stock/__manifest__.py": manifest()})
    commit_all(upstream, "upstream change")
    git(upstream, "push", "-q", "origin", "HEAD:18.0")

    assert sm.fetch_all() == {"18.0/odoo": "ok", "18.0/enterprise": "ok"}
    second = sm.current("18.0")

    assert second.odoo_src != first.odoo_src and first.odoo_src.exists()
    assert (second.odoo_src / "addons/stock/__manifest__.py").exists()


def test_missing_tracked_branch_says_how_to_fix(setup):
    cfg, odoo, _ = setup
    cfg.versions["18.0"].sources["odoo"] = SourceRepo("odoo", odoo, "origin/nope")
    with pytest.raises(SourceError, match="odoo-ci sources fetch"):
        SourceManager(cfg).current("18.0")


def test_client_tree_export_reports_and_remembers_submodule_warnings(setup, tmp_path):
    cfg, _, _ = setup
    sub = make_repo(tmp_path / "sub", {"inner/__manifest__.py": manifest()})
    parent = make_repo(tmp_path / "parent", {"top/__manifest__.py": manifest()})
    git(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "internal")
    commit_all(parent, "add submodule")
    git(tmp_path, "clone", "-q", str(parent), "client")
    client = tmp_path / "client"
    project = Project(client, "client", "18.0", "origin/main", RepoSettings())
    sha = git(client, "rev-parse", "HEAD")
    sm = SourceManager(cfg)

    tree, warnings = sm.export_client_tree(project, sha)

    assert (tree / "top/__manifest__.py").exists()
    assert len(warnings) == 1 and "internal is not initialized" in warnings[0]
    assert sm.export_client_tree(project, sha) == (tree, warnings)


def test_gc_removes_unreferenced_exports(setup):
    cfg, _, _ = setup
    sm = SourceManager(cfg)
    snap = sm.current("18.0")

    removed = sm.gc(keep={snap.odoo_src})

    assert snap.revs["enterprise"].path in removed
    assert not snap.revs["enterprise"].path.exists() and snap.odoo_src.exists()


def test_status_reports_tracked_commits(setup):
    cfg, odoo, _ = setup
    status = SourceManager(cfg).status()
    assert status["18.0"]["odoo"]["branch"] == "origin/18.0"
    assert status["18.0"]["odoo"]["sha"] == git(odoo, "rev-parse", "origin/18.0")
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_sources.py -v`
Expected: FAIL — `No module named 'odoo_ci.sources'`.

- [ ] **Step 3: Implement `src/odoo_ci/sources.py`**

```python
"""Source snapshots (exported odoo/enterprise/design-themes trees) and client tree exports.

Exports are `git archive` copies under data_dir, keyed by commit, so nothing the developer
does in their own checkouts (other branches, local edits, unpushed commits) affects a run.
"""
from __future__ import annotations

import json
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .errors import GitError, SourceError
from .gitutil import export_tree, fetch, rev_parse
from .project import Project

MARKER = ".odoo-ci-export.json"


@dataclass(frozen=True)
class SourceRev:
    name: str
    sha: str
    path: Path


@dataclass(frozen=True)
class Snapshot:
    version: str
    revs: dict[str, SourceRev]

    @property
    def odoo_src(self) -> Path:
        return self.revs["odoo"].path

    def shas(self) -> dict[str, str]:
        return {name: rev.sha for name, rev in sorted(self.revs.items())}

    def addons_dirs(self) -> list[Path]:
        dirs = [self.odoo_src / "addons"]
        for name in ("enterprise", "design-themes"):
            if name in self.revs:
                dirs.append(self.revs[name].path)
        return dirs

    def describe(self) -> str:
        return ", ".join(f"{name}@{sha[:8]}" for name, sha in self.shas().items())


class SourceManager:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.src_root = cfg.data_dir / "src"
        self.tree_root = cfg.data_dir / "trees"
        self._lock = threading.Lock()

    def current(self, version: str) -> Snapshot:
        revs: dict[str, SourceRev] = {}
        for name, src in self.cfg.versions[version].sources.items():
            sha = rev_parse(src.path, src.branch)
            if sha is None:
                raise SourceError(f"{name} {version}: {src.branch} not found in {src.path}; run "
                                  "`odoo-ci sources fetch` (or fix the branch in your config)")
            path, _ = self._export(src.path, sha, self.src_root / f"{name}@{sha[:12]}")
            revs[name] = SourceRev(name, sha, path)
        return Snapshot(version, revs)

    def export_client_tree(self, project: Project, sha: str) -> tuple[Path, list[str]]:
        return self._export(project.root, sha, self.tree_root / f"{project.name}@{sha[:12]}")

    def _export(self, repo: Path, sha: str, dest: Path) -> tuple[Path, list[str]]:
        with self._lock:
            marker = dest / MARKER
            if marker.exists():
                return dest, json.loads(marker.read_text())["warnings"]
            partial = dest.with_name(dest.name + ".partial")
            shutil.rmtree(partial, ignore_errors=True)
            try:
                warnings = export_tree(repo, sha, partial)
            except GitError as e:
                shutil.rmtree(partial, ignore_errors=True)
                raise SourceError(str(e)) from e
            (partial / MARKER).write_text(json.dumps({"repo": str(repo), "sha": sha, "warnings": warnings}))
            shutil.rmtree(dest, ignore_errors=True)
            partial.rename(dest)
            return dest, warnings

    def fetch_all(self) -> dict[str, str]:
        results: dict[str, str] = {}
        for version, vc in self.cfg.versions.items():
            for name, src in vc.sources.items():
                try:
                    fetch(src.path, src.branch)
                    results[f"{version}/{name}"] = "ok"
                except GitError as e:
                    results[f"{version}/{name}"] = str(e)
        return results

    def status(self) -> dict[str, dict[str, dict]]:
        return {
            version: {name: {"path": str(src.path), "branch": src.branch, "sha": rev_parse(src.path, src.branch)}
                      for name, src in vc.sources.items()}
            for version, vc in self.cfg.versions.items()
        }

    def gc(self, keep: set[Path]) -> list[Path]:
        removed: list[Path] = []
        with self._lock:
            for root in (self.src_root, self.tree_root):
                if not root.is_dir():
                    continue
                for d in sorted(root.iterdir()):
                    if d not in keep:
                        shutil.rmtree(d, ignore_errors=True)
                        removed.append(d)
        return removed
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_sources.py -v`
Expected: 7 passed.

- [ ] **Step 5: Record the deviation in the spec.** In `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`, Components §2, replace the bullet that starts with "Tests always run from tool-owned `git worktree`s" with:

```markdown
   - Tests always run from tool-owned exports pinned at the snapshot commit
     (`git archive` into `~/.local/share/odoo-ci/src/<repo>@<sha12>`), so local edits or
     other branches checked out in the developer's Odoo folder never affect results.
     (Exports instead of `git worktree`: same isolation, nothing written inside the
     developer's `.git`, and client submodules export the same way.)
```

- [ ] **Step 6: Commit**

```bash
git add src/odoo_ci/sources.py tests/test_sources.py docs/superpowers/specs/2026-10-02-odoo-ci-design.md
git commit -m "Add source snapshots and client tree exports

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 5: SQLite store

**Files:**
- Create: `src/odoo_ci/store.py`
- Test: `tests/test_store.py`

**Interfaces:**
- Produces: `odoo_ci.store`: `TERMINAL = ("passed", "failed", "error", "cancelled", "aborted")`, `Store(path: Path)` with:
  - `upsert_project(root, name, version) -> int`, `active_projects(days=14) -> list[dict]`
  - `create_run(project_id, mode, args: dict) -> int`, `update_run(run_id, **fields)` (fields: `status, phase, head_sha, base_sha, dirty, snapshot, tags_spec, workers, error, started_at, finished_at, warnings`), `add_warning(run_id, message)`, `get_run(run_id) -> dict | None` (keys: all run columns with `args`/`snapshot`/`warnings` decoded, plus `project_root`, `project_name`, `version`, `counts: dict[status, int]`), `list_runs(project_root=None, limit=20) -> list[dict]`, `next_queued() -> int | None`, `abort_unfinished() -> int`
  - `add_result(run_id, result: dict) -> int` (keys from `test_id, module, klass, method, status, duration, message, traceback, log_tail, label, worker, logfile`), `results(run_id, statuses=None) -> list[dict]` (no `traceback`/`log_tail`/`logfile`), `result(result_id) -> dict | None` (all columns), `module_durations(project_id) -> dict[str, float]`
  - `put_template(key, dbname, project_id, status, *, installed=None, snapshot=None, tree=None, build_seconds=None, error=None)`, `get_template(key) -> dict | None` (`installed`, `snapshot` decoded), `touch_template(key)`, `list_templates() -> list[dict]` (most recently used first), `delete_template(key)`
  - `get_meta(key) -> str | None`, `set_meta(key, value: str)`

- [ ] **Step 1: Write the failing tests**

`tests/test_store.py`:

```python
import time

import pytest

from odoo_ci.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "s.sqlite")


def new_run(store, root, mode="full"):
    pid = store.upsert_project(root, root.name, "18.0")
    return pid, store.create_run(pid, mode, {"repo": str(root), "mode": mode})


def fail_result(test_id="odoo.addons.m.tests.t.C.test_b", **extra):
    r = {"test_id": test_id, "module": "m", "klass": "C", "method": "test_b", "status": "fail",
         "duration": 2.0, "message": "boom", "traceback": "TB", "log_tail": "LOG", "worker": 0,
         "logfile": "/w.log"}
    r.update(extra)
    return r


def test_run_lifecycle_counts_and_decoding(store, tmp_path):
    pid, rid = new_run(store, tmp_path / "repo")
    assert store.upsert_project(tmp_path / "repo", "repo", "18.0") == pid
    assert store.next_queued() == rid

    store.update_run(rid, status="running", phase="tests", snapshot={"odoo": "abc"})
    store.add_warning(rid, "w1")
    store.add_warning(rid, "w2")
    store.add_result(rid, {"test_id": "t1", "module": "m", "klass": "C", "method": "test_a",
                           "status": "pass", "duration": 1.5})
    store.add_result(rid, fail_result())

    run = store.get_run(rid)
    assert run["status"] == "running" and run["phase"] == "tests"
    assert run["args"]["mode"] == "full" and run["snapshot"] == {"odoo": "abc"}
    assert run["warnings"] == ["w1", "w2"]
    assert run["counts"] == {"pass": 1, "fail": 1}
    assert run["project_name"] == "repo" and run["project_root"] == str(tmp_path / "repo")
    assert run["version"] == "18.0"
    assert store.next_queued() is None


def test_result_listing_is_light_detail_is_full(store, tmp_path):
    _, rid = new_run(store, tmp_path / "repo")
    store.add_result(rid, {"test_id": "t1", "module": "m", "klass": "C", "method": "a", "status": "pass"})
    store.add_result(rid, fail_result())

    listed = store.results(rid, ["fail", "error"])

    assert [r["test_id"] for r in listed] == ["odoo.addons.m.tests.t.C.test_b"]
    assert "traceback" not in listed[0] and "log_tail" not in listed[0]
    detail = store.result(listed[0]["id"])
    assert detail["traceback"] == "TB" and detail["log_tail"] == "LOG" and detail["run_id"] == rid
    assert store.result(9999) is None


def test_abort_unfinished_only_touches_running_runs(store, tmp_path):
    _, queued = new_run(store, tmp_path / "repo")
    _, running = new_run(store, tmp_path / "repo")
    _, done = new_run(store, tmp_path / "repo")
    store.update_run(running, status="running")
    store.update_run(done, status="passed")

    assert store.abort_unfinished() == 1

    assert store.get_run(queued)["status"] == "queued"
    aborted = store.get_run(running)
    assert aborted["status"] == "aborted" and "daemon stopped" in aborted["error"]
    assert aborted["finished_at"] is not None
    assert store.get_run(done)["status"] == "passed"


def test_update_run_rejects_unknown_fields(store, tmp_path):
    _, rid = new_run(store, tmp_path / "repo")
    with pytest.raises(ValueError, match="bogus"):
        store.update_run(rid, bogus=1)


def test_list_runs_filters_by_project_newest_first(store, tmp_path):
    _, a1 = new_run(store, tmp_path / "a")
    _, b1 = new_run(store, tmp_path / "b")
    _, a2 = new_run(store, tmp_path / "a")
    assert [r["id"] for r in store.list_runs(tmp_path / "a")] == [a2, a1]
    assert [r["id"] for r in store.list_runs(limit=2)] == [a2, b1]


def test_templates_crud_and_lru_order(store, tmp_path):
    pid, _ = new_run(store, tmp_path / "repo")
    store.put_template("k1", "odooci_tpl_k1", pid, "ready", installed=["base"],
                       snapshot={"odoo": "/x"}, tree="/t")
    time.sleep(0.01)
    store.put_template("k2", "odooci_tpl_k2", pid, "ready", installed=["base"])
    time.sleep(0.01)
    store.touch_template("k1")

    assert [t["key"] for t in store.list_templates()] == ["k1", "k2"]
    t1 = store.get_template("k1")
    assert t1["installed"] == ["base"] and t1["snapshot"] == {"odoo": "/x"} and t1["tree"] == "/t"
    store.put_template("k1", "odooci_tpl_k1", pid, "failed", error="nope")
    assert store.get_template("k1")["status"] == "failed"
    store.delete_template("k2")
    assert store.get_template("k2") is None


def test_module_durations_use_latest_non_rerun_run(store, tmp_path):
    pid, full = new_run(store, tmp_path / "repo", "full")
    for module, duration in (("m1", 1.0), ("m1", 2.0), ("m2", 5.0)):
        store.add_result(full, {"test_id": f"{module}-{duration}", "module": module, "status": "pass",
                                "duration": duration})
    changed = store.create_run(pid, "changed", {})
    store.add_result(changed, {"test_id": "x", "module": "m1", "status": "pass", "duration": 10.0})
    rerun = store.create_run(pid, "failed", {})
    store.add_result(rerun, {"test_id": "y", "module": "m1", "status": "pass", "duration": 0.1})

    assert store.module_durations(pid) == {"m1": 10.0, "m2": 5.0}


def test_meta_and_active_projects(store, tmp_path):
    assert store.get_meta("last_fetch") is None
    store.set_meta("last_fetch", "123")
    store.set_meta("last_fetch", "456")
    assert store.get_meta("last_fetch") == "456"
    store.upsert_project(tmp_path / "repo", "repo", "18.0")
    assert [p["name"] for p in store.active_projects()] == ["repo"]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_store.py -v`
Expected: FAIL — `No module named 'odoo_ci.store'`.

- [ ] **Step 3: Implement `src/odoo_ci/store.py`**

```python
"""SQLite persistence for projects, runs, results, templates and daemon metadata."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY,
    root TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    last_used_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    mode TEXT NOT NULL,
    args_json TEXT NOT NULL,
    status TEXT NOT NULL,
    phase TEXT,
    head_sha TEXT,
    base_sha TEXT,
    dirty INTEGER,
    snapshot_json TEXT,
    tags_spec TEXT,
    workers INTEGER,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    test_id TEXT NOT NULL,
    module TEXT,
    klass TEXT,
    method TEXT,
    status TEXT NOT NULL,
    duration REAL,
    message TEXT,
    traceback TEXT,
    log_tail TEXT,
    label TEXT,
    worker INTEGER,
    logfile TEXT
);
CREATE INDEX IF NOT EXISTS results_by_run ON results(run_id, status);
CREATE INDEX IF NOT EXISTS results_by_module ON results(module, run_id);
CREATE TABLE IF NOT EXISTS templates (
    key TEXT PRIMARY KEY,
    dbname TEXT NOT NULL,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    status TEXT NOT NULL,
    installed_json TEXT,
    snapshot_json TEXT,
    tree TEXT,
    build_seconds REAL,
    error TEXT,
    created_at REAL NOT NULL,
    last_used_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

TERMINAL = ("passed", "failed", "error", "cancelled", "aborted")
JSON_COLUMNS = {"args_json": "args", "snapshot_json": "snapshot",
                "warnings_json": "warnings", "installed_json": "installed"}
KEY_TO_COLUMN = {key: column for column, key in JSON_COLUMNS.items()}
RUN_FIELDS = {"status", "phase", "head_sha", "base_sha", "dirty", "snapshot", "tags_spec",
              "workers", "error", "started_at", "finished_at", "warnings"}
RESULT_COLUMNS = ("test_id", "module", "klass", "method", "status", "duration", "message",
                  "traceback", "log_tail", "label", "worker", "logfile")
LIST_COLUMNS = "id, run_id, test_id, module, klass, method, status, duration, message, label, worker"
RUN_SELECT = ("SELECT r.*, p.root AS project_root, p.name AS project_name, p.version AS version "
              "FROM runs r JOIN projects p ON p.id = r.project_id")


def _decode(row: sqlite3.Row) -> dict:
    data = dict(row)
    for column, key in JSON_COLUMNS.items():
        if column in data:
            raw = data.pop(column)
            data[key] = json.loads(raw) if raw is not None else None
    return data


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.executescript(SCHEMA)

    def _query(self, sql: str, params=()) -> list[dict]:
        with self._lock:
            rows = self._db.execute(sql, params).fetchall()
        return [_decode(r) for r in rows]

    def _exec(self, sql: str, params=()) -> int:
        with self._lock:
            return self._db.execute(sql, params).lastrowid

    # projects
    def upsert_project(self, root: Path, name: str, version: str) -> int:
        self._exec("INSERT INTO projects (root, name, version, last_used_at) VALUES (?, ?, ?, ?) "
                   "ON CONFLICT(root) DO UPDATE SET name = excluded.name, "
                   "version = excluded.version, last_used_at = excluded.last_used_at",
                   (str(root), name, version, time.time()))
        return self._query("SELECT id FROM projects WHERE root = ?", (str(root),))[0]["id"]

    def active_projects(self, days: int = 14) -> list[dict]:
        return self._query("SELECT * FROM projects WHERE last_used_at >= ? ORDER BY last_used_at DESC",
                           (time.time() - days * 86400,))

    # runs
    def create_run(self, project_id: int, mode: str, args: dict) -> int:
        return self._exec("INSERT INTO runs (project_id, mode, args_json, status, created_at) "
                          "VALUES (?, ?, ?, 'queued', ?)",
                          (project_id, mode, json.dumps(args), time.time()))

    def update_run(self, run_id: int, **fields) -> None:
        unknown = set(fields) - RUN_FIELDS
        if unknown:
            raise ValueError(f"unknown run fields: {sorted(unknown)}")
        sets, values = [], []
        for key, value in fields.items():
            column = KEY_TO_COLUMN.get(key, key)
            sets.append(f"{column} = ?")
            values.append(json.dumps(value) if column in JSON_COLUMNS else value)
        self._exec(f"UPDATE runs SET {', '.join(sets)} WHERE id = ?", (*values, run_id))

    def add_warning(self, run_id: int, message: str) -> None:
        with self._lock:
            row = self._db.execute("SELECT warnings_json FROM runs WHERE id = ?", (run_id,)).fetchone()
            warnings = [*json.loads(row["warnings_json"]), message]
            self._db.execute("UPDATE runs SET warnings_json = ? WHERE id = ?", (json.dumps(warnings), run_id))

    def _with_counts(self, run: dict) -> dict:
        rows = self._query("SELECT status, COUNT(*) AS n FROM results WHERE run_id = ? GROUP BY status",
                           (run["id"],))
        run["counts"] = {r["status"]: r["n"] for r in rows}
        return run

    def get_run(self, run_id: int) -> dict | None:
        rows = self._query(f"{RUN_SELECT} WHERE r.id = ?", (run_id,))
        return self._with_counts(rows[0]) if rows else None

    def list_runs(self, project_root: Path | None = None, limit: int = 20) -> list[dict]:
        if project_root is None:
            rows = self._query(f"{RUN_SELECT} ORDER BY r.id DESC LIMIT ?", (limit,))
        else:
            rows = self._query(f"{RUN_SELECT} WHERE p.root = ? ORDER BY r.id DESC LIMIT ?",
                               (str(project_root), limit))
        return [self._with_counts(r) for r in rows]

    def next_queued(self) -> int | None:
        rows = self._query("SELECT id FROM runs WHERE status = 'queued' ORDER BY id LIMIT 1")
        return rows[0]["id"] if rows else None

    def abort_unfinished(self) -> int:
        with self._lock:
            cur = self._db.execute(
                "UPDATE runs SET status = 'aborted', phase = NULL, finished_at = ?, "
                "error = 'the daemon stopped during this run' WHERE status = 'running'",
                (time.time(),))
            return cur.rowcount

    # results
    def add_result(self, run_id: int, result: dict) -> int:
        columns = [c for c in RESULT_COLUMNS if c in result]
        placeholders = ", ".join("?" for _ in columns)
        return self._exec(f"INSERT INTO results (run_id, {', '.join(columns)}) VALUES (?, {placeholders})",
                          (run_id, *(result[c] for c in columns)))

    def results(self, run_id: int, statuses: list[str] | None = None) -> list[dict]:
        sql, params = f"SELECT {LIST_COLUMNS} FROM results WHERE run_id = ?", [run_id]
        if statuses:
            sql += f" AND status IN ({', '.join('?' for _ in statuses)})"
            params += list(statuses)
        return self._query(sql + " ORDER BY id", params)

    def result(self, result_id: int) -> dict | None:
        rows = self._query("SELECT * FROM results WHERE id = ?", (result_id,))
        return rows[0] if rows else None

    def module_durations(self, project_id: int) -> dict[str, float]:
        """Total test time per module in the latest full/changed/module run that ran it."""
        rows = self._query(
            """
            SELECT r.module AS module, SUM(r.duration) AS total
            FROM results r
            JOIN (SELECT res.module AS module, MAX(res.run_id) AS run_id
                  FROM results res JOIN runs ru ON ru.id = res.run_id
                  WHERE ru.project_id = ? AND ru.mode IN ('full', 'changed', 'module')
                    AND res.module IS NOT NULL AND res.duration IS NOT NULL
                  GROUP BY res.module) last
              ON last.module = r.module AND last.run_id = r.run_id
            WHERE r.duration IS NOT NULL
            GROUP BY r.module
            """, (project_id,))
        return {r["module"]: r["total"] for r in rows}

    # templates
    def put_template(self, key: str, dbname: str, project_id: int, status: str, *,
                     installed: list[str] | None = None, snapshot: dict | None = None,
                     tree: str | None = None, build_seconds: float | None = None,
                     error: str | None = None) -> None:
        now = time.time()
        self._exec(
            "INSERT INTO templates (key, dbname, project_id, status, installed_json, snapshot_json, "
            "tree, build_seconds, error, created_at, last_used_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET dbname = excluded.dbname, project_id = excluded.project_id, "
            "status = excluded.status, installed_json = excluded.installed_json, "
            "snapshot_json = excluded.snapshot_json, tree = excluded.tree, "
            "build_seconds = excluded.build_seconds, error = excluded.error, "
            "created_at = excluded.created_at, last_used_at = excluded.last_used_at",
            (key, dbname, project_id, status,
             json.dumps(installed) if installed is not None else None,
             json.dumps(snapshot) if snapshot is not None else None,
             tree, build_seconds, error, now, now))

    def get_template(self, key: str) -> dict | None:
        rows = self._query("SELECT * FROM templates WHERE key = ?", (key,))
        return rows[0] if rows else None

    def touch_template(self, key: str) -> None:
        self._exec("UPDATE templates SET last_used_at = ? WHERE key = ?", (time.time(), key))

    def list_templates(self) -> list[dict]:
        return self._query("SELECT * FROM templates ORDER BY last_used_at DESC")

    def delete_template(self, key: str) -> None:
        self._exec("DELETE FROM templates WHERE key = ?", (key,))

    # meta
    def get_meta(self, key: str) -> str | None:
        rows = self._query("SELECT value FROM meta WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def set_meta(self, key: str, value: str) -> None:
        self._exec("INSERT INTO meta (key, value) VALUES (?, ?) "
                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_store.py -v`
Expected: 8 passed.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/store.py tests/test_store.py
git commit -m "Add SQLite store

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 6: bootstrap.py — structured test events from inside Odoo

**Files:**
- Create: `src/odoo_ci/bootstrap.py`
- Create: `tests/fixtures/addons/odooci_fixture/__init__.py`, `__manifest__.py`, `tests/__init__.py`, `tests/test_fixture.py`
- Create: `tests/fixtures/addons/odooci_fixture_two/__init__.py`, `__manifest__.py`, `tests/__init__.py`, `tests/test_two.py`
- Test: `tests/test_bootstrap.py` (unit), `tests/test_bootstrap_odoo.py` (real Odoo; markers `odoo`, `pg`)

**Interfaces:**
- Produces: `odoo_ci.bootstrap` (stdlib only): `parse_test_id(test_id: str) -> dict` (`module`, `klass`, `method`), `Emitter(path: str)` with `.emit(**event)`, `.close()`, `CURRENT: list` (`CURRENT[0]` = running test id or None), `install_hooks(result_cls, emitter)`, `ErrorLogHandler(emitter)`, `main(argv=None) -> int`. Event schema is in the module docstring below; later tasks rely on `start`, `result`, `log_error`, `exit` exactly as written.

- [ ] **Step 1: Create the fixture modules**

`tests/fixtures/addons/odooci_fixture/__manifest__.py`:

```python
{
    "name": "odoo-ci fixture",
    "version": "1.0",
    "depends": ["base"],
    "license": "LGPL-3",
    "installable": True,
}
```

`tests/fixtures/addons/odooci_fixture/__init__.py`: empty file.

`tests/fixtures/addons/odooci_fixture/tests/__init__.py`:

```python
from . import test_fixture
```

`tests/fixtures/addons/odooci_fixture/tests/test_fixture.py`:

```python
import logging
import time

from odoo.tests import TransactionCase, tagged

_logger = logging.getLogger(__name__)


@tagged("post_install", "-at_install")
class TestFixtureOutcomes(TransactionCase):
    def test_pass(self):
        self.assertTrue(self.env["res.partner"].create({"name": "odoo-ci"}))

    def test_fail(self):
        self.assertEqual(1, 2, "deliberate failure")

    def test_error(self):
        raise ValueError("deliberate error")

    def test_skip(self):
        self.skipTest("deliberate skip")


@tagged("post_install", "-at_install")
class TestFixtureSetupError(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        raise RuntimeError("deliberate setUpClass error")

    def test_never_runs(self):
        pass


@tagged("post_install", "-at_install")
class TestFixtureLogError(TransactionCase):
    def test_logs_error(self):
        _logger.error("deliberate stray error")


@tagged("-standard", "odooci_slow", "post_install", "-at_install")
class TestFixtureSlow(TransactionCase):
    """Only runs when asked for with --test-tags odooci_slow (used to test cancellation)."""

    def test_slow(self):
        time.sleep(120)
```

`tests/fixtures/addons/odooci_fixture_two/__manifest__.py`:

```python
{
    "name": "odoo-ci fixture two",
    "version": "1.0",
    "depends": ["odooci_fixture"],
    "license": "LGPL-3",
    "installable": True,
}
```

`tests/fixtures/addons/odooci_fixture_two/__init__.py`: empty file.

`tests/fixtures/addons/odooci_fixture_two/tests/__init__.py`:

```python
from . import test_two
```

`tests/fixtures/addons/odooci_fixture_two/tests/test_two.py`:

```python
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestFixtureTwo(TransactionCase):
    def test_two_pass(self):
        self.assertTrue(self.env["res.users"].search([], limit=1))
```

- [ ] **Step 2: Write the failing unit tests**

`tests/test_bootstrap.py`:

```python
import json
import logging
import sys
import unittest
import unittest.case
import unittest.suite

import pytest

from odoo_ci import bootstrap


class FakeResult:
    """Mimics the hook points of odoo.tests.result.OdooTestResult."""

    def __init__(self):
        self.calls = []

    def startTest(self, test):
        self.calls.append("start")

    def stopTest(self, test):
        self.calls.append("stop")

    def addError(self, test, err):
        self.calls.append("error")

    def addFailure(self, test, err):
        self.calls.append("failure")

    def addSkip(self, test, reason):
        self.calls.append("skip")

    def addSubTest(self, test, subtest, err):
        if err is not None:
            if issubclass(err[0], test.failureException):
                self.addFailure(subtest, err)
            else:
                self.addError(subtest, err)


class Sample(unittest.TestCase):
    __test__ = False  # a specimen for the hooks, not a test to collect

    def test_a(self):
        pass

    def test_b(self):
        pass


Sample.__module__ = "odoo.addons.acme.tests.test_sample"
A_ID = "odoo.addons.acme.tests.test_sample.Sample.test_a"


def exc_info(error):
    try:
        raise error
    except Exception:
        return sys.exc_info()


@pytest.fixture
def harness(tmp_path):
    path = tmp_path / "events.ndjson"
    emitter = bootstrap.Emitter(str(path))
    result_cls = type("Result", (FakeResult,), {})  # fresh class: patches never leak between tests
    bootstrap.install_hooks(result_cls, emitter)
    bootstrap.CURRENT[0] = None

    def events():
        return [json.loads(line) for line in path.read_text().splitlines()]

    return result_cls(), emitter, events


def test_parse_test_id():
    assert bootstrap.parse_test_id(A_ID) == {"module": "acme", "klass": "Sample", "method": "test_a"}
    assert bootstrap.parse_test_id("setUpClass (odoo.addons.acme.tests.test_sample.Sample)") == {
        "module": "acme", "klass": "Sample", "method": "setUpClass"}
    assert bootstrap.parse_test_id("weird") == {"module": None, "klass": None, "method": None}


def test_pass_and_fail_are_reported_when_the_test_stops(harness):
    result, _, events = harness
    a, b = Sample("test_a"), Sample("test_b")
    result.startTest(a)
    result.stopTest(a)
    result.startTest(b)
    result.addFailure(b, exc_info(AssertionError("nope")))
    result.stopTest(b)

    evs = [e for e in events() if e["event"] == "result"]
    assert [(e["method"], e["status"]) for e in evs] == [("test_a", "pass"), ("test_b", "fail")]
    assert evs[1]["message"] == "AssertionError: nope" and "AssertionError" in evs[1]["traceback"]
    assert evs[0]["module"] == "acme" and evs[0]["duration"] >= 0
    assert result.calls == ["start", "stop", "start", "failure", "stop"]  # originals still run


def test_subtest_failures_collapse_into_the_parent_test(harness):
    result, _, events = harness
    a = Sample("test_a")
    result.startTest(a)
    result.addSubTest(a, unittest.case._SubTest(a, "first", {"i": 1}), exc_info(AssertionError("x")))
    result.addSubTest(a, unittest.case._SubTest(a, "second", {"i": 2}), exc_info(ValueError("y")))
    result.stopTest(a)

    [ev] = [e for e in events() if e["event"] == "result"]
    assert ev["test"] == A_ID and ev["status"] == "error"
    assert "AssertionError" in ev["traceback"] and "ValueError" in ev["traceback"]


def test_class_setup_error_without_start_is_reported_immediately(harness):
    result, _, events = harness
    holder = unittest.suite._ErrorHolder("setUpClass (odoo.addons.acme.tests.test_sample.Sample)")
    result.addError(holder, exc_info(RuntimeError("boom")))

    [ev] = events()
    assert ev["event"] == "result" and ev["status"] == "error"
    assert (ev["module"], ev["klass"], ev["method"]) == ("acme", "Sample", "setUpClass")
    assert "RuntimeError: boom" in ev["message"]


def test_skip_keeps_the_reason(harness):
    result, _, events = harness
    a = Sample("test_a")
    result.startTest(a)
    result.addSkip(a, "why not")
    result.stopTest(a)
    [ev] = [e for e in events() if e["event"] == "result"]
    assert ev["status"] == "skip" and ev["message"] == "why not"


def test_error_log_handler_reports_stray_errors_only(harness):
    result, emitter, events = harness
    logger = logging.getLogger("odoo.addons.acme.models.thing")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    handler = bootstrap.ErrorLogHandler(emitter)
    logger.addHandler(handler)
    try:
        a = Sample("test_a")
        result.startTest(a)
        logger.warning("just a warning")
        logger.error("stray %s", "error")
        logger.error("%s: %s\n%s", "FAIL", "desc", "tb")  # Odoo's own failure report
        logger.error("%s when loading database %r", "1 failed", "db")  # Odoo's summary
        try:
            raise KeyError("k")
        except KeyError:
            logger.exception("with traceback")
        result.stopTest(a)
    finally:
        logger.removeHandler(handler)

    logs = [e for e in events() if e["event"] == "log_error"]
    assert [e["message"] for e in logs] == ["stray error", "with traceback"]
    assert logs[0]["logger"] == "odoo.addons.acme.models.thing" and logs[0]["test"] == A_ID
    assert logs[0]["traceback"] is None and "KeyError" in logs[1]["traceback"]
```

- [ ] **Step 3: Run to verify failure**

Run: `uv run pytest tests/test_bootstrap.py -v`
Expected: FAIL — `cannot import name 'bootstrap'`.

- [ ] **Step 4: Implement `src/odoo_ci/bootstrap.py`**

```python
"""odoo-ci bootstrap: runs INSIDE the project's venv in place of odoo-bin.

    python bootstrap.py --odoo-src DIR --events FILE -- <odoo-bin arguments>

Patches Odoo's test result class and adds a root logging handler, then runs Odoo's CLI.
Writes one JSON object per line to FILE:

  {"event": "start", "test": id, "ts": float}
  {"event": "result", "test": id, "module": str|null, "klass": str|null, "method": str|null,
   "status": "pass"|"fail"|"error"|"skip", "duration": float, "message": str|null,
   "traceback": str|null}
  {"event": "log_error", "logger": str, "level": str, "message": str, "traceback": str|null,
   "test": id|null}
  {"event": "exit", "code": int}

Standard library only: this file must not import odoo_ci or any third-party package at
module level.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import threading
import time
import traceback

RANK = {"pass": 0, "skip": 1, "fail": 2, "error": 3}
TEST_REPORT_FORMAT = "%s: %s\n%s"  # OdooTestResult.logError: already reported as a result
IGNORED_LOG_FORMATS = {"%s when loading database %r"}  # Odoo's end-of-run summary
HOLDER = re.compile(r"^(?P<method>\w+) \((?P<path>[\w.]+)\)")

CURRENT: list = [None]  # id of the running test; Odoo runs tests one at a time


def parse_test_id(test_id: str) -> dict:
    holder = HOLDER.match(test_id)
    if holder:
        parts = holder["path"].split(".")
        module = parts[2] if len(parts) > 2 and parts[:2] == ["odoo", "addons"] else None
        return {"module": module, "klass": parts[-1], "method": holder["method"]}
    parts = test_id.split(" ")[0].split(".")
    if len(parts) >= 4 and parts[:2] == ["odoo", "addons"]:
        return {"module": parts[2], "klass": parts[-2], "method": parts[-1]}
    return {"module": None, "klass": None, "method": None}


class Emitter:
    def __init__(self, path: str):
        self._fh = open(path, "a", encoding="utf-8")  # noqa: SIM115 - closed in close()
        self._lock = threading.Lock()

    def emit(self, **event) -> None:
        line = json.dumps(event, default=str)
        with self._lock:
            self._fh.write(line + "\n")
            self._fh.flush()

    def close(self) -> None:
        with self._lock:
            self._fh.close()


def _root_test(test):
    while getattr(test, "test_case", None) is not None:  # unittest _SubTest
        test = test.test_case
    return test


def _traceback(err) -> str:
    return "".join(traceback.format_exception(*err))


def _message(err) -> str:
    return traceback.format_exception_only(err[0], err[1])[-1].strip()


def install_hooks(result_cls, emitter: Emitter) -> None:
    state: dict[str, dict] = {}
    orig = {name: getattr(result_cls, name)
            for name in ("startTest", "stopTest", "addError", "addFailure", "addSkip")}

    def record(test, status, message, tb):
        test_id = _root_test(test).id()
        entry = state.get(test_id)
        if entry is None:  # setUpClass / tearDownClass / setUpModule: no startTest for these
            emitter.emit(event="result", test=test_id, status=status, duration=0.0,
                         message=message, traceback=tb, **parse_test_id(test_id))
            return
        if entry["traceback"] and tb:
            tb = entry["traceback"] + "\n" + tb
        if RANK[status] >= RANK[entry["status"]]:
            entry.update(status=status, message=message)
        if tb:
            entry["traceback"] = tb

    def startTest(self, test):
        test_id = _root_test(test).id()
        state[test_id] = {"t0": time.time(), "status": "pass", "message": None, "traceback": None}
        CURRENT[0] = test_id
        emitter.emit(event="start", test=test_id, ts=time.time())
        return orig["startTest"](self, test)

    def stopTest(self, test):
        test_id = _root_test(test).id()
        entry = state.pop(test_id, None)
        if entry is not None:
            emitter.emit(event="result", test=test_id, status=entry["status"],
                         duration=round(time.time() - entry["t0"], 3), message=entry["message"],
                         traceback=entry["traceback"], **parse_test_id(test_id))
        CURRENT[0] = None
        return orig["stopTest"](self, test)

    def addError(self, test, err):
        record(test, "error", _message(err), _traceback(err))
        return orig["addError"](self, test, err)

    def addFailure(self, test, err):
        record(test, "fail", _message(err), _traceback(err))
        return orig["addFailure"](self, test, err)

    def addSkip(self, test, reason):
        record(test, "skip", str(reason), None)
        return orig["addSkip"](self, test, reason)

    for fn in (startTest, stopTest, addError, addFailure, addSkip):
        setattr(result_cls, fn.__name__, fn)


class ErrorLogHandler(logging.Handler):
    """Reports ERROR/CRITICAL records that are not test results: runbot fails builds on them."""

    def __init__(self, emitter: Emitter):
        super().__init__(logging.ERROR)
        self.emitter = emitter

    def emit(self, record: logging.LogRecord) -> None:
        if record.msg in IGNORED_LOG_FORMATS:
            return
        if record.msg == TEST_REPORT_FORMAT and record.args and record.args[0] in ("FAIL", "ERROR"):
            return
        try:
            message = record.getMessage()
        except Exception:  # a broken log call must not break the run
            message = str(record.msg)
        tb = None
        if record.exc_info and record.exc_info[0] is not None:
            tb = "".join(traceback.format_exception(*record.exc_info))
        self.emitter.emit(event="log_error", logger=record.name, level=record.levelname,
                          message=message[:4000], traceback=tb, test=CURRENT[0])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="odoo-ci-bootstrap")
    parser.add_argument("--odoo-src", required=True)
    parser.add_argument("--events", required=True)
    ns, rest = parser.parse_known_args(argv)
    if rest[:1] == ["--"]:
        rest = rest[1:]
    os.environ["TZ"] = "UTC"
    sys.path.insert(0, ns.odoo_src)
    emitter = Emitter(ns.events)
    code = 0
    try:
        import odoo  # noqa: F401
        import odoo.cli
        from odoo.tests import result as odoo_result

        install_hooks(odoo_result.OdooTestResult, emitter)
        logging.getLogger().addHandler(ErrorLogHandler(emitter))
        sys.argv = [os.path.join(ns.odoo_src, "odoo-bin"), *rest]
        odoo.cli.main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except BaseException:
        emitter.emit(event="log_error", logger="odoo-ci.bootstrap", level="CRITICAL",
                     message="Odoo crashed", traceback=traceback.format_exc(), test=CURRENT[0])
        code = 70
    emitter.emit(event="exit", code=code)
    emitter.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 5: Run unit tests**

Run: `uv run pytest tests/test_bootstrap.py -v`
Expected: 6 passed.

- [ ] **Step 6: Write the real-Odoo integration test**

`tests/test_bootstrap_odoo.py`:

```python
import json
import os
import subprocess
from pathlib import Path

import pytest

from odoo_ci import bootstrap

pytestmark = [pytest.mark.odoo, pytest.mark.pg]


def test_bootstrap_reports_every_outcome_on_real_odoo(tmp_path, fixtures_dir):
    odoo = Path(os.environ["ODOOCI_TEST_ODOO"])
    venv = Path(os.environ["ODOOCI_TEST_VENV"])
    db = "odooci_test_bootstrap"
    events = tmp_path / "events.ndjson"
    subprocess.run(["dropdb", "--if-exists", db], check=True)
    cmd = [
        str(venv / "bin" / "python"), bootstrap.__file__, "--odoo-src", str(odoo),
        "--events", str(events), "--",
        "-d", db, "--addons-path", f"{fixtures_dir / 'addons'},{odoo / 'addons'}",
        "--data-dir", str(tmp_path / "data"), "-i", "odooci_fixture",
        "--test-enable", "--test-tags", "/odooci_fixture", "--stop-after-init",
        "--http-interface", "127.0.0.1", "--http-port", "28069", "--max-cron-threads", "0",
        "--logfile", str(tmp_path / "odoo.log"),
    ]
    try:
        subprocess.run(cmd, cwd=odoo, capture_output=True, text=True, timeout=1200)
    finally:
        subprocess.run(["dropdb", "--if-exists", db])

    evs = [json.loads(line) for line in events.read_text().splitlines()]
    results = {(e["klass"], e["method"]): e for e in evs if e["event"] == "result"}
    assert results[("TestFixtureOutcomes", "test_pass")]["status"] == "pass"
    assert results[("TestFixtureOutcomes", "test_fail")]["status"] == "fail"
    assert "deliberate failure" in results[("TestFixtureOutcomes", "test_fail")]["traceback"]
    assert results[("TestFixtureOutcomes", "test_error")]["status"] == "error"
    assert results[("TestFixtureOutcomes", "test_skip")]["status"] == "skip"
    assert results[("TestFixtureSetupError", "setUpClass")]["status"] == "error"
    assert {e["module"] for e in results.values()} == {"odooci_fixture"}
    log_errors = [e for e in evs if e["event"] == "log_error"]
    assert [e["message"] for e in log_errors] == ["deliberate stray error"], log_errors
    assert log_errors[0]["test"].endswith("TestFixtureLogError.test_logs_error")
    assert evs[-1] == {"event": "exit", "code": 1}
```

- [ ] **Step 7: Run it against Odoo 18**

Run:
```bash
ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 \
  uv run pytest tests/test_bootstrap_odoo.py -v
```
Expected: 1 passed (takes 1–3 min). If the `log_errors` assertion fails because Odoo logged another message, read it: if it is an Odoo end-of-run summary, add its exact format string to `IGNORED_LOG_FORMATS`; if it is a real error, the fixture is wrong. Do not loosen the assertion. If importing `odoo.tests` before `odoo.cli` raises on this version, move `install_hooks(...)` into a wrapper around `odoo.tests.loader.run_suite` (patch on first call) and rerun.

- [ ] **Step 8: Commit**

```bash
git add src/odoo_ci/bootstrap.py tests/fixtures tests/test_bootstrap.py tests/test_bootstrap_odoo.py
git commit -m "Add bootstrap that streams Odoo test events as NDJSON

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 7: Databases, Odoo command lines and the worker process

**Files:**
- Create: `src/odoo_ci/pgdb.py`, `src/odoo_ci/odoo_cmd.py`, `src/odoo_ci/worker.py`
- Test: `tests/test_pgdb.py` (marker `pg`), `tests/test_odoo_cmd.py`, `tests/test_worker.py`

**Interfaces:**
- Consumes: `PostgresConfig`, `Config` (Task 1); `Project` (Task 3); `Snapshot` (Task 4); `module_containers` (Task 2).
- Produces: `odoo_ci.pgdb`: `PREFIX = "odooci_"`, `PgAdmin(pg: PostgresConfig, odoo_data_dir: Path)` with `.filestore(db) -> Path`, `.exists(db) -> bool`, `.list(prefix=PREFIX) -> list[str]`, `.create_empty(db)`, `.drop(db)`, `.clone(src, dst)`, `.rename(src, dst)`, `.installed_modules(db) -> list[str]`. All mutating methods raise `ValueError` for names without the prefix.
- Produces: `odoo_ci.odoo_cmd`: `OdooEnv(python, odoo_src, addons_path: list[Path], data_dir, pg, version, demo)` with `.scan_dirs() -> list[Path]` and `.major -> int`; `build_odoo_env(cfg, project, snapshot, client_tree) -> OdooEnv`; `odoo_args(env, *, db, logfile, install=(), update=(), test_tags=None, http_port=None, screenshots=None) -> list[str]`.
- Produces: `odoo_ci.worker`: `BOOTSTRAP: Path`, `WorkerResult(returncode, timed_out, cancelled, unfinished: list[str])`, `run_odoo(env, args, events: Path, *, on_event: Callable[[dict], None], cancel: threading.Event, timeout: float, stdout: Path, bootstrap: Path = BOOTSTRAP) -> WorkerResult`, `tail_lines(path: Path, n: int) -> str`.

- [ ] **Step 1: Write the failing tests**

`tests/test_pgdb.py`:

```python
import contextlib

import psycopg
import pytest

from odoo_ci.config import PostgresConfig
from odoo_ci.pgdb import PgAdmin

pytestmark = pytest.mark.pg


@pytest.fixture
def pg(tmp_path):
    admin = PgAdmin(PostgresConfig(), tmp_path / "odoo")
    yield admin
    for db in admin.list("odooci_pgtest_"):
        admin.drop(db)


def connect(db):
    return psycopg.connect(PostgresConfig().conninfo(db), autocommit=True)


def test_refuses_databases_odoo_ci_does_not_own(pg):
    for call in (lambda: pg.drop("postgres"), lambda: pg.clone("odooci_x", "prod"),
                 lambda: pg.rename("prod", "odooci_x"), lambda: pg.create_empty("mydb")):
        with pytest.raises(ValueError, match="refusing"):
            call()


def test_create_clone_rename_drop_carry_the_filestore(pg):
    pg.create_empty("odooci_pgtest_a")
    with connect("odooci_pgtest_a") as conn:
        conn.execute("CREATE TABLE t (x int)")
        conn.execute("INSERT INTO t VALUES (42)")
    (pg.filestore("odooci_pgtest_a") / "ab").mkdir(parents=True)
    (pg.filestore("odooci_pgtest_a") / "ab" / "file").write_text("data")

    pg.clone("odooci_pgtest_a", "odooci_pgtest_b")
    assert (pg.filestore("odooci_pgtest_b") / "ab" / "file").read_text() == "data"
    with connect("odooci_pgtest_b") as conn:
        assert conn.execute("SELECT x FROM t").fetchone() == (42,)

    pg.rename("odooci_pgtest_b", "odooci_pgtest_c")
    assert not pg.exists("odooci_pgtest_b") and pg.exists("odooci_pgtest_c")
    assert pg.filestore("odooci_pgtest_c").exists() and not pg.filestore("odooci_pgtest_b").exists()
    assert set(pg.list("odooci_pgtest_")) == {"odooci_pgtest_a", "odooci_pgtest_c"}

    pg.drop("odooci_pgtest_c")
    assert not pg.exists("odooci_pgtest_c") and not pg.filestore("odooci_pgtest_c").exists()


def test_drop_disconnects_open_sessions(pg):
    pg.create_empty("odooci_pgtest_busy")
    conn = connect("odooci_pgtest_busy")
    pg.drop("odooci_pgtest_busy")
    assert not pg.exists("odooci_pgtest_busy")
    with contextlib.suppress(Exception):
        conn.close()
```

`tests/test_odoo_cmd.py`:

```python
from pathlib import Path

import pytest

from odoo_ci.config import PostgresConfig, SourceRepo, VersionConfig
from odoo_ci.odoo_cmd import OdooEnv, build_odoo_env, odoo_args
from odoo_ci.project import Project, RepoSettings
from odoo_ci.sources import Snapshot, SourceRev
from tests.helpers import make_config


def env(version="18.0", demo=None):
    return OdooEnv(python=Path("/venv/bin/python"), odoo_src=Path("/src/odoo"),
                   addons_path=[Path("/c"), Path("/src/odoo/addons")], data_dir=Path("/data"),
                   pg=PostgresConfig(user="u"), version=version, demo=demo)


def value(args, flag):
    return args[args.index(flag) + 1]


def test_base_arguments():
    args = odoo_args(env(), db="odooci_x", logfile=Path("/l.log"))
    assert args[:2] == ["-d", "odooci_x"]
    assert "--stop-after-init" in args and "--no-http" in args
    assert value(args, "--addons-path") == "/c,/src/odoo/addons"
    assert value(args, "--max-cron-threads") == "0"
    assert value(args, "--db_user") == "u"
    assert value(args, "--data-dir") == "/data" and value(args, "--logfile") == "/l.log"
    assert "--test-enable" not in args and "-i" not in args and "-u" not in args


def test_tests_install_update_http_and_screenshots():
    args = odoo_args(env(), db="d", logfile=Path("/l"), install=["a", "b"], update=["c"],
                     test_tags="/a,/b", http_port=18070, screenshots=Path("/shots"))
    assert value(args, "-i") == "a,b" and value(args, "-u") == "c"
    assert "--test-enable" in args and value(args, "--test-tags") == "/a,/b"
    assert value(args, "--http-port") == "18070" and value(args, "--http-interface") == "127.0.0.1"
    assert "--no-http" not in args and value(args, "--screenshots") == "/shots"


@pytest.mark.parametrize("version,demo,expected", [
    ("16.0", False, ["--without-demo=all"]),
    ("18.0", False, ["--without-demo=all"]),
    ("18.0", True, []),
    ("18.0", None, []),
    ("19.0", True, ["--with-demo"]),
    ("19.0", False, []),
])
def test_demo_flags_follow_each_versions_default(version, demo, expected):
    args = odoo_args(env(version, demo), db="d", logfile=Path("/l"))
    assert [a for a in args if "demo" in a] == expected


def test_build_odoo_env_orders_addons_like_odoo_dev(tmp_path):
    client = tmp_path / "client"
    (client / "a").mkdir(parents=True)
    (client / "a" / "__manifest__.py").write_text("{}")
    (client / "psae-internal" / "inner").mkdir(parents=True)
    (client / "psae-internal" / "inner" / "__manifest__.py").write_text("{}")
    odoo_dir, ent_dir = tmp_path / "odoo@1", tmp_path / "enterprise@2"
    snapshot = Snapshot("18.0", {"odoo": SourceRev("odoo", "1" * 40, odoo_dir),
                                 "enterprise": SourceRev("enterprise", "2" * 40, ent_dir)})
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "o", "origin/18.0")})})
    project = Project(client, "client", "18.0", "origin/staging", RepoSettings(demo=False))

    e = build_odoo_env(cfg, project, snapshot, client)

    assert e.addons_path == [client, client / "psae-internal", odoo_dir / "addons", ent_dir]
    assert e.scan_dirs()[-1] == odoo_dir / "odoo" / "addons"
    assert e.python == tmp_path / "venv" / "bin" / "python"
    assert e.data_dir == tmp_path / "data" / "odoo" and e.demo is False and e.major == 18
```

`tests/test_worker.py`:

```python
import sys
import threading
import time
from pathlib import Path

import pytest

from odoo_ci.config import PostgresConfig
from odoo_ci.odoo_cmd import OdooEnv
from odoo_ci.worker import run_odoo, tail_lines

FAKE_BOOTSTRAP = r'''
import argparse, json, sys, time
parser = argparse.ArgumentParser()
parser.add_argument("--odoo-src")
parser.add_argument("--events")
ns, rest = parser.parse_known_args()
with open(ns.events, "a") as f:
    def emit(**e):
        f.write(json.dumps(e) + "\n"); f.flush()
    emit(event="start", test="t1")
    emit(event="result", test="t1", status="pass")
    emit(event="start", test="t2")
    f.write('{"event": "result", "test": "t2", '); f.flush()
    time.sleep(0.5)
    f.write('"status": "fail"}\n'); f.flush()
    if "--hang" in rest:
        emit(event="start", test="t3")
        time.sleep(600)
    emit(event="exit", code=3)
sys.exit(3)
'''


@pytest.fixture
def fake(tmp_path):
    path = tmp_path / "fake_bootstrap.py"
    path.write_text(FAKE_BOOTSTRAP)
    return path


def env(tmp_path):
    return OdooEnv(python=Path(sys.executable), odoo_src=tmp_path, addons_path=[], data_dir=tmp_path,
                   pg=PostgresConfig(), version="18.0", demo=None)


def run(tmp_path, fake, args, **kw):
    seen = []
    kw.setdefault("cancel", threading.Event())
    kw.setdefault("timeout", 30)
    result = run_odoo(env(tmp_path), args, tmp_path / "events", on_event=seen.append,
                      stdout=tmp_path / "out", bootstrap=fake, **kw)
    return result, seen


def test_streams_events_including_lines_written_in_two_chunks(tmp_path, fake):
    result, seen = run(tmp_path, fake, [])
    assert result.returncode == 3 and not result.timed_out and not result.cancelled
    assert result.unfinished == []
    assert [(e["event"], e.get("test"), e.get("status")) for e in seen] == [
        ("start", "t1", None), ("result", "t1", "pass"), ("start", "t2", None),
        ("result", "t2", "fail"), ("exit", None, None)]


def test_timeout_kills_the_process_and_reports_the_unfinished_test(tmp_path, fake):
    t0 = time.monotonic()
    result, _ = run(tmp_path, fake, ["--hang"], timeout=2)
    assert result.timed_out and result.unfinished == ["t3"]
    assert time.monotonic() - t0 < 20


def test_cancel_kills_the_process(tmp_path, fake):
    cancel = threading.Event()
    threading.Timer(1.5, cancel.set).start()
    result, _ = run(tmp_path, fake, ["--hang"], cancel=cancel, timeout=60)
    assert result.cancelled and result.unfinished == ["t3"]


def test_tail_lines(tmp_path):
    path = tmp_path / "log"
    path.write_text("\n".join(str(i) for i in range(100)))
    assert tail_lines(path, 3) == "97\n98\n99"
    assert tail_lines(tmp_path / "missing", 3) == ""
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_pgdb.py tests/test_odoo_cmd.py tests/test_worker.py -v`
Expected: FAIL — `No module named 'odoo_ci.pgdb'` (and the others).

- [ ] **Step 3: Implement `src/odoo_ci/pgdb.py`**

```python
"""PostgreSQL and filestore operations, restricted to odoo-ci's own `odooci_*` databases."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import psycopg
from psycopg import sql

from .config import PostgresConfig

PREFIX = "odooci_"


class PgAdmin:
    def __init__(self, pg: PostgresConfig, odoo_data_dir: Path):
        self.pg = pg
        self.filestore_root = odoo_data_dir / "filestore"

    def _connect(self, dbname: str = "postgres") -> psycopg.Connection:
        return psycopg.connect(self.pg.conninfo(dbname), autocommit=True)

    @staticmethod
    def _guard(*names: str) -> None:
        for name in names:
            if not name.startswith(PREFIX):
                raise ValueError(f"refusing to touch database {name!r}: not created by odoo-ci")

    def filestore(self, db: str) -> Path:
        return self.filestore_root / db

    def exists(self, db: str) -> bool:
        with self._connect() as conn:
            return conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,)).fetchone() is not None

    def list(self, prefix: str = PREFIX) -> list[str]:
        pattern = prefix.replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%") + "%"
        with self._connect() as conn:
            rows = conn.execute("SELECT datname FROM pg_database WHERE datname LIKE %s ESCAPE '\\' "
                                "ORDER BY datname", (pattern,)).fetchall()
        return [r[0] for r in rows]

    def create_empty(self, db: str) -> None:
        self._guard(db)
        with self._connect() as conn:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))

    def drop(self, db: str) -> None:
        self._guard(db)
        with self._connect() as conn:
            conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                         "WHERE datname = %s AND pid <> pg_backend_pid()", (db,))
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db)))
        shutil.rmtree(self.filestore(db), ignore_errors=True)

    def clone(self, src: str, dst: str) -> None:
        self._guard(src, dst)
        self.drop(dst)
        with self._connect() as conn:
            conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(dst), sql.Identifier(src)))
        if self.filestore(src).is_dir():
            self.filestore_root.mkdir(parents=True, exist_ok=True)
            subprocess.run(["cp", "-a", "--reflink=auto", str(self.filestore(src)), str(self.filestore(dst))],
                           check=True)

    def rename(self, src: str, dst: str) -> None:
        self._guard(src, dst)
        self.drop(dst)
        with self._connect() as conn:
            conn.execute(sql.SQL("ALTER DATABASE {} RENAME TO {}").format(
                sql.Identifier(src), sql.Identifier(dst)))
        if self.filestore(src).is_dir():
            self.filestore(src).rename(self.filestore(dst))

    def installed_modules(self, db: str) -> list[str]:
        with self._connect(db) as conn:
            rows = conn.execute("SELECT name FROM ir_module_module WHERE state = 'installed' "
                                "ORDER BY name").fetchall()
        return [r[0] for r in rows]
```

- [ ] **Step 4: Implement `src/odoo_ci/odoo_cmd.py`**

```python
"""How odoo-ci starts Odoo: interpreter, source tree, addons path, and odoo-bin arguments."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import Config, PostgresConfig
from .manifest import module_containers
from .project import Project
from .sources import Snapshot


@dataclass(frozen=True)
class OdooEnv:
    python: Path
    odoo_src: Path
    addons_path: list[Path]
    data_dir: Path
    pg: PostgresConfig
    version: str
    demo: bool | None

    def scan_dirs(self) -> list[Path]:
        """addons_path plus odoo/odoo/addons, where `base` lives (Odoo adds it implicitly)."""
        return [*self.addons_path, self.odoo_src / "odoo" / "addons"]

    @property
    def major(self) -> int:
        return int(self.version.split(".")[0])


def build_odoo_env(cfg: Config, project: Project, snapshot: Snapshot, client_tree: Path) -> OdooEnv:
    return OdooEnv(
        python=cfg.versions[project.version].python,
        odoo_src=snapshot.odoo_src,
        addons_path=[client_tree, *module_containers(client_tree), *snapshot.addons_dirs()],
        data_dir=cfg.data_dir / "odoo",
        pg=cfg.postgres,
        version=project.version,
        demo=project.settings.demo,
    )


def odoo_args(env: OdooEnv, *, db: str, logfile: Path, install=(), update=(),
              test_tags: str | None = None, http_port: int | None = None,
              screenshots: Path | None = None) -> list[str]:
    args = ["-d", db, "--addons-path", ",".join(str(p) for p in env.addons_path),
            "--data-dir", str(env.data_dir), "--logfile", str(logfile), "--log-level", "info",
            "--stop-after-init", "--max-cron-threads", "0", *env.pg.odoo_args()]
    if env.demo is False and env.major < 19:
        args.append("--without-demo=all")
    if env.demo is True and env.major >= 19:
        args.append("--with-demo")
    if install:
        args += ["-i", ",".join(install)]
    if update:
        args += ["-u", ",".join(update)]
    if test_tags is not None:
        args += ["--test-enable", "--test-tags", test_tags]
    if http_port is not None:
        args += ["--http-interface", "127.0.0.1", "--http-port", str(http_port)]
    else:
        args.append("--no-http")
    if screenshots is not None:
        args += ["--screenshots", str(screenshots)]
    return args
```

- [ ] **Step 5: Implement `src/odoo_ci/worker.py`**

```python
"""Starts one Odoo process through bootstrap.py and streams its NDJSON events."""
from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .odoo_cmd import OdooEnv

BOOTSTRAP = Path(__file__).with_name("bootstrap.py")


@dataclass
class WorkerResult:
    returncode: int | None
    timed_out: bool = False
    cancelled: bool = False
    unfinished: list[str] = field(default_factory=list)


def _kill(proc: subprocess.Popen) -> None:
    """Terminate the whole process group (Odoo + Chrome), escalating to SIGKILL."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)


def run_odoo(env: OdooEnv, args: list[str], events: Path, *, on_event: Callable[[dict], None],
             cancel: threading.Event, timeout: float, stdout: Path,
             bootstrap: Path = BOOTSTRAP) -> WorkerResult:
    cmd = [str(env.python), str(bootstrap), "--odoo-src", str(env.odoo_src),
           "--events", str(events), "--", *args]
    events.parent.mkdir(parents=True, exist_ok=True)
    events.write_text("")
    with stdout.open("wb") as out:
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                cwd=env.odoo_src, start_new_session=True)
    started: dict[str, None] = {}
    result = WorkerResult(returncode=None)
    deadline = time.monotonic() + timeout

    def handle(line: str) -> None:
        try:
            event = json.loads(line)
        except ValueError:  # torn last line of a crashed process
            return
        if event.get("event") == "start":
            started[event["test"]] = None
        elif event.get("event") == "result":
            started.pop(event["test"], None)
        on_event(event)

    with events.open(encoding="utf-8") as fh:
        while True:
            pos = fh.tell()
            line = fh.readline()
            if line.endswith("\n"):
                handle(line)
                continue
            fh.seek(pos)  # partial line: wait for the rest
            if proc.poll() is not None:
                for rest in fh.read().splitlines():
                    if rest.strip():
                        handle(rest)
                break
            if cancel.is_set():
                _kill(proc)
                result.cancelled = True
                break
            if time.monotonic() > deadline:
                _kill(proc)
                result.timed_out = True
                break
            time.sleep(0.2)
    result.returncode = proc.wait()
    result.unfinished = list(started)
    return result


def tail_lines(path: Path, n: int) -> str:
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 65536))
            data = fh.read().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""
    return "\n".join(data.splitlines()[-n:])
```

- [ ] **Step 6: Run tests**

Run: `uv run pytest tests/test_pgdb.py tests/test_odoo_cmd.py tests/test_worker.py -v`
Expected: 3 + 9 + 4 passed (the `pg` tests skip only if `psql` is missing).

- [ ] **Step 7: Commit**

```bash
git add src/odoo_ci/pgdb.py src/odoo_ci/odoo_cmd.py src/odoo_ci/worker.py tests/test_pgdb.py tests/test_odoo_cmd.py tests/test_worker.py
git commit -m "Add database admin, Odoo command builder and worker process

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 8: Template databases

**Files:**
- Create: `src/odoo_ci/templates.py`
- Modify: `tests/helpers.py` (add `build_client_repo`), `tests/conftest.py` (add `odoo_cfg`, `client_repo` fixtures)
- Test: `tests/test_templates.py`

**Interfaces:**
- Consumes: `Store` (Task 5), `PgAdmin`, `OdooEnv`, `odoo_args`, `run_odoo` (Task 7), `Snapshot`, `SourceManager.gc` (Task 4), `TemplateError`, `RunCancelled`.
- Produces: `odoo_ci.templates`: `Template(key: str, dbname: str, installed: list[str], warnings: list[str])`, `template_key(version: str, shas: dict[str, str], content_key: str, scope: list[str], demo: bool | None) -> str`, `TemplateManager(cfg, store, pg, sources)` with `.ensure(*, project_id, env, snapshot, content_key, tree, roots, scope, logdir, cancel) -> Template` and `.gc() -> list[str]` (dropped DB names).
- Produces (tests): `tests.helpers.build_client_repo(tmp: Path, fixtures_dir: Path, version: str) -> Path` (repo `psae-fixture` on branch `<version>-fixture`, `origin/staging` = HEAD); conftest fixtures `odoo_cfg` (session) and `client_repo`.

- [ ] **Step 1: Add the shared Odoo test fixtures**

Append to `tests/helpers.py`:

```python
def build_client_repo(tmp: Path, fixtures_dir: Path, version: str) -> Path:
    """A client repo holding the fixture modules, with origin/staging at HEAD."""
    files = {}
    addons = fixtures_dir / "addons"
    for path in addons.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            files[str(path.relative_to(addons))] = path.read_text()
    repo = make_repo(tmp / "psae-fixture", files, branch=f"{version}-fixture")
    add_origin(repo, tmp / "psae-fixture-origin.git", ["staging"])
    return repo
```

Append to `tests/conftest.py`:

```python
from odoo_ci.config import SourceRepo, VersionConfig  # noqa: E402
from tests.helpers import build_client_repo, make_config  # noqa: E402


@pytest.fixture(scope="session")
def odoo_cfg():
    """Config for tests against a real Odoo checkout (only used by `odoo`-marked tests)."""
    odoo = Path(os.environ["ODOOCI_TEST_ODOO"])
    venv = Path(os.environ["ODOOCI_TEST_VENV"])
    version = os.environ.get("ODOOCI_TEST_VERSION", "18.0")
    data = Path(os.environ.get("ODOOCI_TEST_DATA", "~/.cache/odoo-ci-tests")).expanduser()
    source = SourceRepo("odoo", odoo, f"origin/{version}")
    return make_config(data, {version: VersionConfig(version, venv, {"odoo": source})},
                       workers=2, max_templates=3, run_timeout=1800)


@pytest.fixture
def client_repo(tmp_path, fixtures_dir, odoo_cfg):
    return build_client_repo(tmp_path, fixtures_dir, next(iter(odoo_cfg.versions)))
```

- [ ] **Step 2: Write the failing tests**

`tests/test_templates.py`:

```python
import dataclasses
import shutil
import threading
import time

import pytest

from odoo_ci.config import PostgresConfig
from odoo_ci.errors import TemplateError
from odoo_ci.gitutil import content_key, merge_base
from odoo_ci.manifest import scan_addons
from odoo_ci.odoo_cmd import build_odoo_env
from odoo_ci.pgdb import PgAdmin
from odoo_ci.project import resolve_project
from odoo_ci.scope import client_modules, compute_scope
from odoo_ci.sources import SourceManager
from odoo_ci.store import Store
from odoo_ci.templates import TemplateManager, template_key
from tests.helpers import make_config


def test_template_key_is_stable_and_sensitive():
    base = dict(version="18.0", shas={"odoo": "a", "enterprise": "b"}, content_key="c",
                scope=["base", "sale"], demo=None)
    key = template_key(**base)
    assert key == template_key(**{**base, "scope": ["sale", "base"],
                                  "shas": {"enterprise": "b", "odoo": "a"}})
    for change in ({"shas": {"odoo": "z", "enterprise": "b"}}, {"content_key": "d"},
                   {"scope": ["base"]}, {"demo": False}, {"version": "17.0"}):
        assert template_key(**{**base, **change}) != key


class FakeSources:
    def __init__(self):
        self.kept = None

    def gc(self, keep):
        self.kept = keep
        return []


@pytest.mark.pg
def test_gc_keeps_most_recently_used_templates(tmp_path):
    cfg = make_config(tmp_path / "data", max_templates=2)
    store = Store(tmp_path / "s.sqlite")
    pg = PgAdmin(PostgresConfig(), cfg.data_dir / "odoo")
    sources = FakeSources()
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    names = [f"odooci_tpl_gctest{i}" for i in range(4)]
    try:
        for i, name in enumerate(names):
            pg.create_empty(name)
            store.put_template(f"gctest{i}", name, pid, "ready", installed=["base"],
                               snapshot={"odoo": f"/src/odoo@{i}"}, tree=f"/trees/t@{i}")
            time.sleep(0.01)
        for i in (3, 1):  # most recent last
            store.touch_template(f"gctest{i}")
            time.sleep(0.01)

        dropped = TemplateManager(cfg, store, pg, sources).gc()

        assert sorted(dropped) == [names[0], names[2]]
        assert pg.exists(names[1]) and pg.exists(names[3]) and not pg.exists(names[0])
        assert {t["key"] for t in store.list_templates()} == {"gctest1", "gctest3"}
        assert {str(p) for p in sources.kept} == {"/src/odoo@1", "/src/odoo@3", "/trees/t@1", "/trees/t@3"}
    finally:
        for name in names:
            pg.drop(name)


def prepare(odoo_cfg, repo, tmp_path):
    store = Store(tmp_path / "s.sqlite")
    pg = PgAdmin(odoo_cfg.postgres, odoo_cfg.data_dir / "odoo")
    sources = SourceManager(odoo_cfg)
    project = resolve_project(repo, odoo_cfg)
    snapshot = sources.current(project.version)
    base = merge_base(repo, "HEAD", project.base_ref)
    tree, _ = sources.export_client_tree(project, base)
    env = build_odoo_env(odoo_cfg, project, snapshot, tree)
    roots = client_modules(tree)
    kwargs = dict(project_id=store.upsert_project(repo, repo.name, project.version), env=env,
                  snapshot=snapshot, content_key=content_key(repo, base), tree=tree, roots=roots,
                  scope=compute_scope(roots, scan_addons(env.scan_dirs())), logdir=tmp_path,
                  cancel=threading.Event())
    return TemplateManager(odoo_cfg, store, pg, sources), store, pg, kwargs


@pytest.mark.odoo
@pytest.mark.pg
def test_template_is_built_once_then_reused(odoo_cfg, client_repo, tmp_path):
    tm, store, pg, kwargs = prepare(odoo_cfg, client_repo, tmp_path)
    first = tm.ensure(**kwargs)
    try:
        assert pg.exists(first.dbname)
        assert {"base", "odooci_fixture", "odooci_fixture_two"} <= set(first.installed)
        created = store.get_template(first.key)["created_at"]

        second = tm.ensure(**kwargs)

        assert second.dbname == first.dbname
        assert store.get_template(first.key)["created_at"] == created
        assert pg.list("odooci_tmp_") == []
    finally:
        pg.drop(first.dbname)
        store.delete_template(first.key)


@pytest.mark.odoo
@pytest.mark.pg
def test_failed_install_raises_and_leaves_no_database(odoo_cfg, client_repo, tmp_path):
    tm, store, pg, kwargs = prepare(odoo_cfg, client_repo, tmp_path)
    broken_tree = tmp_path / "broken-tree"
    shutil.copytree(kwargs["tree"], broken_tree)
    module = broken_tree / "odooci_broken"
    module.mkdir()
    (module / "__init__.py").write_text("")
    (module / "__manifest__.py").write_text(repr({
        "name": "broken", "version": "1.0", "depends": ["base"], "data": ["data.xml"],
        "license": "LGPL-3"}))
    (module / "data.xml").write_text(
        "<odoo><record id='x' model='res.partner'>"
        "<field name='no_such_field'>1</field></record></odoo>")
    env = dataclasses.replace(kwargs["env"], addons_path=[broken_tree, *kwargs["env"].addons_path[1:]])
    kwargs.update(env=env, tree=broken_tree, roots=["odooci_broken"], scope=["base", "odooci_broken"],
                  content_key="broken")

    with pytest.raises(TemplateError, match="odooci_broken"):
        tm.ensure(**kwargs)

    assert pg.list("odooci_tmp_") == []
    assert [t["status"] for t in store.list_templates()] == ["failed"]
```

- [ ] **Step 3: Run to verify failure**

Run: `uv run pytest tests/test_templates.py -v`
Expected: FAIL — `No module named 'odoo_ci.templates'`.

- [ ] **Step 4: Implement `src/odoo_ci/templates.py`**

```python
"""Template databases: the project's scope installed once at the base revision, then cloned."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .errors import RunCancelled, TemplateError
from .odoo_cmd import OdooEnv, odoo_args
from .pgdb import PgAdmin
from .sources import Snapshot, SourceManager
from .store import Store
from .worker import run_odoo


@dataclass(frozen=True)
class Template:
    key: str
    dbname: str
    installed: list[str]
    warnings: list[str]


def template_key(version: str, shas: dict[str, str], content_key: str, scope: list[str],
                 demo: bool | None) -> str:
    payload = json.dumps({"format": 1, "version": version, "sources": shas, "client": content_key,
                          "scope": sorted(scope), "demo": demo}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


class TemplateManager:
    def __init__(self, cfg: Config, store: Store, pg: PgAdmin, sources: SourceManager):
        self.cfg = cfg
        self.store = store
        self.pg = pg
        self.sources = sources

    def ensure(self, *, project_id: int, env: OdooEnv, snapshot: Snapshot, content_key: str,
               tree: Path, roots: list[str], scope: list[str], logdir: Path,
               cancel: threading.Event) -> Template:
        key = template_key(env.version, snapshot.shas(), content_key, scope, env.demo)
        row = self.store.get_template(key)
        if row and row["status"] == "ready" and self.pg.exists(row["dbname"]):
            self.store.touch_template(key)
            return Template(key, row["dbname"], row["installed"], [])
        return self._build(key, project_id, env, snapshot, tree, roots, logdir, cancel)

    def _build(self, key, project_id, env, snapshot, tree, roots, logdir, cancel) -> Template:
        tmp, final = f"odooci_tmp_{key}", f"odooci_tpl_{key}"
        self.pg.drop(tmp)
        self.pg.drop(final)
        log = logdir / "template.log"
        errors: list[dict] = []
        started = time.monotonic()
        result = run_odoo(env, odoo_args(env, db=tmp, logfile=log, install=roots),
                          logdir / "template.events",
                          on_event=lambda ev: errors.append(ev) if ev["event"] == "log_error" else None,
                          cancel=cancel, timeout=self.cfg.run_timeout, stdout=logdir / "template.out")
        if result.cancelled:
            self.pg.drop(tmp)
            raise RunCancelled()
        if result.timed_out or result.returncode != 0:
            self.pg.drop(tmp)
            first = errors[0]["message"].splitlines()[0] if errors else "no error was logged"
            self.store.put_template(key, final, project_id, "failed", error=first)
            reason = "timed out" if result.timed_out else f"exit {result.returncode}"
            raise TemplateError(f"installing {', '.join(roots)} at the base revision failed ({reason}): "
                                f"{first}. Log: {log}")
        installed = self.pg.installed_modules(tmp)
        self.pg.rename(tmp, final)
        self.store.put_template(key, final, project_id, "ready", installed=installed,
                                snapshot={name: str(rev.path) for name, rev in snapshot.revs.items()},
                                tree=str(tree), build_seconds=time.monotonic() - started)
        self.gc()
        warnings = [f"the base install logged an error ({e['logger']}): {e['message'].splitlines()[0]}"
                    for e in errors]
        return Template(key, final, installed, warnings)

    def gc(self) -> list[str]:
        ready = [t for t in self.store.list_templates() if t["status"] == "ready"]
        dropped = []
        for template in ready[self.cfg.max_templates:]:
            self.pg.drop(template["dbname"])
            self.store.delete_template(template["key"])
            dropped.append(template["dbname"])
        keep: set[Path] = set()
        for template in self.store.list_templates():
            keep |= {Path(p) for p in (template["snapshot"] or {}).values()}
            if template["tree"]:
                keep.add(Path(template["tree"]))
        self.sources.gc(keep)
        return dropped
```

- [ ] **Step 5: Run unit + pg tests, then the Odoo tests**

Run: `uv run pytest tests/test_templates.py -v`
Expected: 2 passed, 2 skipped (no Odoo env vars).

Run:
```bash
ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 \
  uv run pytest tests/test_templates.py -v
```
Expected: 4 passed (the first Odoo test exports odoo-18.0 once into `~/.cache/odoo-ci-tests/src`, ~1 min, then installs `base` + fixtures, ~1–2 min).

- [ ] **Step 6: Commit**

```bash
git add src/odoo_ci/templates.py tests/helpers.py tests/conftest.py tests/test_templates.py
git commit -m "Add template databases with reuse and LRU cleanup

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 9: Test specs and the runner

**Files:**
- Create: `src/odoo_ci/testspec.py`, `src/odoo_ci/runner.py`
- Test: `tests/test_testspec.py`, `tests/test_runner_odoo.py` (markers `odoo`, `pg`)

**Interfaces:**
- Consumes: everything from Tasks 2–8; `parse_test_id` from `bootstrap`.
- Produces: `odoo_ci.testspec`: `specs_for_modules(modules) -> list[str]` (`["/m", …]`), `specs_for_failures(results: list[dict]) -> tuple[list[str], list[str]]` (specs, warnings), `changed_modules(paths: list[str], tree: Path, index: dict[str, ModuleInfo]) -> list[str]`.
- Produces: `odoo_ci.runner`: `MODES = ("full", "changed", "module", "tags", "failed")`, `result_from_event(event, worker, logfile) -> dict`, `log_error_result(event, worker, logfile) -> dict` (`test_id` `log:<logger>`; `module`/`klass`/`method` of the test running when it was logged, else module from the logger name), `screenshots_for(cfg, result: dict) -> list[str]`, `Runner(cfg, store, sources, templates, pg)` with `.execute(run_id: int, cancel: threading.Event) -> None` (never raises; final status in the store) and `._shards(run: dict, specs: list[str], index) -> list[list[str]]` (Task 12 replaces its body).
- Run args contract (the `args` dict stored on the run): `{"repo": str, "mode": str, "modules": list[str], "tags": str | None, "from_run": int | None}`.
- Run phases written to `runs.phase`: `resolve`, `sources`, `template`, `prepare`, `tests`. Final statuses: `passed`, `failed` (any `fail`/`error` result), `error` (install failure, crash, timeout, bad request), `cancelled`.

- [ ] **Step 1: Write the failing spec tests**

`tests/test_testspec.py`:

```python
from odoo_ci.manifest import scan_addons
from odoo_ci.testspec import changed_modules, specs_for_failures, specs_for_modules


def test_specs_for_modules():
    assert specs_for_modules(["a", "b"]) == ["/a", "/b"]


def test_specs_for_failures_are_precise_and_deduplicated():
    results = [
        {"test_id": "odoo.addons.m.tests.t.C.test_x", "module": "m", "klass": "C", "method": "test_x"},
        {"test_id": "setUpClass (odoo.addons.m.tests.t.D)", "module": "m", "klass": "D",
         "method": "setUpClass"},
        {"test_id": "log:odoo.addons.n.models", "module": "n", "klass": None, "method": None},
        {"test_id": "install", "module": None, "klass": None, "method": None},
        {"test_id": "odoo.addons.m.tests.t.C.test_x", "module": "m", "klass": "C", "method": "test_x"},
    ]
    specs, warnings = specs_for_failures(results)
    assert specs == ["/m:C.test_x", "/m:D", "/n"]
    assert warnings == ["cannot rerun install on its own; rerun its module or do a full run"]


def test_changed_modules_maps_paths_to_modules(tmp_path):
    tree = tmp_path / "client"
    for module in ("a", "psae-internal/inner"):
        (tree / module).mkdir(parents=True)
        (tree / module / "__manifest__.py").write_text("{}")
    (tree / "docs").mkdir()
    index = scan_addons([tree, tree / "psae-internal"])

    assert changed_modules(["a/models/x.py", "docs/readme.md", "README.md"], tree, index) == ["a"]
    assert changed_modules(["psae-internal"], tree, index) == ["inner"]  # submodule pointer moved
    assert changed_modules(["psae-internal/inner/x.py"], tree, index) == ["inner"]
    assert changed_modules(["gone/x.py"], tree, index) == []
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_testspec.py -v`
Expected: FAIL — `No module named 'odoo_ci.testspec'`.

- [ ] **Step 3: Implement `src/odoo_ci/testspec.py`**

```python
"""Odoo --test-tags specs, and mapping changed paths to modules."""
from __future__ import annotations

from pathlib import Path

from .manifest import ModuleInfo


def specs_for_modules(modules) -> list[str]:
    return [f"/{m}" for m in modules]


def specs_for_failures(results: list[dict]) -> tuple[list[str], list[str]]:
    specs: list[str] = []
    warnings: list[str] = []
    for r in results:
        if r["module"] is None:
            warnings.append(f"cannot rerun {r['test_id']} on its own; rerun its module or do a full run")
            continue
        if not r["klass"]:  # e.g. a log error outside any test: rerun the whole module
            spec = f"/{r['module']}"
        elif r["method"] in ("setUpClass", "tearDownClass") or not r["method"]:
            spec = f"/{r['module']}:{r['klass']}"
        else:
            spec = f"/{r['module']}:{r['klass']}.{r['method']}"
        if spec not in specs:
            specs.append(spec)
    return specs, warnings


def changed_modules(paths: list[str], tree: Path, index: dict[str, ModuleInfo]) -> list[str]:
    """Modules of the client tree touched by `paths` (relative to the repo root)."""
    found: set[str] = set()
    for path in paths:
        parts = Path(path).parts
        if not parts:
            continue
        first = parts[0]
        if first in index and index[first].path.parent == tree:
            found.add(first)
            continue
        container = tree / first
        if len(parts) >= 2 and parts[1] in index and index[parts[1]].path.parent == container:
            found.add(parts[1])
        elif len(parts) == 1 and container.is_dir():  # a submodule pointer moved
            found |= {name for name, info in index.items() if info.path.parent == container}
    return sorted(found)
```

- [ ] **Step 4: Run spec tests**

Run: `uv run pytest tests/test_testspec.py -v`
Expected: 3 passed.

- [ ] **Step 5: Write the failing runner integration tests**

`tests/test_runner_odoo.py`:

```python
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from odoo_ci.pgdb import PgAdmin
from odoo_ci.runner import Runner
from odoo_ci.sources import SourceManager
from odoo_ci.store import Store
from odoo_ci.templates import TemplateManager
from tests.helpers import build_client_repo, write_files

pytestmark = [pytest.mark.odoo, pytest.mark.pg]


@pytest.fixture(scope="module")
def stack(odoo_cfg, tmp_path_factory):
    fixtures = Path(__file__).parent / "fixtures"
    tmp = tmp_path_factory.mktemp("runner")
    version = next(iter(odoo_cfg.versions))
    repo = build_client_repo(tmp, fixtures, version)
    store = Store(tmp / "s.sqlite")
    pg = PgAdmin(odoo_cfg.postgres, odoo_cfg.data_dir / "odoo")
    sources = SourceManager(odoo_cfg)
    templates = TemplateManager(odoo_cfg, store, pg, sources)
    runner = Runner(odoo_cfg, store, sources, templates, pg)
    yield SimpleNamespace(repo=repo, store=store, pg=pg, runner=runner, version=version)
    for t in store.list_templates():
        pg.drop(t["dbname"])


def start(stack, mode, cancel_after=None, **args):
    pid = stack.store.upsert_project(stack.repo, stack.repo.name, stack.version)
    payload = {"repo": str(stack.repo), "mode": mode, "modules": [], "tags": None, "from_run": None}
    payload.update(args)
    run_id = stack.store.create_run(pid, mode, payload)
    cancel = threading.Event()
    if cancel_after is not None:
        threading.Timer(cancel_after, cancel.set).start()
    stack.runner.execute(run_id, cancel)
    return stack.store.get_run(run_id)


def outcomes(stack, run_id):
    return {(r["klass"], r["method"]): r["status"] for r in stack.store.results(run_id) if r["klass"]}


def test_module_run_reports_every_outcome_and_cleans_up(stack):
    run = start(stack, "module", modules=["odooci_fixture", "odooci_fixture_two"])

    assert run["status"] == "failed", run["error"]
    got = outcomes(stack, run["id"])
    assert got[("TestFixtureOutcomes", "test_pass")] == "pass"
    assert got[("TestFixtureOutcomes", "test_fail")] == "fail"
    assert got[("TestFixtureOutcomes", "test_error")] == "error"
    assert got[("TestFixtureOutcomes", "test_skip")] == "skip"
    assert got[("TestFixtureSetupError", "setUpClass")] == "error"
    assert got[("TestFixtureTwo", "test_two_pass")] == "pass"
    log_ids = [r["test_id"] for r in stack.store.results(run["id"]) if r["test_id"].startswith("log:")]
    assert log_ids == ["log:odoo.addons.odooci_fixture.tests.test_fixture"]
    assert run["tags_spec"] == "/odooci_fixture,/odooci_fixture_two"
    assert run["head_sha"] and run["base_sha"] and "odoo" in run["snapshot"]
    failure = stack.store.result(next(r["id"] for r in stack.store.results(run["id"], ["fail"])))
    assert "deliberate failure" in failure["traceback"] and failure["log_tail"]
    assert stack.pg.list(f"odooci_run_{run['id']}") == []


def test_rerun_failed_runs_only_the_failures(stack):
    first = start(stack, "module", modules=["odooci_fixture"])
    rerun = start(stack, "failed", from_run=first["id"])

    assert "/odooci_fixture:TestFixtureOutcomes.test_fail" in rerun["tags_spec"]
    assert "/odooci_fixture:TestFixtureSetupError" in rerun["tags_spec"]
    assert "test_pass" not in rerun["tags_spec"]
    assert ("TestFixtureOutcomes", "test_pass") not in outcomes(stack, rerun["id"])
    assert outcomes(stack, rerun["id"])[("TestFixtureOutcomes", "test_fail")] == "fail"


def test_changed_mode_runs_changed_modules_and_reuses_the_template(stack):
    templates_before = len(stack.store.list_templates())
    test_file = stack.repo / "odooci_fixture_two" / "tests" / "test_two.py"
    original = test_file.read_text()
    test_file.write_text(original + "\n# touched\n")
    try:
        run = start(stack, "changed")
    finally:
        test_file.write_text(original)

    assert run["status"] == "passed", run["error"]
    assert run["tags_spec"] == "/odooci_fixture_two"
    assert len(stack.store.list_templates()) == templates_before


def test_nothing_changed_passes_with_a_warning(stack):
    run = start(stack, "changed")
    assert run["status"] == "passed" and run["tags_spec"] == ""
    assert any("no module changed" in w for w in run["warnings"])


def test_broken_new_module_ends_in_error_with_an_install_result(stack):
    write_files(stack.repo, {
        "odooci_broken/__init__.py": "",
        "odooci_broken/__manifest__.py": repr({"name": "broken", "version": "1.0", "depends": ["base"],
                                               "data": ["data.xml"], "license": "LGPL-3"}),
        "odooci_broken/data.xml": "<odoo><record id='x' model='res.partner'>"
                                  "<field name='no_such_field'>1</field></record></odoo>",
    })
    try:
        run = start(stack, "changed")
    finally:
        shutil.rmtree(stack.repo / "odooci_broken")

    assert run["status"] == "error"
    [install] = [r for r in stack.store.results(run["id"]) if r["test_id"] == "install"]
    assert "odooci_broken" in install["message"]
    assert stack.store.result(install["id"])["log_tail"]
    assert stack.pg.list(f"odooci_run_{run['id']}") == []


def test_cancel_marks_the_run_cancelled_and_drops_its_databases(stack):
    started = time.monotonic()
    run = start(stack, "tags", cancel_after=5, tags="odooci_slow")
    assert run["status"] == "cancelled"
    assert time.monotonic() - started < 60  # did not wait for the 120 s test
    assert stack.pg.list(f"odooci_run_{run['id']}") == []
    leftovers = subprocess.run(["pgrep", "-f", f"odooci_run_{run['id']}"], capture_output=True)
    assert leftovers.returncode == 1  # no Odoo process left for this run
```

- [ ] **Step 6: Implement `src/odoo_ci/runner.py`**

```python
"""Executes one run end to end: resolve → sources → template → prepare → tests."""
from __future__ import annotations

import logging
import re
import shutil
import threading
import time
from pathlib import Path

from .bootstrap import parse_test_id
from .config import Config
from .errors import OdooCiError, RunCancelled, RunError
from .gitutil import changed_paths, content_key, is_dirty, merge_base, rev_parse
from .manifest import ModuleInfo, scan_addons
from .odoo_cmd import OdooEnv, build_odoo_env, odoo_args
from .pgdb import PgAdmin
from .project import resolve_project
from .scope import client_modules, compute_scope, dependents
from .sources import SourceManager
from .store import Store
from .templates import TemplateManager
from .testspec import changed_modules, specs_for_failures, specs_for_modules
from .worker import run_odoo, tail_lines

_logger = logging.getLogger(__name__)

MODES = ("full", "changed", "module", "tags", "failed")
LOGGER_MODULE = re.compile(r"^odoo\.addons\.(\w+)")
CHROME_BINARIES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")


def result_from_event(event: dict, worker: int | None, logfile: Path) -> dict:
    failed = event["status"] in ("fail", "error")
    return {"test_id": event["test"], "module": event.get("module"), "klass": event.get("klass"),
            "method": event.get("method"), "status": event["status"], "duration": event.get("duration"),
            "message": event.get("message"), "traceback": event.get("traceback"),
            "log_tail": tail_lines(logfile, 40) if failed else None, "worker": worker,
            "logfile": str(logfile)}


def log_error_result(event: dict, worker: int | None, logfile: Path) -> dict:
    """An ERROR log line outside an assertion; klass/method name the test running at the time."""
    during = parse_test_id(event["test"]) if event.get("test") else {"module": None, "klass": None,
                                                                         "method": None}
    by_logger = LOGGER_MODULE.match(event["logger"])
    module = during["module"] or (by_logger.group(1) if by_logger else None)
    return {"test_id": f"log:{event['logger']}", "module": module,
            "klass": during["klass"], "method": during["method"], "status": "error", "duration": None,
            "message": event["message"], "traceback": event.get("traceback"),
            "log_tail": tail_lines(logfile, 40), "worker": worker, "logfile": str(logfile)}


def screenshots_for(cfg: Config, result: dict) -> list[str]:
    shots = cfg.data_dir / "runs" / str(result["run_id"]) / "screenshots"
    if not shots.is_dir() or not result.get("method"):
        return []
    return sorted(str(p) for p in shots.rglob("*.png") if result["method"] in p.name)


class Runner:
    def __init__(self, cfg: Config, store: Store, sources: SourceManager,
                 templates: TemplateManager, pg: PgAdmin):
        self.cfg = cfg
        self.store = store
        self.sources = sources
        self.templates = templates
        self.pg = pg

    def execute(self, run_id: int, cancel: threading.Event) -> None:
        run = self.store.get_run(run_id)
        if run is None or run["status"] != "queued":
            return
        self.store.update_run(run_id, status="running", phase="resolve", started_at=time.time())
        dbs: list[str] = []
        try:
            status = self._execute(run, cancel, dbs)
            self.store.update_run(run_id, status=status, phase=None, finished_at=time.time())
        except RunCancelled:
            self.store.update_run(run_id, status="cancelled", phase=None, finished_at=time.time())
        except OdooCiError as e:
            self.store.update_run(run_id, status="error", phase=None, error=str(e), finished_at=time.time())
        except Exception as e:  # keep the daemon alive; the crash is recorded on the run
            _logger.exception("run %s crashed", run_id)
            self.store.update_run(run_id, status="error", phase=None, error=f"internal error: {e!r}",
                                  finished_at=time.time())
        finally:
            for db in dbs:
                try:
                    self.pg.drop(db)
                except Exception:
                    _logger.exception("could not drop %s", db)

    @staticmethod
    def _check(cancel: threading.Event) -> None:
        if cancel.is_set():
            raise RunCancelled()

    def _execute(self, run: dict, cancel: threading.Event, dbs: list[str]) -> str:
        run_id, args, mode = run["id"], run["args"], run["mode"]
        rdir = self.cfg.data_dir / "runs" / str(run_id)
        rdir.mkdir(parents=True, exist_ok=True)
        project = resolve_project(Path(run["project_root"]), self.cfg)
        root, settings = project.root, project.settings
        base = merge_base(root, "HEAD", project.base_ref)
        self.store.update_run(run_id, head_sha=rev_parse(root, "HEAD"), base_sha=base,
                              dirty=int(is_dirty(root)), phase="sources")
        snapshot = self.sources.current(project.version)
        base_tree, warnings = self.sources.export_client_tree(project, base)
        self.store.update_run(run_id, snapshot=snapshot.shas())
        for warning in warnings:
            self.store.add_warning(run_id, warning)
        self._check(cancel)

        self.store.update_run(run_id, phase="template")
        base_env = build_odoo_env(self.cfg, project, snapshot, base_tree)
        base_roots = client_modules(base_tree, settings.modules, settings.exclude_modules)
        template = self.templates.ensure(
            project_id=run["project_id"], env=base_env, snapshot=snapshot,
            content_key=content_key(root, base), tree=base_tree, roots=base_roots,
            scope=compute_scope(base_roots, scan_addons(base_env.scan_dirs())),
            logdir=rdir, cancel=cancel)
        for warning in template.warnings:
            self.store.add_warning(run_id, warning)
        self._check(cancel)

        env = build_odoo_env(self.cfg, project, snapshot, root)
        index = scan_addons(env.scan_dirs())
        roots = client_modules(root, settings.modules, settings.exclude_modules)
        scope = compute_scope(roots, index)
        changed = changed_modules(changed_paths(root, base), root, index)
        installed = set(template.installed)
        to_install = sorted(set(scope) - installed)
        to_update = sorted(m for m in changed if m in installed)
        available = installed | set(to_install)

        specs = self._specs(run_id, mode, args, available=available, roots=roots,
                            changed=changed, index=index)
        self.store.update_run(run_id, tags_spec=",".join(specs))
        if not specs:
            return "passed"

        self.store.update_run(run_id, phase="prepare")
        prepared = f"odooci_run_{run_id}"
        dbs.append(prepared)
        self.pg.clone(template.dbname, prepared)
        if (to_install or to_update) and not self._prepare(run_id, env, prepared, to_install,
                                                            to_update, rdir, cancel):
            return "error"
        self._check(cancel)

        self.store.update_run(run_id, phase="tests")
        return self._run_tests(run_id, env, prepared, self._shards(run, specs, index), rdir, cancel, dbs)

    def _specs(self, run_id: int, mode: str, args: dict, *, available: set[str], roots: list[str],
               changed: list[str], index: dict[str, ModuleInfo]) -> list[str]:
        if mode == "full":
            return specs_for_modules(sorted(available))
        if mode == "changed":
            targets = (dependents(set(changed), roots, index) | set(changed)) & available
            if not targets:
                self.store.add_warning(run_id, "no module changed compared to the base branch; "
                                               "nothing to run")
            return specs_for_modules(sorted(targets))
        if mode == "module":
            unknown = [m for m in args["modules"] if m not in available]
            if unknown:
                raise RunError(f"not installed in this project: {', '.join(unknown)}")
            return specs_for_modules(args["modules"])
        if mode == "tags":
            return [args["tags"]]
        if mode == "failed":
            specs, warnings = specs_for_failures(self.store.results(args["from_run"], ["fail", "error"]))
            for warning in warnings:
                self.store.add_warning(run_id, warning)
            if not specs:
                self.store.add_warning(run_id, f"run {args['from_run']} has no failures to rerun")
            return specs
        raise RunError(f"unknown mode {mode!r}")

    def _shards(self, run: dict, specs: list[str], index: dict[str, ModuleInfo]) -> list[list[str]]:
        return [specs]

    def _prepare(self, run_id: int, env: OdooEnv, db: str, to_install: list[str],
                 to_update: list[str], rdir: Path, cancel: threading.Event) -> bool:
        log = rdir / "prepare.log"
        errors: list[dict] = []
        result = run_odoo(env, odoo_args(env, db=db, logfile=log, install=to_install, update=to_update),
                          rdir / "prepare.events",
                          on_event=lambda ev: errors.append(ev) if ev["event"] == "log_error" else None,
                          cancel=cancel, timeout=self.cfg.run_timeout, stdout=rdir / "prepare.out")
        if result.cancelled:
            raise RunCancelled()
        for event in errors:
            self.store.add_result(run_id, log_error_result(event, None, log))
        if result.timed_out or result.returncode != 0:
            modules = ", ".join(to_install + to_update)
            self.store.add_result(run_id, {
                "test_id": "install", "module": None, "klass": None, "method": None, "status": "error",
                "duration": None,
                "message": f"installing/updating {modules} failed (exit {result.returncode})",
                "traceback": errors[-1]["traceback"] if errors else None,
                "log_tail": tail_lines(log, 60), "worker": None, "logfile": str(log)})
            self.store.update_run(run_id, error="module install/update failed; see the 'install' result")
            return False
        return True

    def _run_tests(self, run_id: int, env: OdooEnv, prepared: str, shards: list[list[str]],
                   rdir: Path, cancel: threading.Event, dbs: list[str]) -> str:
        self.store.update_run(run_id, workers=len(shards))
        if not any(shutil.which(b) for b in CHROME_BINARIES):
            self.store.add_warning(run_id, "Chrome not found: browser tours are skipped here, "
                                           "but runbot runs them")
        problems: list[str] = []

        def work(i: int, specs: list[str]) -> None:
            db = prepared
            if len(shards) > 1:
                db = f"{prepared}_w{i}"
                dbs.append(db)
                self.pg.clone(prepared, db)
            log = rdir / f"worker-{i}.log"

            def on_event(event: dict) -> None:
                if event["event"] == "result":
                    self.store.add_result(run_id, result_from_event(event, i, log))
                elif event["event"] == "log_error":
                    self.store.add_result(run_id, log_error_result(event, i, log))

            result = run_odoo(env, odoo_args(env, db=db, logfile=log, test_tags=",".join(specs),
                                             http_port=self.cfg.http_port_base + i,
                                             screenshots=rdir / "screenshots"),
                              rdir / f"worker-{i}.events", on_event=on_event, cancel=cancel,
                              timeout=self.cfg.run_timeout, stdout=rdir / f"worker-{i}.out")
            if result.cancelled:
                return
            reason = "the worker timed out" if result.timed_out else "the worker stopped during this test"
            for test_id in result.unfinished:
                self.store.add_result(run_id, {"test_id": test_id, **parse_test_id(test_id),
                                               "status": "error", "message": reason,
                                               "log_tail": tail_lines(log, 60), "worker": i,
                                               "logfile": str(log)})
            if result.timed_out:
                problems.append(f"worker {i} timed out after {self.cfg.run_timeout}s")
            elif result.returncode not in (0, 1):
                problems.append(f"worker {i} exited with code {result.returncode}; see {log}")

        if len(shards) == 1:
            work(0, shards[0])
        else:
            threads = [threading.Thread(target=work, args=(i, s), name=f"odoo-ci-worker-{i}")
                       for i, s in enumerate(shards)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self._check(cancel)
        if problems:
            self.store.update_run(run_id, error="; ".join(problems))
            return "error"
        counts = self.store.get_run(run_id)["counts"]
        return "failed" if counts.get("fail") or counts.get("error") else "passed"
```

- [ ] **Step 7: Run the runner tests against Odoo 18**

Run:
```bash
ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 \
  uv run pytest tests/test_runner_odoo.py -v
```
Expected: 6 passed (several minutes: one template build, then ~30–90 s per run).

- [ ] **Step 8: Run the whole suite**

Run: `uv run pytest -v`
Expected: all non-Odoo tests pass; Odoo tests skipped.

- [ ] **Step 9: Commit**

```bash
git add src/odoo_ci/testspec.py src/odoo_ci/runner.py tests/test_testspec.py tests/test_runner_odoo.py
git commit -m "Add the runner: template, prepare and test phases with structured results

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 10: Daemon and HTTP client

**Files:**
- Create: `src/odoo_ci/daemon/__init__.py` (empty), `src/odoo_ci/daemon/app.py`, `src/odoo_ci/daemon/executor.py`, `src/odoo_ci/daemon/fetcher.py`, `src/odoo_ci/daemon/__main__.py`, `src/odoo_ci/client.py`
- Test: `tests/test_daemon.py`

**Interfaces:**
- Consumes: `Store`, `Runner.execute`, `SourceManager.status/fetch_all`, `resolve_project`, `repo_root`, `fetch`, `MODES`, `screenshots_for`, `PgAdmin.list/drop`.
- Produces: `odoo_ci.daemon.executor`: `Executor(store, runner)` with `.start()`, `.wake()`, `.cancel(run_id) -> bool`, `.stop(timeout=30)`; `startup_cleanup(store, pg) -> dict` (`{"aborted": int, "dropped": list[str]}`).
- Produces: `odoo_ci.daemon.fetcher`: `Fetcher(cfg, store, sources, check_every=900)` with `.start()` and `.tick(now: float) -> bool`.
- Produces: `odoo_ci.daemon.app`: `RunCreate` (pydantic), `create_app(cfg, store, executor, sources) -> FastAPI`. Routes: `GET /health`, `POST /runs`, `GET /runs?repo=&limit=`, `GET /runs/{id}`, `GET /runs/{id}/results?status=a,b`, `GET /results/{id}`, `POST /runs/{id}/cancel`, `POST /runs/{id}/rerun-failed`, `GET /sources`, `POST /sources/fetch`, `POST /shutdown`. User errors → 400 `{"detail": message}`; unknown ids → 404.
- Produces: `odoo_ci.client`: `DaemonError(OdooCiError)`, `WaitTimeout(Exception)` with `.run`, `DaemonClient(cfg, http=None)` with `.healthy() -> bool`, `.ensure_running()`, `.call(method, path, **kw) -> dict`, `.wait(run_id, timeout, on_change=None) -> dict`.

- [ ] **Step 1: Write the failing tests**

`tests/test_daemon.py`:

```python
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from odoo_ci.client import DaemonClient, DaemonError, WaitTimeout
from odoo_ci.config import SourceRepo, VersionConfig
from odoo_ci.daemon.app import create_app
from odoo_ci.daemon.executor import Executor, startup_cleanup
from odoo_ci.daemon.fetcher import Fetcher
from odoo_ci.store import Store
from tests.helpers import add_origin, make_config, make_repo, manifest


class FakeRunner:
    def __init__(self, store):
        self.store = store
        self.block = False
        self.started = threading.Event()
        self.saw_cancel = None

    def execute(self, run_id, cancel):
        self.store.update_run(run_id, status="running")
        self.started.set()
        if self.block:
            cancel.wait(10)
            self.saw_cancel = cancel.is_set()
            self.store.update_run(run_id, status="cancelled", finished_at=time.time())
            return
        self.store.add_result(run_id, {"test_id": "odoo.addons.m.tests.t.C.test_x", "module": "m",
                                       "klass": "C", "method": "test_x", "status": "fail",
                                       "message": "boom", "traceback": "TB"})
        self.store.update_run(run_id, status="failed", finished_at=time.time())


class FakeSources:
    def status(self):
        return {"18.0": {"odoo": {"path": "/o", "branch": "origin/18.0", "sha": "abc"}}}

    def fetch_all(self):
        return {"18.0/odoo": "ok"}


@pytest.fixture
def api(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"a/__manifest__.py": manifest()}, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    store = Store(tmp_path / "s.sqlite")
    runner = FakeRunner(store)
    executor = Executor(store, runner)
    executor.start()
    http = TestClient(create_app(cfg, store, executor, FakeSources()))
    yield SimpleNamespace(http=http, store=store, runner=runner, repo=repo, executor=executor,
                          client=DaemonClient(cfg, http=http))
    executor.stop()


def wait_for(api, run_id, statuses, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = api.http.get(f"/runs/{run_id}").json()
        if run["status"] in statuses:
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} never reached {statuses}")


def create(api, **body):
    payload = {"repo": str(api.repo / "a"), "mode": "full"}
    payload.update(body)
    return api.http.post("/runs", json=payload)


def test_run_is_executed_and_results_are_served(api):
    run_id = create(api).json()["run_id"]
    run = wait_for(api, run_id, {"failed"})

    assert run["project_name"] == "psae-acme" and run["counts"] == {"fail": 1}
    assert run["args"]["repo"] == str(api.repo)  # normalized to the repo root
    listed = api.http.get(f"/runs/{run_id}/results", params={"status": "fail,error"}).json()["results"]
    assert len(listed) == 1 and "traceback" not in listed[0]
    detail = api.http.get(f"/results/{listed[0]['id']}").json()
    assert detail["traceback"] == "TB" and detail["screenshots"] == []
    assert api.http.get("/runs", params={"repo": str(api.repo)}).json()["runs"][0]["id"] == run_id


@pytest.mark.parametrize("body,reason", [
    ({"repo": "/"}, "not inside a git repository"),
    ({"mode": "bogus"}, "mode must be one of"),
    ({"mode": "module"}, "needs at least one module"),
    ({"mode": "tags"}, "needs tags"),
    ({"mode": "failed", "from_run": 999}, "existing from_run"),
])
def test_bad_requests_are_400_with_a_reason(api, body, reason):
    response = create(api, **body)
    assert response.status_code == 400 and reason in response.json()["detail"]


def test_unknown_ids_are_404(api):
    assert api.http.get("/runs/999").status_code == 404
    assert api.http.get("/results/999").status_code == 404
    assert api.http.post("/runs/999/rerun-failed").status_code == 404


def test_rerun_failed_queues_a_failed_mode_run(api):
    first = create(api).json()["run_id"]
    wait_for(api, first, {"failed"})
    second = api.http.post(f"/runs/{first}/rerun-failed").json()["run_id"]
    run = api.http.get(f"/runs/{second}").json()
    assert run["mode"] == "failed" and run["args"]["from_run"] == first


def test_cancel_running_and_queued_runs(api):
    api.runner.block = True
    running = create(api).json()["run_id"]
    assert api.runner.started.wait(5)
    queued = create(api).json()["run_id"]

    assert api.http.post(f"/runs/{queued}/cancel").json() == {"cancelled": True}
    assert api.http.get(f"/runs/{queued}").json()["status"] == "cancelled"
    assert api.http.post(f"/runs/{running}/cancel").json() == {"cancelled": True}
    wait_for(api, running, {"cancelled"})
    assert api.runner.saw_cancel is True


def test_sources_endpoints(api):
    data = api.http.get("/sources").json()
    assert data["versions"]["18.0"]["odoo"]["sha"] == "abc" and data["last_fetch"] is None
    assert api.http.post("/sources/fetch").json() == {"results": {"18.0/odoo": "ok"}}
    assert api.http.get("/sources").json()["last_fetch"] is not None


def test_client_surfaces_errors_and_waits(api):
    with pytest.raises(DaemonError, match="mode must be one of"):
        api.client.call("POST", "/runs", json={"repo": str(api.repo), "mode": "bogus"})
    run_id = api.client.call("POST", "/runs", json={"repo": str(api.repo), "mode": "full"})["run_id"]
    seen = []
    assert api.client.wait(run_id, 10, seen.append)["status"] == "failed"
    assert seen[-1]["status"] == "failed"

    api.runner.block = True
    blocked = api.client.call("POST", "/runs", json={"repo": str(api.repo), "mode": "full"})["run_id"]
    with pytest.raises(WaitTimeout) as info:
        api.client.wait(blocked, 0.5)
    assert info.value.run["id"] == blocked
    api.http.post(f"/runs/{blocked}/cancel")


class FakePg:
    def __init__(self, names):
        self.names, self.dropped = names, []

    def list(self, prefix="odooci_"):
        return [n for n in self.names if n.startswith(prefix)]

    def drop(self, name):
        self.dropped.append(name)


def test_startup_cleanup_aborts_running_runs_and_drops_leftover_databases(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path, "r", "18.0")
    running = store.create_run(pid, "full", {})
    store.update_run(running, status="running")
    pg = FakePg(["odooci_run_5", "odooci_run_5_w1", "odooci_tmp_abc", "odooci_tpl_keep"])

    report = startup_cleanup(store, pg)

    assert report == {"aborted": 1, "dropped": ["odooci_run_5", "odooci_run_5_w1", "odooci_tmp_abc"]}
    assert pg.dropped == report["dropped"]
    assert store.get_run(running)["status"] == "aborted"


def test_fetcher_runs_once_per_interval(tmp_path):
    cfg = make_config(tmp_path / "data", fetch_interval_hours=24)
    store = Store(tmp_path / "s.sqlite")
    fetcher = Fetcher(cfg, store, FakeSources())
    now = 1_000_000.0
    assert fetcher.tick(now) is True
    assert fetcher.tick(now + 60) is False
    assert fetcher.tick(now + 25 * 3600) is True
    assert store.get_meta("last_fetch") == str(now + 25 * 3600)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_daemon.py -v`
Expected: FAIL — `No module named 'odoo_ci.client'`.

- [ ] **Step 3: Implement `src/odoo_ci/daemon/executor.py`**

```python
"""Runs queued runs one at a time in a background thread."""
from __future__ import annotations

import logging
import threading
import time

from ..store import Store

_logger = logging.getLogger(__name__)


class Executor:
    def __init__(self, store: Store, runner):
        self.store = store
        self.runner = runner
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._current: tuple[int, threading.Event] | None = None
        self._thread = threading.Thread(target=self._loop, name="odoo-ci-executor", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def cancel(self, run_id: int) -> bool:
        with self._lock:
            if self._current and self._current[0] == run_id:
                self._current[1].set()
                return True
        run = self.store.get_run(run_id)
        if run and run["status"] == "queued":
            self.store.update_run(run_id, status="cancelled", finished_at=time.time())
            return True
        return False

    def stop(self, timeout: float = 30) -> None:
        self._stopping.set()
        with self._lock:
            if self._current:
                self._current[1].set()
        self._wake.set()
        self._thread.join(timeout)

    def _loop(self) -> None:
        while not self._stopping.is_set():
            run_id = self.store.next_queued()
            if run_id is None:
                self._wake.wait(5)
                self._wake.clear()
                continue
            cancel = threading.Event()
            with self._lock:
                self._current = (run_id, cancel)
            try:
                self.runner.execute(run_id, cancel)
            except Exception:
                _logger.exception("run %s crashed the executor", run_id)
            finally:
                with self._lock:
                    self._current = None


def startup_cleanup(store: Store, pg) -> dict:
    """After a crash/restart: mark interrupted runs aborted and drop their databases."""
    aborted = store.abort_unfinished()
    dropped = [db for db in pg.list() if db.startswith(("odooci_run_", "odooci_tmp_"))]
    for db in dropped:
        pg.drop(db)
    return {"aborted": aborted, "dropped": dropped}
```

- [ ] **Step 4: Implement `src/odoo_ci/daemon/fetcher.py`**

```python
"""Daily `git fetch` of the configured sources and of active projects' base branches."""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from ..config import Config
from ..errors import OdooCiError
from ..gitutil import fetch
from ..project import resolve_project
from ..store import Store

_logger = logging.getLogger(__name__)


class Fetcher:
    def __init__(self, cfg: Config, store: Store, sources, check_every: float = 900):
        self.cfg = cfg
        self.store = store
        self.sources = sources
        self.check_every = check_every

    def start(self) -> None:
        threading.Thread(target=self._loop, name="odoo-ci-fetcher", daemon=True).start()

    def _loop(self) -> None:
        while True:
            try:
                self.tick(time.time())
            except Exception:
                _logger.exception("daily fetch failed")
            time.sleep(self.check_every)

    def tick(self, now: float) -> bool:
        last = float(self.store.get_meta("last_fetch") or 0)
        if now - last < self.cfg.fetch_interval_hours * 3600:
            return False
        results = self.sources.fetch_all()
        for project in self.store.active_projects():
            key = f"project/{project['name']}"
            try:
                resolved = resolve_project(Path(project["root"]), self.cfg)
                fetch(resolved.root, resolved.base_ref)
                results[key] = "ok"
            except OdooCiError as e:
                results[key] = str(e)
        self.store.set_meta("last_fetch", str(now))
        self.store.set_meta("last_fetch_results", json.dumps(results))
        return True
```

- [ ] **Step 5: Implement `src/odoo_ci/daemon/app.py`**

```python
"""HTTP API of the daemon (127.0.0.1 only). The CLI is its client."""
from __future__ import annotations

import json
import os
import signal
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import __version__
from ..config import Config
from ..errors import OdooCiError
from ..gitutil import repo_root
from ..project import resolve_project
from ..runner import MODES, screenshots_for
from ..store import Store


class RunCreate(BaseModel):
    repo: str
    mode: str = "changed"
    modules: list[str] = []
    tags: str | None = None
    from_run: int | None = None


def create_app(cfg: Config, store: Store, executor, sources) -> FastAPI:
    app = FastAPI(title="odoo-ci", version=__version__)

    @app.exception_handler(OdooCiError)
    async def user_error(_request, exc: OdooCiError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    def run_or_404(run_id: int) -> dict:
        run = store.get_run(run_id)
        if run is None:
            raise HTTPException(404, f"run {run_id} not found")
        return run

    @app.get("/health")
    def health():
        return {"ok": True, "version": __version__, "pid": os.getpid()}

    @app.post("/runs")
    def create_run(body: RunCreate):
        if body.mode not in MODES:
            raise HTTPException(400, f"mode must be one of {', '.join(MODES)}")
        if body.mode == "module" and not body.modules:
            raise HTTPException(400, "mode 'module' needs at least one module")
        if body.mode == "tags" and not body.tags:
            raise HTTPException(400, "mode 'tags' needs tags")
        if body.mode == "failed" and (body.from_run is None or store.get_run(body.from_run) is None):
            raise HTTPException(400, "mode 'failed' needs an existing from_run")
        project = resolve_project(Path(body.repo), cfg)
        project_id = store.upsert_project(project.root, project.name, project.version)
        args = body.model_dump()
        args["repo"] = str(project.root)
        run_id = store.create_run(project_id, body.mode, args)
        executor.wake()
        return {"run_id": run_id}

    @app.get("/runs")
    def list_runs(repo: str | None = None, limit: int = 20):
        root = repo_root(Path(repo)) if repo else None
        return {"runs": store.list_runs(root, limit)}

    @app.get("/runs/{run_id}")
    def get_run(run_id: int):
        return run_or_404(run_id)

    @app.get("/runs/{run_id}/results")
    def run_results(run_id: int, status: str | None = None):
        run_or_404(run_id)
        statuses = [s for s in (status or "").split(",") if s] or None
        return {"results": store.results(run_id, statuses)}

    @app.get("/results/{result_id}")
    def result_detail(result_id: int):
        result = store.result(result_id)
        if result is None:
            raise HTTPException(404, f"result {result_id} not found")
        result["screenshots"] = screenshots_for(cfg, result)
        return result

    @app.post("/runs/{run_id}/cancel")
    def cancel(run_id: int):
        run_or_404(run_id)
        return {"cancelled": executor.cancel(run_id)}

    @app.post("/runs/{run_id}/rerun-failed")
    def rerun_failed(run_id: int):
        run = run_or_404(run_id)
        args = {"repo": run["project_root"], "mode": "failed", "modules": [], "tags": None,
                "from_run": run_id}
        new_id = store.create_run(run["project_id"], "failed", args)
        executor.wake()
        return {"run_id": new_id}

    @app.get("/sources")
    def sources_status():
        raw = store.get_meta("last_fetch_results")
        return {"versions": sources.status(), "last_fetch": store.get_meta("last_fetch"),
                "last_fetch_results": json.loads(raw) if raw else None}

    @app.post("/sources/fetch")
    def sources_fetch():
        results = sources.fetch_all()
        store.set_meta("last_fetch", str(time.time()))
        store.set_meta("last_fetch_results", json.dumps(results))
        return {"results": results}

    @app.post("/shutdown")
    def shutdown():
        threading.Timer(0.2, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
        return {"ok": True}

    return app
```

- [ ] **Step 6: Implement `src/odoo_ci/daemon/__main__.py`**

```python
"""`python -m odoo_ci.daemon`: the background service the CLI talks to."""
from __future__ import annotations

import json
import logging
import os

import uvicorn

from ..config import load_config
from ..pgdb import PgAdmin
from ..runner import Runner
from ..sources import SourceManager
from ..store import Store
from ..templates import TemplateManager
from .app import create_app
from .executor import Executor, startup_cleanup
from .fetcher import Fetcher


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    store = Store(cfg.data_dir / "odoo-ci.sqlite")
    pg = PgAdmin(cfg.postgres, cfg.data_dir / "odoo")
    logging.getLogger("odoo_ci").info("startup cleanup: %s", startup_cleanup(store, pg))
    sources = SourceManager(cfg)
    runner = Runner(cfg, store, sources, TemplateManager(cfg, store, pg, sources), pg)
    executor = Executor(store, runner)
    executor.start()
    Fetcher(cfg, store, sources).start()
    state = cfg.data_dir / "daemon.json"
    state.write_text(json.dumps({"pid": os.getpid(), "port": cfg.daemon_port}))
    try:
        uvicorn.run(create_app(cfg, store, executor, sources), host="127.0.0.1",
                    port=cfg.daemon_port, log_level="warning")
    finally:
        executor.stop()
        state.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
```

- [ ] **Step 7: Implement `src/odoo_ci/client.py`**

```python
"""HTTP client for the daemon; starts the daemon on first use."""
from __future__ import annotations

import subprocess
import sys
import time

import httpx

from .config import Config
from .errors import OdooCiError
from .store import TERMINAL


class DaemonError(OdooCiError):
    pass


class WaitTimeout(Exception):
    def __init__(self, run: dict):
        super().__init__(f"run {run['id']} still {run['status']}")
        self.run = run


class DaemonClient:
    def __init__(self, cfg: Config, http: httpx.Client | None = None):
        self.cfg = cfg
        self._external = http is not None
        self.http = http or httpx.Client(base_url=f"http://127.0.0.1:{cfg.daemon_port}", timeout=30)

    def healthy(self) -> bool:
        try:
            return self.http.get("/health").status_code == 200
        except httpx.HTTPError:
            return False

    def ensure_running(self) -> None:
        if self._external or self.healthy():
            return
        self.cfg.data_dir.mkdir(parents=True, exist_ok=True)
        log = self.cfg.data_dir / "daemon.log"
        with log.open("ab") as out:
            subprocess.Popen([sys.executable, "-m", "odoo_ci.daemon"], stdout=out,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.healthy():
                return
            time.sleep(0.3)
        raise DaemonError(f"the odoo-ci daemon did not start; see {log}")

    def call(self, method: str, path: str, **kwargs) -> dict:
        self.ensure_running()
        try:
            response = self.http.request(method, path, **kwargs)
        except httpx.HTTPError as e:
            raise DaemonError(f"cannot reach the odoo-ci daemon: {e}") from e
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = response.text
            raise DaemonError(str(detail))
        return response.json()

    def wait(self, run_id: int, timeout: float, on_change=None) -> dict:
        deadline = time.monotonic() + timeout
        last = None
        while True:
            run = self.call("GET", f"/runs/{run_id}")
            state = (run["status"], run.get("phase"))
            if on_change and state != last:
                on_change(run)
                last = state
            if run["status"] in TERMINAL:
                return run
            if time.monotonic() > deadline:
                raise WaitTimeout(run)
            time.sleep(min(2.0, max(0.05, deadline - time.monotonic())))
```

- [ ] **Step 8: Run tests**

Run: `uv run pytest tests/test_daemon.py -v`
Expected: 13 passed.

- [ ] **Step 9: Commit**

```bash
git add src/odoo_ci/daemon src/odoo_ci/client.py tests/test_daemon.py
git commit -m "Add the daemon (API, executor, daily fetch) and its client

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 11: CLI

**Files:**
- Create: `src/odoo_ci/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `DaemonClient`, `DaemonError`, `WaitTimeout` (Task 10); `config_from_odools`, `load_config`, `odoo_ci.config.CONFIG_PATH` (Task 1).
- Produces: Typer `app` (entry point `odoo-ci`) with commands `run`, `status`, `results`, `failures`, `failure`, `rerun-failed`, `cancel`, `sources status|fetch`, `daemon start|stop|status`, `config init`. Module-level `_client() -> DaemonClient` (tests monkeypatch it). Exit codes: `0` success / run passed, `1` run failed, `2` error / run error / cancelled / aborted / bad usage, `3` `--wait` timed out.

- [ ] **Step 1: Write the failing tests**

`tests/test_cli.py`:

```python
import json

import pytest
from typer.testing import CliRunner

from odoo_ci import cli
from odoo_ci import config as config_mod
from odoo_ci.client import DaemonError, WaitTimeout

runner = CliRunner()


class FakeClient:
    def __init__(self, responses=None, final=None, wait_error=None):
        self.responses = responses or {}
        self.final = final
        self.wait_error = wait_error
        self.calls = []

    def call(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        response = self.responses.get((method, path))
        if isinstance(response, Exception):
            raise response
        return response

    def wait(self, run_id, timeout, on_change=None):
        if self.wait_error:
            raise self.wait_error
        return self.final


def run_obj(status="passed", **extra):
    run = {"id": 7, "status": status, "mode": "changed", "phase": None, "project_name": "psae-acme",
           "version": "18.0", "counts": {"pass": 3}, "warnings": [], "error": None}
    run.update(extra)
    return run


@pytest.fixture
def fake(monkeypatch):
    client = FakeClient({("POST", "/runs"): {"run_id": 7}})
    monkeypatch.setattr(cli, "_client", lambda: client)
    return client


def test_run_defaults_to_changed_mode_and_returns_the_run_id(fake, tmp_path):
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"run_id": 7}
    _, _, kwargs = fake.calls[0]
    assert kwargs["json"] == {"repo": str(tmp_path.resolve()), "mode": "changed", "modules": [],
                              "tags": None, "from_run": None}


def test_run_rejects_two_modes(fake):
    result = runner.invoke(cli.app, ["run", "--full", "--tags", "x"])
    assert result.exit_code == 2 and "only one of" in result.output


@pytest.mark.parametrize("status,code", [("passed", 0), ("failed", 1), ("error", 2), ("cancelled", 2)])
def test_run_wait_exit_code_follows_the_run(fake, status, code):
    fake.final = run_obj(status)
    result = runner.invoke(cli.app, ["run", "--full", "--wait", "--json"])
    assert result.exit_code == code
    assert json.loads(result.stdout)["status"] == status
    assert fake.calls[0][2]["json"]["mode"] == "full"


def test_wait_timeout_exits_3(fake):
    fake.wait_error = WaitTimeout(run_obj("running", phase="tests"))
    result = runner.invoke(cli.app, ["run", "--module", "a", "-m", "b", "--wait", "--json"])
    assert result.exit_code == 3 and json.loads(result.stdout)["status"] == "running"
    assert fake.calls[0][2]["json"]["modules"] == ["a", "b"]


def test_failed_reruns_the_latest_finished_run(fake, tmp_path):
    fake.responses[("GET", "/runs")] = {"runs": [{"id": 9, "status": "running"},
                                                 {"id": 8, "status": "failed"}]}
    result = runner.invoke(cli.app, ["run", "--failed", "--repo", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    body = fake.calls[-1][2]["json"]
    assert body["mode"] == "failed" and body["from_run"] == 8


def test_failed_without_history_is_an_error(fake, tmp_path):
    fake.responses[("GET", "/runs")] = {"runs": []}
    result = runner.invoke(cli.app, ["run", "--failed", "--repo", str(tmp_path)])
    assert result.exit_code == 2 and "no finished run" in result.output


def test_failures_lists_fail_and_error_results(fake):
    fake.responses[("GET", "/runs/8/results")] = {"results": [
        {"id": 1, "status": "fail", "module": "m", "klass": "C", "method": "test_x",
         "test_id": "x", "duration": 1.0, "message": "boom\nmore"}]}
    result = runner.invoke(cli.app, ["failures", "8"])
    assert result.exit_code == 0
    assert "m:C.test_x" in result.stdout and "boom" in result.stdout and "more" not in result.stdout
    assert fake.calls[-1][2]["params"] == {"status": "fail,error"}


def test_failure_shows_traceback_and_log(fake):
    fake.responses[("GET", "/results/1")] = {
        "id": 1, "run_id": 8, "status": "fail", "test_id": "x", "module": "m", "klass": "C",
        "method": "test_x", "message": "boom", "traceback": "Traceback: boom", "log_tail": "LOG LINE",
        "logfile": "/w.log", "screenshots": ["/s.png"], "duration": 1.0}
    result = runner.invoke(cli.app, ["failure", "1"])
    assert result.exit_code == 0
    for text in ("Traceback: boom", "LOG LINE", "/w.log", "/s.png"):
        assert text in result.stdout


def test_daemon_errors_are_reported_cleanly(fake):
    fake.responses[("POST", "/runs")] = DaemonError("Odoo 15.0 is not configured")
    result = runner.invoke(cli.app, ["run"])
    assert result.exit_code == 2 and "odoo-ci: Odoo 15.0 is not configured" in result.output


def test_config_init_writes_once(monkeypatch, tmp_path):
    target = tmp_path / "cfg" / "config.toml"
    monkeypatch.setattr(config_mod, "CONFIG_PATH", target)
    odools = tmp_path / "odools.toml"
    odools.write_text('[[config]]\nname = "18.0"\nodoo_path = "/o"\naddons_paths = []\n'
                      'python_path = "/v/bin/python"\n')

    first = runner.invoke(cli.app, ["config", "init", "--from", str(odools)])
    second = runner.invoke(cli.app, ["config", "init", "--from", str(odools)])

    assert first.exit_code == 0 and '[versions."18.0"]' in target.read_text()
    assert second.exit_code == 2 and "--force" in second.output
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_cli.py -v`
Expected: FAIL — `cannot import name 'cli'`.

- [ ] **Step 3: Implement `src/odoo_ci/cli.py`**

```python
"""odoo-ci command line. Every command takes --json; shapes are documented in docs/cli-json.md."""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Optional

import typer

from . import config as config_mod
from .client import DaemonClient, WaitTimeout
from .config import config_from_odools, load_config
from .errors import OdooCiError

app = typer.Typer(no_args_is_help=True, add_completion=False,
                  help="Local, change-aware runbot for Odoo PS client repos.")
sources_app = typer.Typer(no_args_is_help=True, help="Odoo/enterprise source snapshots.")
daemon_app = typer.Typer(no_args_is_help=True, help="The background daemon.")
config_app = typer.Typer(no_args_is_help=True, help="Configuration.")
app.add_typer(sources_app, name="sources")
app.add_typer(daemon_app, name="daemon")
app.add_typer(config_app, name="config")

EXIT_BY_STATUS = {"passed": 0, "failed": 1}
FINISHED = ("passed", "failed", "error")


def _json_option():
    return typer.Option(False, "--json", help="Machine-readable output (see docs/cli-json.md).")


def _client() -> DaemonClient:
    return DaemonClient(load_config())


def _fail(message: str, code: int = 2):
    typer.echo(f"odoo-ci: {message}", err=True)
    raise typer.Exit(code)


def _get_client() -> DaemonClient:
    try:
        return _client()
    except OdooCiError as e:
        _fail(str(e))


def _call(client: DaemonClient, method: str, path: str, **kwargs) -> dict:
    try:
        return client.call(method, path, **kwargs)
    except OdooCiError as e:
        _fail(str(e))


def _emit(data: dict, as_json: bool, human: Callable[[dict], None]) -> None:
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
    else:
        human(data)


def _first_line(text: str | None) -> str:
    return text.splitlines()[0] if text else ""


def _print_run(run: dict) -> None:
    counts = run.get("counts") or {}
    summary = ", ".join(f"{n} {status}" for status, n in sorted(counts.items())) or "no results yet"
    typer.echo(f"run {run['id']} {run['status']}  [{run['mode']}] "
               f"{run.get('project_name', '')} {run.get('version', '')}".rstrip())
    typer.echo(f"  results: {summary}")
    if run.get("phase"):
        typer.echo(f"  phase: {run['phase']}")
    if run.get("error"):
        typer.echo(f"  error: {run['error']}")
    for warning in run.get("warnings") or []:
        typer.echo(f"  warning: {warning}")
    if counts.get("fail") or counts.get("error"):
        typer.echo(f"  next: odoo-ci failures {run['id']}")


def _print_runs(data: dict) -> None:
    if not data["runs"]:
        typer.echo("no runs yet")
    for run in data["runs"]:
        _print_run(run)


def _name(r: dict) -> str:
    if r["test_id"].startswith("log:"):
        return r["test_id"] + (f" (during {r['klass']}.{r['method']})" if r.get("klass") else "")
    return f"{r['module']}:{r['klass']}.{r['method']}" if r.get("klass") else r["test_id"]


def _print_results(data: dict) -> None:
    if not data["results"]:
        typer.echo("no results")
    for r in data["results"]:
        name = _name(r)
        duration = f"{r['duration']:.1f}s" if r.get("duration") is not None else "-"
        typer.echo(f"{r['id']:>7}  {r['status']:<5}  {name}  {duration}  {_first_line(r.get('message'))}")


def _print_failure(r: dict) -> None:
    typer.echo(f"result {r['id']} (run {r['run_id']}): {r['status']}  {_name(r)}")
    if r.get("message"):
        typer.echo(f"\n{r['message']}")
    if r.get("traceback"):
        typer.echo(f"\n{r['traceback']}")
    if r.get("log_tail"):
        typer.echo(f"\n--- log tail ({r.get('logfile')}) ---\n{r['log_tail']}")
    for shot in r.get("screenshots") or []:
        typer.echo(f"screenshot: {shot}")


def _wait_and_report(client: DaemonClient, run_id: int, timeout: int, as_json: bool) -> None:
    def progress(run: dict) -> None:
        phase = f" / {run['phase']}" if run.get("phase") else ""
        typer.echo(f"run {run_id}: {run['status']}{phase}", err=True)

    try:
        run = client.wait(run_id, timeout, None if as_json else progress)
    except WaitTimeout as e:
        _emit(e.run, as_json, _print_run)
        raise typer.Exit(3)
    except OdooCiError as e:
        _fail(str(e))
    _emit(run, as_json, _print_run)
    raise typer.Exit(EXIT_BY_STATUS.get(run["status"], 2))


@app.command()
def run(
    full: bool = typer.Option(False, "--full", help="Every test of every installed module (= runbot)."),
    module: Optional[list[str]] = typer.Option(None, "--module", "-m", help="Tests of this module (repeatable)."),
    tags: Optional[str] = typer.Option(None, "--tags", help="Raw Odoo --test-tags spec."),
    failed: bool = typer.Option(False, "--failed", help="Rerun the failures of this repo's latest finished run."),
    repo: Path = typer.Option(Path("."), "--repo", help="Any path inside the client repo."),
    wait: bool = typer.Option(False, "--wait", help="Block until the run finishes."),
    timeout: int = typer.Option(3600, "--timeout", help="Seconds to wait with --wait."),
    as_json: bool = _json_option(),
):
    """Queue a test run. Default: tests of changed modules and the client modules depending on them."""
    chosen = [name for name, on in (("full", full), ("module", bool(module)),
                                    ("tags", tags is not None), ("failed", failed)) if on]
    if len(chosen) > 1:
        _fail("choose only one of --full, --module, --tags, --failed")
    mode = chosen[0] if chosen else "changed"
    client = _get_client()
    body = {"repo": str(repo.resolve()), "mode": mode, "modules": module or [], "tags": tags,
            "from_run": None}
    if mode == "failed":
        runs = _call(client, "GET", "/runs", params={"repo": body["repo"], "limit": 50})["runs"]
        finished = [r for r in runs if r["status"] in FINISHED]
        if not finished:
            _fail("no finished run to take failures from")
        body["from_run"] = finished[0]["id"]
    run_id = _call(client, "POST", "/runs", json=body)["run_id"]
    if wait:
        _wait_and_report(client, run_id, timeout, as_json)
    _emit({"run_id": run_id}, as_json,
          lambda d: typer.echo(f"run {run_id} queued; follow it with `odoo-ci status {run_id}`"))


@app.command()
def status(
    run_id: Optional[int] = typer.Argument(None, help="Run id; omit to list this repo's latest runs."),
    repo: Path = typer.Option(Path("."), "--repo"),
    limit: int = typer.Option(10, "--limit"),
    as_json: bool = _json_option(),
):
    """Show one run, or the latest runs of this repo."""
    client = _get_client()
    if run_id is not None:
        _emit(_call(client, "GET", f"/runs/{run_id}"), as_json, _print_run)
        return
    _emit(_call(client, "GET", "/runs", params={"repo": str(repo.resolve()), "limit": limit}),
          as_json, _print_runs)


@app.command()
def results(
    run_id: int,
    status_filter: Optional[str] = typer.Option(None, "--status", help="e.g. fail,error"),
    as_json: bool = _json_option(),
):
    """List the results of a run."""
    params = {"status": status_filter} if status_filter else {}
    _emit(_call(_get_client(), "GET", f"/runs/{run_id}/results", params=params), as_json, _print_results)


@app.command()
def failures(run_id: int, as_json: bool = _json_option()):
    """List the failed and errored results of a run."""
    _emit(_call(_get_client(), "GET", f"/runs/{run_id}/results", params={"status": "fail,error"}),
          as_json, _print_results)


@app.command()
def failure(result_id: int, as_json: bool = _json_option()):
    """Show one result: message, traceback, log tail, screenshots."""
    _emit(_call(_get_client(), "GET", f"/results/{result_id}"), as_json, _print_failure)


@app.command("rerun-failed")
def rerun_failed(
    run_id: int,
    wait: bool = typer.Option(False, "--wait"),
    timeout: int = typer.Option(3600, "--timeout"),
    as_json: bool = _json_option(),
):
    """Queue a run of only the failures of RUN_ID."""
    client = _get_client()
    new_id = _call(client, "POST", f"/runs/{run_id}/rerun-failed")["run_id"]
    if wait:
        _wait_and_report(client, new_id, timeout, as_json)
    _emit({"run_id": new_id}, as_json, lambda d: typer.echo(f"run {new_id} queued"))


@app.command()
def cancel(run_id: int, as_json: bool = _json_option()):
    """Cancel a queued or running run."""
    data = _call(_get_client(), "POST", f"/runs/{run_id}/cancel")
    _emit(data, as_json, lambda d: typer.echo("cancelled" if d["cancelled"] else "nothing to cancel"))


@sources_app.command("status")
def sources_status(as_json: bool = _json_option()):
    """Tracked Odoo/enterprise commits per version, and the last daily fetch."""
    def human(d: dict) -> None:
        for version, repos in d["versions"].items():
            for name, info in repos.items():
                sha = (info["sha"] or "MISSING")[:12]
                typer.echo(f"{version:<6} {name:<14} {info['branch']:<14} {sha}  {info['path']}")
        typer.echo(f"last fetch: {d['last_fetch'] or 'never'}")

    _emit(_call(_get_client(), "GET", "/sources"), as_json, human)


@sources_app.command("fetch")
def sources_fetch(as_json: bool = _json_option()):
    """git fetch every configured source now."""
    _emit(_call(_get_client(), "POST", "/sources/fetch"), as_json,
          lambda d: [typer.echo(f"{k}: {v}") for k, v in d["results"].items()])


@daemon_app.command("start")
def daemon_start():
    """Start the daemon (other commands start it automatically)."""
    client = _get_client()
    try:
        client.ensure_running()
    except OdooCiError as e:
        _fail(str(e))
    typer.echo(f"daemon running (pid {_call(client, 'GET', '/health')['pid']})")


@daemon_app.command("stop")
def daemon_stop():
    """Stop the daemon; a running run is cancelled."""
    client = _get_client()
    if not client.healthy():
        typer.echo("daemon not running")
        return
    _call(client, "POST", "/shutdown")
    typer.echo("daemon stopping")


@daemon_app.command("status")
def daemon_status(as_json: bool = _json_option()):
    """Is the daemon running?"""
    client = _get_client()
    if not client.healthy():
        _emit({"ok": False}, as_json, lambda d: typer.echo("daemon not running"))
        raise typer.Exit(1)
    _emit(_call(client, "GET", "/health"), as_json,
          lambda d: typer.echo(f"daemon running (pid {d['pid']}, version {d['version']})"))


@config_app.command("init")
def config_init(
    from_: Path = typer.Option(Path("~/Dev/odools.toml"), "--from", help="odools.toml to import version profiles from."),
    force: bool = typer.Option(False, "--force", help="Overwrite an existing config."),
):
    """Write ~/.config/odoo-ci/config.toml from your odools.toml version profiles."""
    target = config_mod.CONFIG_PATH
    source = from_.expanduser()
    if target.exists() and not force:
        _fail(f"{target} exists; use --force to overwrite")
    if not source.exists():
        _fail(f"{source} not found; pass --from PATH")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(config_from_odools(source))
    typer.echo(f"wrote {target}; review it, then run `odoo-ci sources status`")
```

Note: `load_config()` uses `CONFIG_PATH` bound at import; `ODOOCI_CONFIG` is the supported override.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_cli.py -v`
Expected: 13 passed.

- [ ] **Step 5: Smoke-test the real thing on al-gheena-pharma**

```bash
uv run odoo-ci config init
uv run odoo-ci sources status
cd /home/odoo/Dev/custom/psae-al-gheena-pharma && /home/odoo/Dev/odoo-ci/.venv/bin/odoo-ci run --module psae_record_rules --wait
```
Expected: `config init` writes the file; `sources status` lists 16.0–19.0 with SHAs (run `odoo-ci sources fetch` first if any is MISSING); the run goes `running / sources → template → prepare → tests` and ends `passed` or `failed` with results (the first run builds the template: expect ~the Task 0.2 install time).

- [ ] **Step 6: Commit**

```bash
git add src/odoo_ci/cli.py tests/test_cli.py
git commit -m "Add the odoo-ci CLI with --json output

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11b: Runbot fidelity defaults (decided at the Step 0 gate)

The user accepted the four proposed defaults of Task 0.5 on 2026-10-02. This task implements three of them; the fourth (Odoo commit) needs no code. Runbot facts behind them: `docs/measurements/step0.md`.

**Files:**
- Modify: `src/odoo_ci/config.py` (`VersionConfig.exclude_tests`, `DEFAULT_EXCLUDE_TESTS`, `load_config`)
- Modify: `src/odoo_ci/project.py` (`RepoSettings.submodules`)
- Modify: `src/odoo_ci/odoo_cmd.py` (`build_odoo_env` adds submodule containers only when enabled)
- Modify: `src/odoo_ci/scope.py` (`submodule_only_deps`)
- Modify: `src/odoo_ci/testspec.py` (`worker_tags`, `at_install_tags`)
- Modify: `src/odoo_ci/runner.py` (`_execute`, `_prepare`, `_run_tests`, new `_at_install_part`)
- Test: `tests/test_config.py`, `tests/test_project.py`, `tests/test_scope.py`, `tests/test_testspec.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: Tasks 1–9 as built.
- Produces:
  - `VersionConfig(version, venv, sources, exclude_tests: tuple[str, ...] = ())`; `DEFAULT_EXCLUDE_TESTS: dict[str, tuple[str, ...]]`, used by `load_config` when a version has no `exclude_tests` key (an explicit `exclude_tests = []` means none).
  - `RepoSettings(..., submodules: bool = False)`, read from `.odoo-ci.toml` `submodules = true`.
  - `scope.submodule_only_deps(roots, tree, index) -> list[tuple[str, str, str]]`: `(missing module, needed by, submodule dir)` for every dependency of the scope that is absent from `index` but present in one of `module_containers(tree)`.
  - `testspec.worker_tags(specs, exclude, *, at_install=False) -> str`: `"-at_install,<specs>,<exclude>"` (no `-at_install` when `at_install=True`, used by `tags` mode, which passes the user's tags through).
  - `testspec.at_install_tags(modules, exclude) -> str`: `"/m1,/m2,-post_install,<exclude>"`; with `modules=None`, `"-post_install,<exclude>"` (all modules, like runbot's at_install build).

**Behaviour:**
1. **Exclusions.** Every `--test-tags` odoo-ci passes ends with the version's `exclude_tests`. `DEFAULT_EXCLUDE_TESTS["18.0"]` is the three runbot tags from Task 0.1, and other versions default to none.
2. **Workers run post_install tests only.** Worker tags are `worker_tags(specs, exclude)`. `tags` mode adds no `-at_install`.
3. **Prepare runs the at_install tests of what it installs or updates**, with `at_install_tags(to_install + to_update, exclude)`. It records `result` events like a worker, with `worker=None`. Exit code 0 or 1 means installed (1 = some test failed); anything else is an install failure, as before.
4. **`full` mode adds an at_install part**, mirroring runbot's at_install build. It starts after the template phase and runs in a thread next to the post_install workers. On a fresh DB `odooci_run_<id>_ati` it runs `-i <client modules at head>` with `at_install_tags(None, exclude)`, `http_port = http_port_base + workers`, worker number `workers` (one past the last shard). Results and log errors are recorded like a worker's. An exit code other than 0/1 adds one `install` error result ("installing the client modules on a fresh database failed …"), and the run ends `error`. The DB is dropped with the run's other DBs.
5. **Submodules are off by default.** `build_odoo_env` puts `module_containers(client_tree)` on the addons path only when `settings.submodules` is true. When false, `_execute` calls `submodule_only_deps` before the template phase. If it finds any, it raises `ScopeError("runbot will fail to install: <dep> (needed by <module>) is only in submodule <dir>, which runbot does not mount; set submodules = true in .odoo-ci.toml if your runbot provides it")`, one line per finding. The run ends `error`.

6. **Runbot's test-only packages** (added during Step 0). Odoo's `requirements.txt` does not list `websocket-client`, `phonenumbers` or `pdfminer.six`, but runbot's image has them. Without `websocket-client`, Odoo *skips* every browser test (tours, JS suites): 261 tests on psae-aimshee. `worker.missing_test_deps(python, RUNBOT_TEST_DEPS) -> list[str]` runs the project python once per package. When packages are missing, the run gets a warning naming them and the exact `pip install` command. Test: `test_worker.py::test_missing_test_deps_lists_packages_the_venv_cannot_import`.

**Tests to write first (each must fail before its code exists):**
- `test_config.py::test_exclude_tests_default_per_version_and_explicit_override`: a config with `18.0` (no key), `17.0` (no key) and `19.0` (`exclude_tests = ["-/x"]`) loads 18.0 → the three runbot tags, 17.0 → `()`, 19.0 → `("-/x",)`; `exclude_tests = []` on 18.0 → `()`.
- `test_project.py::test_submodules_setting_defaults_off`: no file → `False`; `submodules = true` → `True`.
- `test_scope.py::test_submodule_only_deps_names_the_missing_module_and_its_submodule`: a tree with root module `a` depending on `inner`, where `inner` exists only in `psae-internal/inner` → `[("inner", "a", "psae-internal")]`; with `inner` in the index → `[]`.
- `test_testspec.py::test_worker_and_at_install_tags`: `worker_tags(["/a"], ("-/x",)) == "-at_install,/a,-/x"`; `worker_tags(["t"], (), at_install=True) == "t"`; `at_install_tags(["a", "b"], ("-/x",)) == "/a,/b,-post_install,-/x"`; `at_install_tags(None, ()) == "-post_install"`.
- `test_runner_odoo.py::test_full_run_adds_an_at_install_part_and_workers_skip_at_install_tests`: give the fixture module an `at_install`-tagged test (`TestFixtureAtInstall.test_at_install`, which passes) and run `full`. Its result appears exactly once (from the at_install part, worker == the run's `workers` value). No `odooci_run_<id>*` DB is left.
- `test_runner_odoo.py::test_prepare_runs_at_install_tests_of_changed_modules`: after a change to `odooci_fixture`, a `changed` run has `TestFixtureAtInstall.test_at_install` once, with `worker is None`.
- `test_runner_odoo.py::test_module_needed_only_from_a_submodule_fails_like_runbot`: a client repo whose root module depends on a module that exists only in a submodule container → run `error`, and the error names the module and the submodule.

**Commit:** `Runbot fidelity: exclusions, at_install part, submodules off by default`.

## Phase 2 — Parallel workers and the agent skill

### Task 12: Shard tests across parallel workers

**Files:**
- Create: `src/odoo_ci/sharding.py`
- Modify: `src/odoo_ci/runner.py` (`Runner._shards`)
- Test: `tests/test_sharding.py`, `tests/test_runner_odoo.py` (add one test)

**Interfaces:**
- Consumes: `ModuleInfo` (Task 2), `Store.module_durations` (Task 5), `Runner._shards` hook (Task 9).
- Produces: `odoo_ci.sharding`: `lpt(weights: dict[str, float], n: int) -> list[list[str]]` (longest-processing-time first, empty bins dropped, deterministic), `heuristic_weight(module_dir: Path) -> float` (`0.5 + 2 × number of "def test_"` under `tests/`), `plan_shards(specs: list[str], workers: int, history: dict[str, float], index: dict[str, ModuleInfo]) -> list[list[str]]` (specs of one module always stay in one shard).

- [ ] **Step 1: Write the failing tests**

`tests/test_sharding.py`:

```python
from odoo_ci.manifest import scan_addons
from odoo_ci.sharding import heuristic_weight, lpt, plan_shards


def module(root, name, n_tests):
    d = root / name
    (d / "tests").mkdir(parents=True)
    (d / "__manifest__.py").write_text("{}")
    (d / "tests" / "test_x.py").write_text("\n".join(f"    def test_{i}(self): pass" for i in range(n_tests)))
    return d


def test_lpt_balances_longest_first_and_is_deterministic():
    weights = {"a": 10, "b": 7, "c": 5, "d": 4, "e": 1}
    assert lpt(weights, 2) == [["a", "d"], ["b", "c", "e"]]
    assert lpt(weights, 2) == lpt(dict(reversed(list(weights.items()))), 2)


def test_lpt_drops_empty_bins():
    assert lpt({"a": 1.0}, 4) == [["a"]]
    assert lpt({}, 3) == []


def test_heuristic_weight_counts_test_methods(tmp_path):
    assert heuristic_weight(module(tmp_path, "m", 3)) == 6.5
    (tmp_path / "bare").mkdir()
    assert heuristic_weight(tmp_path / "bare") == 0.5


def test_plan_shards_keeps_a_modules_specs_together_and_prefers_history(tmp_path):
    for name, n in (("a", 10), ("b", 2), ("c", 1)):
        module(tmp_path, name, n)
    index = scan_addons([tmp_path])
    specs = ["/a", "/b:C.test_x", "/b:D", "/c"]

    shards = plan_shards(specs, 2, {"c": 100.0}, index)

    assert shards == [["/c"], ["/a", "/b:C.test_x", "/b:D"]]


def test_plan_shards_with_unknown_module_and_one_worker(tmp_path):
    assert plan_shards(["/zzz", "/yyy"], 1, {}, {}) == [["/yyy", "/zzz"]]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_sharding.py -v`
Expected: FAIL — `No module named 'odoo_ci.sharding'`.

- [ ] **Step 3: Implement `src/odoo_ci/sharding.py`**

```python
"""Split test specs across parallel workers so they finish at about the same time."""
from __future__ import annotations

from pathlib import Path

from .manifest import ModuleInfo


def lpt(weights: dict[str, float], n: int) -> list[list[str]]:
    """Longest-processing-time-first: heaviest key goes to the currently lightest bin."""
    bins: list[list[str]] = [[] for _ in range(max(1, n))]
    loads = [0.0] * len(bins)
    for key in sorted(weights, key=lambda k: (-weights[k], k)):
        i = loads.index(min(loads))
        bins[i].append(key)
        loads[i] += weights[key]
    return [b for b in bins if b]


def heuristic_weight(module_dir: Path) -> float:
    tests = module_dir / "tests"
    if not tests.is_dir():
        return 0.5
    count = sum(f.read_text(errors="ignore").count("def test_") for f in tests.rglob("*.py"))
    return 0.5 + 2.0 * count


def plan_shards(specs: list[str], workers: int, history: dict[str, float],
                index: dict[str, ModuleInfo]) -> list[list[str]]:
    by_module: dict[str, list[str]] = {}
    for spec in specs:
        by_module.setdefault(spec.lstrip("/").split(":")[0], []).append(spec)
    weights = {m: history.get(m) or (heuristic_weight(index[m].path) if m in index else 1.0)
               for m in by_module}
    return [[spec for m in group for spec in by_module[m]] for group in lpt(weights, workers)]
```

- [ ] **Step 4: Use it in the runner.** In `src/odoo_ci/runner.py`, add the import and replace `_shards`:

```python
from .sharding import plan_shards
```

```python
    def _shards(self, run: dict, specs: list[str], index: dict[str, ModuleInfo]) -> list[list[str]]:
        if run["mode"] == "tags":  # a raw tags spec cannot be split safely
            return [specs]
        return plan_shards(specs, self.cfg.workers, self.store.module_durations(run["project_id"]), index)
```

- [ ] **Step 5: Add the parallel integration test** to `tests/test_runner_odoo.py`:

```python
def test_two_workers_split_modules_and_clean_up(stack):
    run = start(stack, "module", modules=["odooci_fixture", "odooci_fixture_two"])
    assert run["workers"] == 2
    assert {r["worker"] for r in stack.store.results(run["id"])} == {0, 1}
    assert stack.pg.list(f"odooci_run_{run['id']}") == []  # prepared DB and both worker clones
```

- [ ] **Step 6: Run tests**

Run: `uv run pytest tests/test_sharding.py -v`
Expected: 5 passed.

Run:
```bash
ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 \
  uv run pytest tests/test_runner_odoo.py -v
```
Expected: 7 passed (the existing tests now run on 2 workers too).

- [ ] **Step 7: Commit**

```bash
git add src/odoo_ci/sharding.py src/odoo_ci/runner.py tests/test_sharding.py tests/test_runner_odoo.py
git commit -m "Shard tests across parallel workers

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 12b (conditional): Split a module heavier than its share across workers

**Build this only if** Step 0's `## Timing breakdown` ends with **Task 12b: in scope**, meaning one module takes longer than the even split of the full suite over the workers. Runbot's numbers already meet that bar in both repos with logs. In psae-aimshee's post_install build, `web` takes 1492 s against an even split of 4884 / 5 ≈ 977 s, so with whole-module shards a full run can never finish in under ~25 min. In psae-sharjah-government (PR #116), `website` takes 1961 s and `web` 1613 s against 7092 / 5 ≈ 1418 s. Split by class and method, its heaviest unit is `web:WebSuite.test_unit_desktop` at 997 s, so 5 workers could finish in about 1418 s ≈ 24 min instead of runbot's 119 min. Inside `web`, `WebSuite` takes 979 s, and its `test_unit_desktop` (one JS suite) takes 924 s; `MobileWebSuite` takes 445 s. Splitting by class, and by method when a class is still too heavy, lowers the floor to ~924 s ≈ 15 min. This is the spec's "shards by test class" (§7), which Task 12 approximated at module level.

Not in this task: splitting a single JS suite by hoot/QUnit filter, as in `/web:WebSuite.test_unit_desktop[@web/core]`. Odoo 16–19 accept such parameters. It would lower the floor below 924 s, but that only pays off with 6 or more workers (4884 / 6 ≈ 814 s), and each extra browser reloads the whole asset bundle. Revisit with Phase 5 history.

**How the split works.** History gives a time for each `(module, class, method)`. A module is split when it weighs more than `total / workers` and its history has at least two classes, or one class with at least two methods. Each class with history becomes a unit `/m:Class`. A class that alone weighs more than the target becomes one unit per method, `/m:Class.method`. One more **remainder** unit `/m` has the module's weight minus its known tests. It catches tests without history, such as new classes, new methods of a split class, and setUpClass errors. LPT places all units, then each shard's tags are rendered:
- A shard with the remainder gets `/m` plus `-<unit>` for every unit of `m` placed in **another** shard.
- A shard without the remainder gets its units as plain includes.

Exclusions in Odoo's tag selector apply to the whole process. So a shard only ever excludes units that run somewhere else, and every test runs exactly once.

**Files:**
- Modify: `src/odoo_ci/store.py` (add `Store.test_durations`)
- Modify: `src/odoo_ci/sharding.py` (`plan_shards` gains `tests=`; new `_leaves`)
- Modify: `src/odoo_ci/runner.py` (`Runner._shards` passes test history)
- Test: `tests/test_store.py`, `tests/test_sharding.py`, `tests/test_runner_odoo.py` (one test each file, three in sharding)

**Interfaces:**
- Consumes: `Store._query`, `Store.module_durations` rule (latest `full`/`changed`/`module` run per module, Task 5); `lpt`, `heuristic_weight`, `plan_shards` (Task 12); `Runner._shards` (Task 12).
- Produces: `Store.test_durations(project_id: int) -> dict[tuple[str, str, str], float]`, mapping `(module, klass, method)` to seconds from the same runs `module_durations` uses (rows with a NULL klass, method or duration are ignored). `plan_shards(specs, workers, history, index, tests: dict[tuple[str, str, str], float] | None = None) -> list[list[str]]`: same contract as Task 12 when `tests` is None or no module needs splitting; otherwise a split module's units may land in several shards, rendered as described above.

- [ ] **Step 1: Write the failing store test.** Append to `tests/test_store.py`:

```python
def test_test_durations_per_method_from_the_latest_module_run(store, tmp_path):
    pid, full = new_run(store, tmp_path / "repo", "full")
    for klass, method, duration in (("A", "t1", 1.0), ("A", "t2", 2.0), ("B", "t1", 5.0)):
        store.add_result(full, {"test_id": f"{klass}.{method}", "module": "m1", "klass": klass,
                                "method": method, "status": "pass", "duration": duration})
    store.add_result(full, {"test_id": "log:odoo.x", "module": "m1", "klass": "A", "method": "t1",
                            "status": "error", "duration": None})
    rerun = store.create_run(pid, "failed", {})
    store.add_result(rerun, {"test_id": "A.t1", "module": "m1", "klass": "A", "method": "t1",
                             "status": "pass", "duration": 9.0})

    assert store.test_durations(pid) == {("m1", "A", "t1"): 1.0, ("m1", "A", "t2"): 2.0,
                                         ("m1", "B", "t1"): 5.0}
```

- [ ] **Step 2: Write the failing sharding tests.** Append to `tests/test_sharding.py`:

```python
def test_plan_shards_splits_a_module_heavier_than_its_share_down_to_methods():
    history = {"web": 100.0, "a": 20.0, "b": 20.0}
    tests = {("web", "Suite", "test_desktop"): 60.0, ("web", "Suite", "test_qunit"): 5.0,
             ("web", "Mobile", "test_mobile"): 30.0, ("web", "Small", "test_x"): 5.0}

    shards = plan_shards(["/web", "/a", "/b"], 3, history, {}, tests)

    assert shards == [["/web:Suite.test_desktop"], ["/web", "-/web:Suite.test_desktop"], ["/a", "/b"]]


def test_plan_shards_remainder_excludes_only_units_placed_elsewhere():
    tests = {("web", "A", "t1"): 40.0, ("web", "A", "t2"): 30.0, ("web", "B", "t"): 20.0}

    shards = plan_shards(["/web"], 2, {"web": 100.0}, {}, tests)

    assert shards == [["/web", "-/web:A.t2", "-/web:B"], ["/web:A.t2", "/web:B"]]


def test_plan_shards_does_not_split_without_history_one_worker_or_a_narrow_spec():
    tests = {("web", "A", "t1"): 40.0, ("web", "B", "t"): 40.0}
    assert plan_shards(["/web", "/a"], 2, {"web": 80.0, "a": 1.0}, {}, None) == [["/web"], ["/a"]]
    assert plan_shards(["/web"], 1, {"web": 80.0}, {}, tests) == [["/web"]]
    assert plan_shards(["/web:A", "/a"], 2, {"web": 80.0, "a": 1.0}, {}, tests) == [["/web:A"], ["/a"]]
    assert plan_shards(["/web", "/a"], 2, {"web": 80.0, "a": 1.0}, {}, {("web", "A", "t1"): 80.0}) \
        == [["/web"], ["/a"]]
```

How the first expectation comes about: total 140, three workers, so the target is 46.7. `web` (100) is split. `Suite` (65) is still above the target with two methods, so it becomes two method units. `Mobile` (30) and `Small` (5) become class units, and the remainder `/web` has 100 − 100 = 0. LPT, longest first with ties broken by name: `Suite.test_desktop` 60 → bin 0; `Mobile` 30 → bin 1; `a` 20 → bin 2; `b` 20 → bin 2; `Small` 5 → bin 1; `Suite.test_qunit` 5 → bin 1; remainder 0 → bin 1. Bin 1 holds the remainder, so it renders as `/web` minus the one unit placed elsewhere.

- [ ] **Step 3: Run to verify failure**

Run: `uv run pytest tests/test_store.py tests/test_sharding.py -v`
Expected: FAIL — `AttributeError: 'Store' object has no attribute 'test_durations'` and `TypeError: plan_shards() takes 4 positional arguments but 5 were given`.

- [ ] **Step 4: Implement `Store.test_durations`** in `src/odoo_ci/store.py`, right after `module_durations`:

```python
    def test_durations(self, project_id: int) -> dict[tuple[str, str, str], float]:
        """Seconds per (module, class, method), from the runs module_durations uses."""
        rows = self._query(
            """
            SELECT r.module AS module, r.klass AS klass, r.method AS method, SUM(r.duration) AS total
            FROM results r
            JOIN (SELECT res.module AS module, MAX(res.run_id) AS run_id
                  FROM results res JOIN runs ru ON ru.id = res.run_id
                  WHERE ru.project_id = ? AND ru.mode IN ('full', 'changed', 'module')
                    AND res.module IS NOT NULL AND res.duration IS NOT NULL
                  GROUP BY res.module) last
              ON last.module = r.module AND last.run_id = r.run_id
            WHERE r.duration IS NOT NULL AND r.klass IS NOT NULL AND r.method IS NOT NULL
            GROUP BY r.module, r.klass, r.method
            """, (project_id,))
        return {(r["module"], r["klass"], r["method"]): r["total"] for r in rows}
```

- [ ] **Step 5: Implement the split** in `src/odoo_ci/sharding.py`. Replace `plan_shards` and add `_leaves`:

```python
def _leaves(module: str, tests: dict[tuple[str, str, str], float], target: float) -> dict[str, float]:
    """Units for a module being split: one per class, or one per method for a class over target."""
    classes: dict[str, dict[str, float]] = {}
    for (m, klass, method), seconds in tests.items():
        if m == module:
            classes.setdefault(klass, {})[method] = seconds
    leaves: dict[str, float] = {}
    for klass, methods in classes.items():
        total = sum(methods.values())
        if total > target and len(methods) > 1:
            leaves.update({f"/{module}:{klass}.{method}": s for method, s in methods.items()})
        else:
            leaves[f"/{module}:{klass}"] = total
    return leaves


def plan_shards(specs: list[str], workers: int, history: dict[str, float],
                index: dict[str, ModuleInfo],
                tests: dict[tuple[str, str, str], float] | None = None) -> list[list[str]]:
    by_module: dict[str, list[str]] = {}
    for spec in specs:
        by_module.setdefault(spec.lstrip("/").split(":")[0], []).append(spec)
    weights = {m: history.get(m) or (heuristic_weight(index[m].path) if m in index else 1.0)
               for m in by_module}
    target = sum(weights.values()) / max(1, workers)
    # Keys: a module name (whole module, rendered as its specs) or, for a split
    # module, a tag spec: "/m" (remainder) and "/m:Class" or "/m:Class.method".
    units: dict[str, float] = {}
    split: dict[str, list[str]] = {}
    for m, weight in weights.items():
        leaves = {}
        if workers > 1 and weight > target and by_module[m] == [f"/{m}"]:
            leaves = _leaves(m, tests or {}, target)
        if len(leaves) > 1:
            split[m] = sorted(leaves)
            units.update(leaves)
            units[f"/{m}"] = max(0.0, weight - sum(leaves.values()))
        else:
            units[m] = weight
    shards = []
    for group in lpt(units, workers):
        here = set(group)
        tags: list[str] = []
        for key in group:
            if not key.startswith("/"):
                tags += by_module[key]
                continue
            m = key[1:].split(":")[0]
            if key == f"/{m}":
                tags.append(key)
                tags += [f"-{leaf}" for leaf in split[m] if leaf not in here]
            elif f"/{m}" not in here:
                tags.append(key)
        shards.append(tags)
    return shards
```

- [ ] **Step 6: Run the unit tests**

Run: `uv run pytest tests/test_store.py tests/test_sharding.py -v`
Expected: 9 + 8 passed (Task 12's five sharding tests are unchanged and still pass).

- [ ] **Step 7: Pass test history from the runner.** In `src/odoo_ci/runner.py`, replace the `return` line of `_shards`:

```python
        return plan_shards(specs, self.cfg.workers, self.store.module_durations(run["project_id"]), index,
                           self.store.test_durations(run["project_id"]))
```

- [ ] **Step 8: Add the integration test** to `tests/test_runner_odoo.py`. The first run records history. On the second run, `odooci_fixture` is the only module, so it is heavier than its share on 2 workers and gets split:

```python
def test_a_module_heavier_than_its_share_is_split_and_runs_each_test_once(stack):
    first = start(stack, "module", modules=["odooci_fixture"])
    second = start(stack, "module", modules=["odooci_fixture"])

    assert second["workers"] == 2
    assert {r["worker"] for r in stack.store.results(second["id"]) if r["klass"]} == {0, 1}
    assert outcomes(stack, second["id"]) == outcomes(stack, first["id"])
    ids = [r["test_id"] for r in stack.store.results(second["id"])]
    assert len(ids) == len(set(ids))
```

- [ ] **Step 9: Run the integration tests**

Run:
```bash
ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 \
  uv run pytest tests/test_runner_odoo.py -v
```
Expected: 8 passed.

- [ ] **Step 10: Commit**

```bash
git add src/odoo_ci/store.py src/odoo_ci/sharding.py src/odoo_ci/runner.py \
        tests/test_store.py tests/test_sharding.py tests/test_runner_odoo.py
git commit -m "Split modules heavier than their share by class and method

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 13: Agent skill, JSON contract and README

**Files:**
- Create: `skill/odoo-ci/SKILL.md`, `docs/cli-json.md`, `README.md`
- Test: `tests/test_docs.py`

**Interfaces:**
- Consumes: the CLI command names (Task 11) and the API shapes (Tasks 5, 10).
- Produces: the skill that psae-ai will ship (adding it to psae-ai is a separate PR the user decides on).

- [ ] **Step 1: Write the failing docs test**

`tests/test_docs.py`:

```python
import re
from pathlib import Path

import typer

from odoo_ci import cli

ROOT = Path(__file__).parent.parent
COMMANDS = set(typer.main.get_command(cli.app).commands)


def mentioned_commands(path: Path) -> set[str]:
    # commands appear at the start of a code line or right after a backtick
    return set(re.findall(r"(?:^|`)odoo-ci ([a-z][a-z-]+)", path.read_text(), re.M))


def test_skill_readme_and_contract_only_mention_real_commands():
    for doc in ("skill/odoo-ci/SKILL.md", "README.md", "docs/cli-json.md"):
        unknown = mentioned_commands(ROOT / doc) - COMMANDS
        assert not unknown, f"{doc} mentions unknown commands: {unknown}"


def test_skill_has_frontmatter():
    text = (ROOT / "skill/odoo-ci/SKILL.md").read_text()
    assert text.startswith("---\nname: odoo-ci\ndescription: ")
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_docs.py -v`
Expected: FAIL — `FileNotFoundError` for `skill/odoo-ci/SKILL.md`.

- [ ] **Step 3: Write `skill/odoo-ci/SKILL.md`**

````markdown
---
name: odoo-ci
description: Run, read and fix Odoo tests locally with odoo-ci, the local change-aware psxrunbot. Use in an Odoo PS client repo when asked to run tests, check whether runbot will be green, investigate failing Odoo tests or tours, or before requesting a PR review. Not for writing new tests (see odoo-tests).
---

# odoo-ci: the local runbot loop

`odoo-ci` runs the same kind of tests as psxrunbot (the client modules plus every module they
depend on) on this machine, from a cached database, in parallel. Always pass `--json` and
parse the output; the shapes are in `docs/cli-json.md` of the odoo-ci repo.

## The loop

1. `odoo-ci run --json` (run it inside the client repo). Default mode `changed`: tests of the
   modules changed against the base branch (uncommitted work included) and of the client
   modules depending on them. Returns `{"run_id": N}` at once.
2. `odoo-ci status N --json` until `status` is `passed`, `failed`, `error`, `cancelled` or
   `aborted`. Poll every 30–60 s. The first run of a project builds a template database and
   can take 10–30 minutes. If your shell allows long commands, `odoo-ci run --wait --timeout 3000 --json` does both.
3. `failed`: `odoo-ci failures N --json`, then `odoo-ci failure <result id> --json` for each one:
   `message`, `traceback`, `log_tail`, `screenshots` (for a tour, open the PNG).
4. Fix the code, then `odoo-ci rerun-failed N --json`: only the failures, a few minutes. Repeat until green.
5. Before saying the work is ready for review: `odoo-ci run --full --json` (same scope as
   runbot, long) must end `passed`, or every remaining failure must be explained to the user.

## Reading results

- Run `status` `error`: the run itself failed (install or upgrade error, crash, timeout). Read
  `error` on the run and the result whose `test_id` is `install`. No test ran; fix this first.
- A `test_id` starting with `log:` is an ERROR log line outside an assertion. Runbot fails on
  these too. `klass` and `method` name the test that was running, if any.
- Read the run's `warnings`: uninitialized submodules, errors logged by the base install,
  nothing to run.

## Rules

- Never say tests pass without a run whose `status` is `passed`; quote its run id.
- Do not edit Odoo or enterprise source to make a test pass. If a failure looks like a bug in
  standard Odoo, tell the user instead of working around it.
- Do not start several runs at once; runs are queued one at a time.
- `--wait` exit codes: 0 passed, 1 failed, 2 error or cancelled, 3 still running at `--timeout`.

## Other commands

- `odoo-ci run --module NAME --module NAME2 --json`: tests of these modules.
- `odoo-ci run --tags "/module:Class.test_method" --json`: an exact Odoo test-tags spec.
- `odoo-ci run --failed --json`: rerun the failures of this repo's latest finished run.
- `odoo-ci cancel N`, `odoo-ci sources status --json`, `odoo-ci daemon status`.
````

- [ ] **Step 4: Write `docs/cli-json.md`**

````markdown
# odoo-ci JSON contract

Every command accepts `--json` and prints one JSON object on stdout. Errors print
`odoo-ci: <message>` on stderr and exit 2. Fields may be added; existing fields keep their
meaning.

## Run (`odoo-ci status N --json`, `odoo-ci run --wait --json`)

```json
{
  "id": 12, "mode": "changed", "status": "failed", "phase": null,
  "project_name": "psae-acme", "project_root": "/home/me/Dev/custom/psae-acme", "version": "18.0",
  "args": {"repo": "...", "mode": "changed", "modules": [], "tags": null, "from_run": null},
  "head_sha": "…", "base_sha": "…", "dirty": 1,
  "snapshot": {"odoo": "…", "enterprise": "…"},
  "tags_spec": "/psae_x,/psae_y", "workers": 2,
  "counts": {"pass": 40, "fail": 1, "error": 1, "skip": 2},
  "warnings": ["submodule psae-internal is not initialized …"],
  "error": null, "created_at": 1790000000.0, "started_at": 1790000001.0, "finished_at": 1790000100.0
}
```

- `status`: `queued` → `running` → `passed` | `failed` | `error` | `cancelled` | `aborted`.
- `phase` while running: `resolve`, `sources`, `template`, `prepare`, `tests`.
- `failed`: at least one `fail` or `error` result. `error`: the run could not complete (see `error`).

`odoo-ci run --json` without `--wait` prints `{"run_id": 12}`. `odoo-ci status --json` without an
id prints `{"runs": [<run>, …]}` (newest first).

## Results (`odoo-ci results N --json`, `odoo-ci failures N --json`)

```json
{"results": [{"id": 345, "run_id": 12, "test_id": "odoo.addons.sale.tests.test_sale.TestSale.test_x",
              "module": "sale", "klass": "TestSale", "method": "test_x", "status": "fail",
              "duration": 1.2, "message": "AssertionError: 1 != 2", "label": null, "worker": 0}]}
```

- `status`: `pass` | `fail` | `error` | `skip`.
- `test_id` `install`: the module install/upgrade failed before tests. `log:<logger>`: an ERROR
  log line outside an assertion (`klass`/`method`: the test running at the time, if any).
- `label` is reserved for Phase 5 (`new`, `baseline`, `flaky`).

## Result detail (`odoo-ci failure ID --json`)

All result fields plus `traceback`, `log_tail` (last lines of the worker log), `logfile` and
`screenshots` (PNG paths, tours only).

## Sources (`odoo-ci sources status --json`)

```json
{"versions": {"18.0": {"odoo": {"path": "/home/me/odoo-dev/odoo-18.0", "branch": "origin/18.0", "sha": "…"}}},
 "last_fetch": "1790000000.0", "last_fetch_results": {"18.0/odoo": "ok"}}
```

## Exit codes

`0` ok / run passed · `1` run failed · `2` error, run error/cancelled/aborted, bad usage ·
`3` `--wait` timed out (the run keeps going; poll `odoo-ci status N`).
````

- [ ] **Step 5: Write `README.md`**

````markdown
# odoo-ci

A local, change-aware runbot for Odoo PS client repos. It installs a client repo's modules
and everything they depend on into a cached template database once, then runs Odoo tests
(changed modules, chosen modules, previous failures, or everything) in parallel workers and
keeps structured results that people and AI agents can read.

Design: `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`.

## Install

```bash
uv tool install --managed-python --python 3.12 /path/to/odoo-ci
odoo-ci config init          # imports Odoo 16–19 profiles from ~/Dev/odools.toml (--from to change)
odoo-ci sources fetch        # fetches origin/<version> of odoo/enterprise/design-themes
odoo-ci sources status
```

Requirements: Python ≥3.12 (for odoo-ci), local PostgreSQL where your user can create
databases, one venv per Odoo version, Chrome for tours. Config:
`~/.config/odoo-ci/config.toml` (or `ODOOCI_CONFIG`). Data: `~/.local/share/odoo-ci`.

## Use

```bash
cd ~/Dev/custom/psae-acme
odoo-ci run --wait               # tests of changed modules + client modules depending on them
odoo-ci failures 12              # what failed
odoo-ci failure 345              # traceback, log tail, screenshots
odoo-ci rerun-failed 12 --wait   # only the failures
odoo-ci run --full --wait        # everything runbot runs; do this before asking for review
```

The daemon starts on first use (`odoo-ci daemon status|start|stop`). It fetches the configured
Odoo sources once a day; runs always use exported snapshots of the tracked branches, never
your working checkouts of Odoo.

Per-repo settings, optional, in `<repo>/.odoo-ci.toml`:

```toml
base_branch = "staging"         # default: origin/staging, then origin/<version>, main, master
modules = ["psae_x", "psae_y"]  # default: installable modules at the repo root
exclude_modules = []
demo = false                    # default: the Odoo version's own default
```

## AI agents

Agents use the CLI with `--json` (contract: `docs/cli-json.md`). The skill in
`skill/odoo-ci/SKILL.md` teaches the run → failures → fix → rerun loop; copy it into your
agent's skills directory or ship it with psae-ai.

## Development

```bash
uv sync --extra dev --managed-python --python 3.12
uv run pytest                                   # unit tests (+ PostgreSQL tests if psql is present)
ODOOCI_TEST_ODOO=~/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=~/odoo-dev/venv-18.0 uv run pytest   # + real Odoo
```
````

- [ ] **Step 6: Run tests**

Run: `uv run pytest tests/test_docs.py -v`
Expected: 2 passed.

- [ ] **Step 7: Commit**

```bash
git add skill docs/cli-json.md README.md tests/test_docs.py
git commit -m "Add the agent skill, JSON contract and README

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 14: End-to-end verification

**Files:**
- Modify: `docs/measurements/step0.md` (add `## Parity` and `## Phase 1–2 verification`)

No new code. Every step records its actual output in `step0.md`; nothing is claimed without it.

- [ ] **Step 1: Full test suite on Odoo 18**

```bash
cd /home/odoo/Dev/odoo-ci
ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 uv run pytest -v
```
Expected: all tests pass, none skipped except by missing tools.

- [ ] **Step 2: Bootstrap and runner on the other versions**

```bash
for v in 16.0 17.0 19.0; do
  ODOOCI_TEST_VERSION=$v ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-$v ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-$v \
    uv run pytest tests/test_bootstrap_odoo.py tests/test_runner_odoo.py -v || echo "FAILED on $v"
done
```
Expected: pass on each. A failure here is a version difference in Odoo's test runner: fix it in `bootstrap.py` (with a test) before continuing.

- [ ] **Step 3: Install the tool**

```bash
uv tool install --reinstall --managed-python --python 3.12 /home/odoo/Dev/odoo-ci
odoo-ci daemon start && odoo-ci daemon status
odoo-ci sources fetch && odoo-ci sources status
```

- [ ] **Step 4: Parity with runbot on al-gheena-pharma**

```bash
cd /home/odoo/Dev/custom/psae-al-gheena-pharma
time odoo-ci run --full --wait --timeout 14400 --json > /tmp/odooci-full.json; echo "exit $?"
RUN=$(python3 -c "import json;print(json.load(open('/tmp/odooci-full.json'))['id'])")
odoo-ci failures $RUN
```
Compare with the runbot failures from Task 0.1 (same commit if possible): list tests failing in only one of them, with the reason. Record wall time vs Task 0.3 and vs runbot's ~3 h.

- [ ] **Step 5: Change loop**

Make a change in `psae_record_rules` that breaks one of its own tests (or add a failing assertion to a client test), then:

```bash
odoo-ci run --wait                 # changed mode: expect failed, only client modules in tags_spec
odoo-ci failures <run>
git checkout -- .                  # revert the change
odoo-ci rerun-failed <run> --wait  # expect passed
```
Record the wall time of each run. Note: changed mode does not yet select standard modules' tests; that is Phase 3.

- [ ] **Step 6: Agent loop**

Install the skill for yourself (`cp -r skill/odoo-ci ~/.claude/skills/`), open an agent session in the client repo, and ask it to run the tests for the current change and fix failures. Confirm it uses `--json`, polls instead of blocking forever, reads `failure` details, reruns failures, and only reports green with a passed run id. Record what it did.

- [ ] **Step 7: Commit and report**

```bash
git add docs/measurements/step0.md
git commit -m "Record end-to-end verification of phases 1-2

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

Report to the user: the parity result, timings, what the agent loop showed, and the open items for the Phase 3 plan (static selector), which gets its own plan.
