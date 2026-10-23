# Handoff 2026-10-23: runbot parity confirmed (roadmap row 7); the roadmap is done

Previous: `2026-10-22-roadmap-done.md` (rows 3–19 but 7).

## Done
- **Row 7, parity check.** `odoo-ci run --full` on `psae-aimshee` `33dd7bf7`, sources pinned to psxrunbot build
  807573's odoo/enterprise commits, against that build. Every test runbot ran (2283 at_install, 3343 post_install
  and JS) ran in odoo-ci, in the same part; no failure on either side but two sandbox artifacts
  (`base:TestConfigManager`, from `TMPDIR`). Details and timings: `docs/measurements/parity-aimshee-2026-10-23.md`.
- **Fix:** Odoo's at_install summary lines (`Module %s: … failures …`, `At least one test failed …`) no longer
  become extra `error` results (`bootstrap.IGNORED_LOG_FORMATS`; `test_error_log_handler_reports_stray_errors_only`).
- **Backlog:** first-run weights of web's JS suites (new "Sharding" section).

## How the check was run (to repeat it)
- psxrunbot pages: through the user's Chrome (Claude in Chrome), since Cloudflare blocks other browsers. Build
  logs are public: `https://psrunbotNN.odoo.com/runbot/static/build/<build>-<version>/logs/<step>.txt`.
- Pin sources without code changes: a scratch config whose `branch` is a SHA (`SourceManager.current` uses
  `rev_parse`), own `data_dir`, `daemon_port`, `http_port_base`: `~/Dev/.other/odoo-ci-parity/config.toml`.
- In Claude Code's sandbox each Bash call has its own network namespace: start the CLI and its daemon in **one**
  background call (`run --full --wait`). A daemon started in another call is unreachable, and a second daemon's
  startup cleanup aborts the first one's run (and drops every `odooci_run_*` DB, the user's included).

## Prompt for the next agent
```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md and docs/handoff/2026-10-23-parity-done.md.
The roadmap is done. Next: pick items from docs/backlog.md ("Deferred from the 2026-10-22 reviews" first, then
"Sharding"). Propose a short design and wait for my answer before writing a plan with superpowers:writing-plans.
```
