# Handoff — 2026-10-22: pre-push hook and dashboard (roadmap rows 13–14)

## State
- Branch `hook-dashboard`, merged to `main` with rows 9–10 and pushed after one combined real-Odoo run.
  Plan: `docs/superpowers/plans/2026-10-22-hook-and-dashboard.md`.
- **User's decision:** whether the hook blocks or warns is a setting: `hook = "warn"|"block"` in `.odoo-ci.toml`,
  else `[general] hook`, default `warn`.
- **Executor's calls:**
  - the dashboard is for browsing runs and failures (read-only);
  - the hook tests `HEAD` (`committed=True`);
  - `hook_timeout` is 1800 s;
  - after the review, a run in `error` with no failing result only warns (odoo-ci's own failure, e.g.
    PostgreSQL down).
- **`hooks.py`:**
  - `install_hook` / `uninstall_hook`. The script is POSIX sh with a marker; it unsets git's local env vars and
    execs `odoo-ci hook run --repo <root>`;
  - `read_push_refs`;
  - `decide`.
- **`cli.py`:**
  - `hook install|uninstall|run`. `hook run` is best-effort: only a `block` decision exits non-zero;
  - `dashboard` (`--no-open`).
- **`client.py`:** `daemon_env` starts the daemon without `GIT_DIR` and the other repository variables.
- **`daemon/app.py`:**
  - `GET /` serves `dashboard.html` (static, inline CSS/JS, light/dark);
  - `GET /projects`.
- **Checked in the browser pane** against a scratch server: the runs list, a run with new, changed and baseline
  failures and a warning, and a changed failure's detail. No console errors. The reviewer checked the empty
  store in headless Chrome.
- **Final review** (fresh reviewer, Opus 5.5): 1 Critical, 6 Important, all fixed except one taken as a call (the
  `error` rule above):
  - Critical: `GIT_DIR` leaked from a linked worktree's hook into the daemon;
  - the push of another branch was blocked by HEAD;
  - a labelling timeout blocked;
  - errors after the run exited non-zero;
  - `--force` wrote through a symlinked hook;
  - a global `core.hooksPath` installed the hook silently for every repo.
- **Deferred minors:**
  - wording when stdin is a TTY or empty;
  - tag-only pushes run HEAD;
  - no progress output while waiting;
  - `uninstall` does not restore `pre-push.odoo-ci-backup`, and a second `--force` overwrites it;
  - `/runs?repo=` with a deleted root returns 400 in the dashboard filter;
  - the dashboard poll is not rescheduled after an error, has no request sequencing, and hides unknown labels;
  - `hook_timeout` is not validated;
  - `hook install` does not say which mode is in effect.
