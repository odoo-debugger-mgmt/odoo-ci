# Per-test query counts: how stable are they? (backlog "From the runbot source", item B), 2026-10-26

Why: a `slower` signal (a test that runs many more SQL queries than on the base branch) is worth building only if
a test's query count is stable between runs, including when a fast run runs a class without the rest of its module.

Setup: `psae-aimshee` base template `odooci_tpl_6a1e23793fcadc09` (18.0, Odoo `a2e1d43d`, enterprise `f0e2d8bf`,
tree `f9713f5`, 118 modules), venv `venv-18.0`. Plain `odoo-bin` (no bootstrap) with
`--log-handler odoo.tests.stats:DEBUG`, which makes Odoo log every post_install test's time and query count
(`OdooTestResult.stopTest`, `sql_db.sql_counter`; the same code in 16.0–19.0). Each process on its own clone of
the template, `-at_install` plus the 18.0 excluded tests, as odoo-ci's workers. Scripts and data:
`~/Dev/.other/odoo-ci-measure/` (`measure_queries.py`, `analyze_queries.py`, `tours.py`).

- **r1, r2**: the same 5 shards twice (`account` · `base` · `mail purchase purchase_stock` ·
  `stock stock_account sale_stock` · `sale account_accountant account_edi_ubl_cii`), 5 processes in parallel
  (r2 ran alone after a port clash, so under less load than r1).
- **solo**: 72 classes sampled from r1 (seed 26), each alone in its own process (`/module:Class`), the fast run's
  situation next to a baseline.
- **tours**: `stock_barcode` twice in parallel (161 tests, mostly browser tours of 5–11 s, Chrome found).

Test failures were the same in r1 and r2 (baseline failures of this tree); setUpClass/tearDownClass entries are
counted apart.

| comparison | tests | identical | max abs. difference | max relative |
|---|---|---|---|---|
| r1 vs r2 (same shards) | 1,810 | 98.0% | 3 | 0.9% |
| r1 vs solo (class alone) | 626 | 96.5% | 33 | 4.9% |
| tours vs tours | 161 | 99.4% | 1 | 0.1% |
| setUpClass, r1 vs solo | 138 | 73.9% | 8 | — |

The one large difference: `sale_stock:TestControllersAccessRights.test_SO_and_DO_portal_acess` (746 → 713, a
portal HTTP test: fewer queries alone; next, `sale:TestSalesControllers.test_sales_portal_report`, −10).
Median test: 262 queries.

False positives of a rule "flag when the count grew by at least ×R **and** by at least D queries", either
direction, over all 2,597 pairs: none for R ≥ 1.1 at any D ≥ 5, and none for R = 1.05 with D ≥ 20 (one, the
portal test, with D = 10).

Not measured: Odoo 16/17/19 (same counter); a fast run's prepared database (base template + `-u` of the changed
modules) against the baseline's; a baseline taken on another Odoo snapshot (an Odoo update changes counts by
itself); other client repos.

Conclusion: query counts are deterministic enough that thresholds can be tight. The noise is a few queries,
and up to 5% for HTTP tests run alone.
