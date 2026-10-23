# Runbot parity check (roadmap row 7), 2026-10-23

Why: the spec's last open assumption ("Runbot parity is checked by comparing one full local run with one real
runbot build on the same commit").

## Setup

- Runbot: psxrunbot batch 693109, build 807573 (`psae-aimshee`, branch `18.0-6527157-manual-vat-ahmn`,
  2026-10-22 06:17 UTC, host psrunbot12, config PS-Default). Commits: `psae-aimshee:33dd7bf7`, `odoo:36ae520f`,
  `enterprise:4d2e47fa`; no design-themes. Children: 807575 at_install, 807576 post_install `->por`,
  807577 post_install `por->`, 807578 JS unit suite (desktop). Logs: `~/Dev/.other/odoo-ci-parity/runbot-807573/`
  (build pages read through the user's Chrome, past Cloudflare; the `static/build/*/logs/*.txt` files are public).
- odoo-ci: `main` at 86a3f87, `run --full --committed --no-reuse` on `~/Dev/custom/18.0/psae-aimshee` (HEAD
  `33dd7bf7`, clean), scratch config `~/Dev/.other/odoo-ci-parity/config.toml` pinning the sources to runbot's
  SHAs (`branch = "36ae520f"` / `"4d2e47fa"`, no design-themes), own data dir and ports, 5 workers, empty caches.
  Venv `venv-18.0`. Run from Claude Code's sandbox (see "Environment artifacts").
- Comparison: runbot's per-test ids from its `Starting Class.method` lines; odoo-ci's from its results
  (worker 5 = at_install part, workers 0–4 = post_install).

## Result

| part | runbot tests | odoo-ci tests | in both | only runbot | only odoo-ci | runbot failures | odoo-ci failures |
|---|---|---|---|---|---|---|---|
| at_install | 2283 | 2285 | 2283 | 0 | 2 | 0 | 2 (environment) |
| post_install + JS | 3343 | 3345 | 3343 | 0 | 2 | 0 | 0 |

- **Every test runbot ran, odoo-ci ran, in the same part.** The four "only odoo-ci" ids are class-level skips
  (`setUpClass`/`tearDownClass` skipped because a module is not installed or on purpose), which Odoo reports as
  results but never logs as `Starting`.
- odoo-ci passes `/<module>` for the installed modules only; runbot passes every module on the addons path. Same
  tests run (Odoo only runs tests of installed modules), as the backlog's "Watch the post_install `/module` list"
  says.
- Exclusions: runbot's three 18.0 exclusions equal `DEFAULT_EXCLUDE_TESTS["18.0"]`.

## Environment artifacts (sandbox, not odoo-ci)

- `base:TestConfigManager.test_01_default_config` / `test_03_save_default_options` failed: the only difference is
  `screenshots = /tmp/claude-10000/odoo_tests` vs `/tmp/odoo_tests` (Odoo derives it from `TMPDIR`, which the
  sandbox sets). They pass on runbot and outside the sandbox.
- One warning, `wkhtmltopdf: Exit with code 1 due to network error: ConnectionRefusedError`
  (`account:TestAccountEarlyPaymentDiscount.test_invoice_report_without_invoice_date`, which passed): not on
  runbot; most likely the sandbox's `http_proxy` (wkhtmltopdf ignores `no_proxy`).

## odoo-ci findings

- **Fixed:** Odoo's at_install summaries (`Module %s: %d failures, %d errors of %d tests`, `At least one test
  failed when loading the modules.`) were reported as two extra `error` results on top of the failures they
  summarise; `bootstrap.IGNORED_LOG_FORMATS` now drops them, as it already dropped the end-of-run summary.
- **Backlog:** first-run shard weights put `web:WebSuite` (924 s) and `web:MobileWebSuite` (435 s) on the same
  worker (each counts as one browser test): that worker took 47 min, the others 26–32 min. A second run uses
  duration history.

## Time

| | runbot | odoo-ci (cold caches) |
|---|---|---|
| install / template | 81 s | 2 min (head template) |
| at_install | 6 min | 21 min (alongside the 5 post_install workers, 12 CPUs) |
| post_install | 24 / 26 min (two builds) + 15 min JS (third build) | 26–47 min (5 workers) |
| wall | 28 min queued + ~28 min | 49 min |
