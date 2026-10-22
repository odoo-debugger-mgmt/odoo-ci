# Traced selection replay (roadmap row 19), 2026-10-22

What: fast-run selection over 20 merged aimshee PRs (`~/Dev/.other/odoo-ci-phase3/prs-psae-aimshee.json`,
scratch clone), static rules only vs static rules plus the traced rule (t) (spec §5: union).

Impact map: the traced run of `docs/measurements/tracing-overhead.md` (the four client modules plus `/sale` and
`/stock`, 255 tests): 66 client functions, 306 (test, function) pairs. A real traced baseline covers every
installed module's post_install tests, so this map is a lower bound of what tracing adds.

| | selected classes (sum over 20 PRs) |
|---|---|
| static rules | 1841 |
| static + traced (union) | 1867 (+26, +1.4%) |

- 16 PRs change client methods; in 12 of them the map has tests that ran a changed method (reason
  `ran <Class.method>, changed in <path>`), and in 6 it adds classes the static rules miss, e.g.
  `sale:TestSaleOrderInvoicing`, `sale:TestSaleOrderCreditLimit`, `sale:TestSaleRefund` (standard sale tests
  that go through the client's `sale.order` overrides without mentioning a client model).
- Cost: +1.4% classes here; the map can only add tests (union), so the fast run's recall cannot drop.
- Not measured: recall gain against real failures (needs the PRs' real full runs). Re-measure with a full traced
  baseline once the daemon has recorded one (`trace = true` is the default from now on).
