# Step 0 measurements

Repo measured: psae-aimshee (18.0) at the sources of psxrunbot build 789451/789454. Raw logs: `/home/odoo/Dev/claude-session-recovery/runbot-logs/`. Local work dir: `/home/odoo/Dev/odoo-ci-step0`.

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

## Template install
Local run, 2026-10-02, at runbot's exact sources (`git archive` of odoo `2bce6a999c4e`, enterprise `cbe7b36fe9d`, psae-aimshee `8053638`; tree hashes verified equal to runbot's), venv-18.0 (Python 3.12.3), 12 cores / 30 GB:
- `-i <5 client modules>` without tests: **149 s**, 204 MB max RSS, exit 0.
- **119 modules installed**, the same as runbot. DB 65 MB, filestore 12 MB, 0 ERROR lines.
- Cloning the template (`createdb -T`): **0.9 s**.

## at_install build
Runbot's at_install command replayed on a fresh DB (`-i <5 modules> --test-enable --test-tags "-post_install,<3 exclusions>"`):
- **571 s** (runbot: 8 min). Task 6–9 integration tests ran on the same machine during part of it, so the time is a little high.
- `16 failed, 1 error(s) of 2279 tests` (runbot: `2 failed, 0 error(s) of 2279 tests`): the same test count, and runbot's 2 failures are reproduced (`sale_purchase_stock` `TestSalePurchaseStockFlow.test_cancel_so_with_draft_po` / `test_mto_cancel_reset_to_quotation_and_update`).
- The 15 extra failures are all **environment differences**, not code:
  - 11 `phonenumbers` tests (`TestPhonenumbers*`, `TestPhonenumbersBlacklist`): the `phonenumbers` package is **not installed in venv-18.0**; runbot's image has it.
  - 1 `base` `TestQWebBasic.test_render_barcode`: `No module named 'rlPyCairo'` / `'_rl_renderPM'`, a reportlab rendering backend missing from the venv.
  - 2 `TestConfigManager` (`test_01_default_config`, `test_03_save_default_options`): the default `screenshots` path follows `$TMPDIR`, which the measurement sandbox sets (`/tmp/claude-10000/odoo_tests` vs `/tmp/odoo_tests`). This is an artifact of the measurement environment; a normal shell does not set `TMPDIR`.
- Finding: a dev venv that lacks packages from Odoo's `requirements.txt` produces "failures" runbot never shows. odoo-ci should check the project venv against Odoo's requirements and warn before a run. Candidate for Phase 5; not in this plan.

## Replay
Diffs read with `gh pr diff` (2026-10-05). Rules: (a) tests of changed modules + client dependents; (b) post_install tests of scope modules defining/inheriting a model the diff touches; (c) high-blast-radius change → every module touching that model; candidates (d) an added/changed view → `base`'s all-view tests, (e) a changed JS/SCSS/asset file → the `web` JS suites.

| PR | failing test (build) | caused by the PR? | selected by |
|---|---|---|---|
| aimshee#28 | `base` `TestInvisibleField.test_uncommented_invisible_field` (stray ERROR line, post_install) | yes: `invisible="1"` on `sale_order_id` in the PR's new wizard view | **(d)** only; (a)–(c) miss it |
| aimshee#28 | 91 post_install + 2 at_install failures (sale_loyalty, sale_stock, sale, `sale_purchase_stock`, …) | no: tracebacks in `aimshee_gold_lot_costing`, `psae_tiered_loyalty`, untouched by the PR | baseline (local staging check below) |
| sharjah#115 | `sharjah_employee_update` `TestHrEmployeeUpdate.test_inverse_work_contact_details` (at_install) | yes: the PR changes `sharjah_employee_update/models/hr_employee_update.py` | **(a)** |
| sharjah#115 | `planning` `TestUserAccess.test_user_can_archive_another_employee` (post_install) | yes: traceback in the PR's new `hr.employee.toggle_active` override | **(b)** via `hr.employee` |
| sharjah#115 | `web` `MobileWebSuite.test_qunit_mobile`: 4/347, all `StatusBarField` small-device rendering | probably: the PR changes `sharjah_base` SCSS (`primary_variables.scss`, fonts) and a JS widget | **(e)** only |
| sharjah#115 | `base` `TestNeutralize.test_10_neutralize` (column `sms_sharjah_applicationid` missing) | no: the diff has no neutralize or SMS change; absent from the staging-based #116 build → baseline of `pre-production` | baseline |
| sharjah#116 | `hr_appraisal` tour `test_send_appraisal_request_by_email_flow` (button not found) | undetermined: the PR inherits `hr.appraisal` and overrides `action_confirm`, but `sharjah_hr_appraisal` (already on staging) also touches it | **(b)** via `hr.appraisal` either way |
| sharjah#116 | 3 `calendar` tours | unknown (flaky?): the diff has no calendar change | — |
| sharjah#115/#116 | 61 shared post_install failures, 12 shared at_install classes (`IndexError` from `sharjah_hr_holidays/models/hr_employee.py:25`) | no: same failures on two branches with different bases | baseline |
| sharjah#116 | 27 payroll-stack failures (post_install) + 12 (at_install) | no: same `sharjah_hr_holidays` error; the payroll modules are in scope only on staging | baseline of `staging` |
| alan#44 | install failure: `pdc_management` missing | no: it lives in the unmounted `psae-internal` submodule | baseline (runbot setup) |

**Hit rate** on the failures the PRs (likely) caused: 5 (aimshee 1, sharjah#115 3, sharjah#116 1).
- With rules (a)–(c): **3/5**.
- Adding (d) and (e): **5/5**.

Every miss of (a)–(c) is a generic check that scans everything installed (`base` view checks, the `web` JS suites).

Most red is not the PR's: about 99% of the failing tests in these builds are baseline (91 + 2 for aimshee#28; 61 + 39 + 1 for sharjah; alan's install). Baseline labelling (Phase 5) is worth as much as selection.

Caveat for rule (b): sharjah#116 inherits `res.company` and `res.config.settings`, which almost every module touches. Taken literally, (b) would select most of the scope, so `explain` and the ">60% → recommend full" threshold matter.

## Full suite
Runbot's post_install command on 5 workers, each on a clone of the template (`-at_install,<3 exclusions>,<module group>`), 12 cores / 30 GB.

**First attempt: invalid for timing.** venv-18.0 lacks `websocket-client`, so Odoo **skipped all 261 browser tests** (every tour and the 4 JS suites, `skipped … : websocket-client module is not installed`); `web` finished in 190 s. Logs are kept in `run-no-websocket/`. It still ran 3285 tests: 65 failed, 24 errors.

**Rerun with runbot's test-only packages** (scratch venv = venv-18.0 + `websocket-client`, `phonenumbers`, `pdfminer.six`, `rl-renderPM`):
- Wall time **1920 s = 32 min** (runbot, one process: 82 min). Per worker: 1918 (only `web`) / 1700 / 1562 / 1643 / 1557 s.
- **3320 tests, 67 failed, 24 errors: identical to runbot.** `diff` of the 91 failing tests against runbot's list: **no difference**.
- Memory used peaked at 24.1 GB, with about 21.6 GB used before the run: 5 Odoo processes plus Chrome add about 2.5 GB.
- Per-test time is about 1.6× runbot's (7972 s vs 4884 s in total), from 5 processes sharing 12 cores.
- Finding: with the developer's usual venv, a "local runbot" would silently skip the tests most likely to break (tours, JS). Task 11b's warning covers this.

## Timing breakdown
From Odoo's per-test report (`--log-handler odoo.tests.stats:DEBUG`). Keys are `module.file.Class[.method]`. 781 `setUpClass`/`tearDownClass` entries were dropped: freezegun moves the clock under them (values up to 2.4e8 s).

| module | s | share |
|---|---|---|
| web | 1837 | 23% |
| account | 1613 | 20% |
| stock_barcode | 796 | 10% |
| account_accountant | 561 | 7% |
| account_edi_ubl_cii | 413 | 5% |
| mail | 350 | 4% |
| sale | 313 | 4% |
| purchase_stock | 307 | 4% |
| sale_stock | 257 | 3% |
| account_accountant_batch_payment | 190 | 2% |

| class | s | share |
|---|---|---|
| web.test_js.WebSuite | 1210 | 15% |
| stock_barcode.test_barcode_client_action_picking.TestPickingBarcodeClientAction | 631 | 8% |
| web.test_js.MobileWebSuite | 432 | 5% |
| account_accountant.test_bank_rec_widget_tour.TestBankRecWidget | 207 | 3% |
| account.test_account_inalterable_hash.TestAccountMoveInalterableHash | 172 | 2% |
| stock_barcode.test_barcode_client_action_inventory.TestInventoryAdjustmentBarcodeClientAction | 162 | 2% |
| purchase_stock.test_stockvaluation.TestStockValuationWithCOA | 155 | 2% |
| account.test_account_move_out_invoice.TestAccountMoveOutInvoiceOnchanges | 139 | 2% |
| account_accountant.test_bank_rec_widget.TestBankRecWidget | 131 | 2% |
| account.test_account_move_reconcile.TestAccountMoveReconcile | 117 | 1% |

| test | s | share |
|---|---|---|
| web.test_js.WebSuite.test_unit_desktop | 1114 | 14% |
| web.test_js.MobileWebSuite.test_unit_mobile | 424 | 5% |
| web_editor.test_odoo_editor.TestOdooEditor.test_odoo_editor_suite | 102 | 1% |
| web.test_js.WebSuite.test_qunit_desktop | 87 | 1% |
| account.test_company_branch.TestCompanyBranch.test_lock_dates | 81 | 1% |
| web.test_assets.TestLogsAssetsGenerateTime.test_logs_assets_generate_time | 78 | 1% |
| mail.discuss.test_discuss_channel_as_guest.TestMailPublicPage | 73 | 1% |
| mail.discuss.test_discuss_channel_access.TestDiscussChannelAccess | 52 | 1% |
| account_accountant.test_bank_rec_widget_tour.TestBankRecWidget.test_tour_bank_rec_widget_ui | 51 | 1% |
| mail.discuss.test_bus_presence.TestBusPresence | 47 | 1% |

total 7972 s; even split on 5 workers 1594 s; heaviest module 1837 s; heaviest class 1210 s; heaviest test 1114 s; 781 freezegun/setup entries dropped

Compared with runbot: the same leaders (`web`, `account`, `stock_barcode`; `WebSuite.test_unit_desktop`, `test_unit_mobile`, `TestPickingBarcodeClientAction`). Local/runbot time ratio: web 1.23, account 1.77, stock_barcode 1.67 (the JS suites suffer least from sharing the CPU).

**Task 12b: in scope.** The heaviest module (`web`, 1837 s) takes longer than the even split (1594 s). With whole-module shards the wall time is the `web` worker's (1918 s). Split by class and method, the floor is `test_unit_desktop` at 1114 s, so the wall time drops to about the even split: ~1600 s ≈ 27 min on 5 workers.

**Local staging check for aimshee#28** (2026-10-05). Installed `staging` (`f9713f5`, the PR's parent) at runbot's Odoo/enterprise commits, then ran only the PR build's 91 failing tests (runbot-equivalent venv): `67 failed, 24 error(s) of 91 tests`. **All 91 also fail on staging: baseline.** The PR's only own problem is the stray ERROR from `TestInvisibleField`, which needs the PR's new module.

## Decision
- **Template install:** 149 s for 119 modules; cloning takes 0.9 s. A template build is cheap enough to redo whenever the snapshot moves.
- **Full suite on 5 workers:** 32 min wall time vs runbot's 82 min, with **exactly runbot's result** (3320 tests, the same 91 failures). This needs runbot's test-only packages in the venv. About +2.5 GB of RAM for 5 workers with Chrome.
- **at_install build:** runbot's result is reproduced (its 2 failures); the extra local failures are all missing venv packages or the sandbox.
- **Heaviest units:** module `web` 1837 s, class `web.WebSuite` 1210 s, test `WebSuite.test_unit_desktop` 1114 s, against an even split of 1594 s. **Task 12b in scope (built).**
- **Replay hit rate** on the failures the PRs caused: 3/5 with rules (a)–(c), **5/5** with (d) view → `base` all-view tests and (e) asset → `web` JS suites. Almost all red is baseline: aimshee#28's 91 failures all fail on staging too.
- **Recommendation: (1) build Phase 3 selection as designed, with rules (d) and (e) added.** Baseline labelling (Phase 5) deserves equal priority: most of a red build is not the PR's.
- **Gate decisions** (accepted by the user 2026-10-02, implemented in Task 11b): at_install part in full runs + prepare runs at_install tests + workers `-at_install`; per-version `exclude_tests` (18.0 built in); runbot's Odoo commit = build-day heads (no change); client submodules off by default. Added from the measurements: a warning when the venv lacks `websocket-client`/`phonenumbers`/`pdfminer.six`.
- **Spec reconciled** (§1, §5, §6, §7, assumptions).

## Phase 1–2 verification
- **Full suite on Odoo 18** (unit + PostgreSQL + real Odoo): 127 passed, 0 skipped (1 third-party Starlette deprecation warning).
- **Bootstrap + runner integration tests on the other versions** (12 tests each):
  - 17.0: 12 passed. 19.0: 12 passed.
  - 16.0: 11 failed with `/home/odoo/odoo-dev/venv-16.0`, because **that venv has no setuptools**, so `import pkg_resources` fails and plain `odoo-bin --version` crashes too. odoo-ci reported it as an error event (`Odoo crashed … No module named 'pkg_resources'`). With a scratch overlay venv adding `setuptools<81`: **12 passed** (725 s). Fix for the real venv: `~/odoo-dev/venv-16.0/bin/python -m pip install "setuptools<81"`.

## Parity
`odoo-ci run --full` on psae-aimshee, PR #28 head `8053638`, from a local clone, with 18.0 sources pinned to runbot's commits (`branch = "2bce6a999c4e"` / `"cbe7b36fe9d"` in config.toml), the runbot-equivalent venv and 5 workers. The run builds the template at the merge base (`staging` `f9713f5`), prepares `-i psae_gold_invoice_vat` with its at_install tests, then runs 5 post_install workers plus the at_install part.

**Run 1** (2026-10-05, first run, so sharding used the test-count heuristic): **48.7 min** wall, status `failed`, results `pass 5444 · fail 74 · error 44 · skip 49`.
- **post_install: all 91 runbot failures reproduced, none missing.** 1 extra: `auth_totp` `TestTOTP.test_totp_administration` — a tour step timed out (10 s, user menu not found) with 6 Odoo processes plus Chrome sharing the CPU; runbot passed it. Load-flaky: Phase 5's retry handles this.
- **Stray ERROR lines** captured as `log:` results: the PR's own `base` `TestInvisibleField` view error ✓, the `sale_management` tour + `odoo.http` errors ✓, the `mail` composer tour ✓ (as runbot), plus the TOTP tour above.
- **at_install part: runbot's 2 `sale_purchase_stock` failures reproduced.** Extras: 2 `TestConfigManager` (sandbox `TMPDIR`, see the at_install build section), and 14 `base` `TestRunnerLogging*` — **an odoo-ci bug**: bootstrap counted the deliberate errors Odoo's metatests feed to a throwaway result. Fixed in `8b14014` (unit test + real Odoo: 15/15 pass).
- Sharding on the first run: the heuristic counts every `def test_` and put `base` alone on worker 0, because it counts `base`'s many at_install tests, which workers no longer run. Worker 0 finished early while `web` held its worker for most of the run. Only the first run of a project is affected; later runs use recorded durations.

**Run 2** (same inputs, template reused, sharding from run 1's recorded durations, bootstrap fix in): **29.6 min** wall (runbot: 82 min post_install + 8 min at_install, as separate builds), results `pass 5459 · fail 71 · error 31 · skip 49`.
- **post_install: exactly runbot's 91 failing tests — none extra, none missing.**
- **at_install part:** runbot's 2 `sale_purchase_stock` failures, plus the 2 `TestConfigManager` failures caused by the sandbox's `TMPDIR` (not seen in a normal shell).
- **Stray ERROR lines:** the same as runbot's (the PR's `base` view error, the `sale_management` and `mail` tours with `odoo.http`, and the at_install module summary).
- Worker wall times: 1768 / 1678 / 1547 / 1260 / 1400 s; at_install part 888 s in parallel; prepare 5 s.
- `web` was **not** split: its recorded 1381 s was just under the even share (1387 s), so Task 12b's rule ("heavier than its share") left it whole. The spread between workers comes mostly from run-to-run variation in durations under load. Tuning idea for Phase 5: also split modules above about half the share, to give the packing slack.

## Change loop and agent loop
In the same aimshee clone, after the two full runs (template reused). I followed `skill/odoo-ci/SKILL.md` myself; no separate agent session was spawned.
- Broke one of the PR's own tests (`assertEqual(1, 2)` in `TestGoldInvoiceVat.test_requires_vat_product`), then ran `odoo-ci run --json` (default `changed` mode) → `{"run_id": 3}`, polled with `odoo-ci status 3 --json`.
  - Run 3: **`failed` in 16 s**, `tags_spec` = `/psae_gold_invoice_vat` (client modules only; standard modules' tests are Phase 3). 2 results, 1 fail, 1 pass. The module's 2 test methods ran on 2 workers: with only one module in the run, it counts as heavier than its share and was split by method.
  - `odoo-ci failure 11222 --json` gave the status, the message `AssertionError: 1 != 2 : odoo-ci change-loop check` and the traceback.
- Reverted the file, then ran `odoo-ci rerun-failed 3 --wait --json` → run 4 (`failed` mode, tags `/psae_gold_invoice_vat:TestGoldInvoiceVat.test_requires_vat_product`): **`passed` in 12 s**.
- One stumble, and it was in my own polling script: `run --json` returns `{"run_id": N}` while `status` returns `{"id": N, …}`. The skill and `docs/cli-json.md` both say so; I read `id` and polled an empty run id. Worth keeping in mind for agents: the key differs between the two commands.

## Open items for the Phase 3 plan
- Static selector with rules (a)–(e) (Step 0 replay: (d) view → `base` all-view tests, (e) asset → `web` JS suites), `explain`, the >60% → full threshold. Rule (b) must cope with `res.company`/`res.config.settings` inheritance (it would select almost everything).
- Phase 5 priorities raised by Step 0: baseline labelling (about 99% of red in the sampled builds was baseline), flaky retry (TOTP tour under load), a venv requirements check beyond the three packages, and the split rule's threshold.
- First-run sharding weights: the test-count heuristic counts at_install tests that workers no longer run. Use runbot-like per-module seeds or post_install-only counts.
