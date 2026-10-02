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
