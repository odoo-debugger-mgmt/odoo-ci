# Pre-Push Hook and Local Dashboard — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** spec phase 4.
- `odoo-ci hook install` adds a git pre-push hook that runs a fast run of the commit being pushed. Whether `new`
  failures block the push or only warn is a user setting (user's decision, 2026-10-22).
- `odoo-ci dashboard` opens a local page served by the daemon, for browsing projects, runs, a run's failures by
  label, and one failure (executor's call: what the dashboard is for).

**Architecture:**
- **Hook:**
  - `hooks.py` writes and removes a small POSIX shell script in the repo's hooks directory
    (`git rev-parse --git-path hooks`, so `core.hooksPath` is honoured). The script runs
    `odoo-ci hook run --repo "$(git rev-parse --show-toplevel)"`.
  - `odoo-ci hook run`:
    - queues a `fast` run with `committed=True`: the push sends commits, not the working tree;
    - waits for it, labels included (bounded by `hook_timeout`);
    - prints the run summary;
    - decides with the setting.
  - Setting: `hook = "warn" | "block"` in the repo's `.odoo-ci.toml`, else `[general] hook` in `config.toml`, else
    `"warn"`.
- **Dashboard:**
  - `GET /` on the daemon returns `dashboard.html`, a static page shipped in the package (inline CSS/JS, no build
    step). It reads the existing JSON API (`/runs`, `/runs/{id}`, `/runs/{id}/results`, `/results/{id}`).
  - `odoo-ci dashboard` prints the URL and opens it (`webbrowser.open`) unless `--no-open`.

**Tech Stack:** Python 3.12, Typer, FastAPI, plain HTML/JS, pytest, `uv`.

**Spec:** roadmap rows 13–14; design spec "Delivery phases" 4 ("pre-push hook (fast run, block on `new` failures)
and a local dashboard of runs"); user decision "should be configurable by the user" for the hook.

## Design decisions
- **User:** block or warn is a setting.
- **Executor's calls:**
  - **Default `warn`.** A blocking default would surprise people who only installed the hook to see results.
  - **What blocks** (with `block`): `new`, `changed`, or `unlabelled` failures, or run status `error`. Unlabelled
    failures are treated as yours, as the agent skill does. `baseline` and warnings never block.
  - **The run tests `HEAD`** (`committed=True`).
    - A pre-push hook receives the refs on stdin. odoo-ci tests `HEAD` (the usual case: pushing the current
      branch) and says so when the pushed ref is not `HEAD`: it reads stdin, and if no local sha equals `HEAD`, it
      warns "pushing another ref: tested HEAD".
    - Deletions (local sha all zeros) and pushes with no matching ref skip the run.
  - **Skips:**
    - `git push --no-verify` skips the hook itself (git's own option);
    - `ODOOCI_HOOK=off` skips it too;
    - a daemon that cannot start → warn and let the push go, even with `block`, since odoo-ci being down must not
      block work. It says so.
  - **`hook_timeout`:** `[general] hook_timeout = 1800` seconds. On timeout: warn ("still running: odoo-ci watch
    N") and let the push go, even with `block`.
  - **Install:**
    - refuses when a pre-push hook exists that is not odoo-ci's (it looks for a marker comment), and names the file;
    - `--force` replaces it, after saving it as `pre-push.odoo-ci-backup`;
    - `odoo-ci hook uninstall` removes only odoo-ci's own hook.
  - **Dashboard:**
    - read-only;
    - its page polls the run it shows every 5 s while that run is queued or running;
    - no new API endpoints, except `GET /projects`, which the runs list needs to filter by project (it returns
      what `store` already has: id, name, root, version, last_used_at).
- `docs/cli-json.md` gains `hook run --json`: `{"run_id": N, "decision": "pass"|"warn"|"block"|"skip", "reason": str}`.

## Global Constraints
- The hook script must work with `/bin/sh` (dash): no bashisms.
- Never write in a client repo outside its git hooks directory, and only on `hook install` / `hook uninstall`.
- The dashboard only binds where the daemon binds (127.0.0.1); no external assets (works offline).
- TDD; commit per task; stage files explicitly.

## Review Focus
1. **An existing foreign pre-push hook:** never overwritten without `--force`, and backed up with it. Covered by
   `test_install_refuses_a_foreign_hook_and_backs_it_up_with_force`.
2. **`core.hooksPath` set:** the hook goes there. Covered by `test_install_honours_core_hooks_path`.
3. **A push that deletes a branch:** no run, the push goes. Covered by `test_hook_run_skips_deletions`.
4. **Daemon down with `block`:** the push goes, with a warning. Covered by `test_hook_run_never_blocks_when_odoo_ci_cannot_run`.
5. **The dashboard page with an empty store:** it renders "no runs yet" and has no JS errors. Checked in the browser
   pane against a daemon started on a scratch data dir, plus `test_dashboard_page_is_served`.

---

### Task 1: Hook install/uninstall
**Files:** Create `src/odoo_ci/hooks.py`. Modify `src/odoo_ci/cli.py` (a `hook` sub-app: `install`, `uninstall`,
`run`). Test: `tests/test_hooks.py`.

**Interfaces:**
- Produces:
  - `hooks_dir(repo: Path) -> Path`;
  - `install_hook(repo: Path, *, force: bool = False) -> Path` (raises `ProjectError` on a foreign hook without
    force);
  - `uninstall_hook(repo: Path) -> bool`;
  - `MARKER = "# installed by odoo-ci"`;
  - `HOOK_SCRIPT` (POSIX sh).
- [ ] **Step 1: failing tests.**
  - `test_install_writes_an_executable_hook` (mode 0o755, contains MARKER and `odoo-ci hook run`);
  - `test_install_refuses_a_foreign_hook_and_backs_it_up_with_force`;
  - `test_install_honours_core_hooks_path`;
  - `test_uninstall_removes_only_odoo_cis_hook`;
  - `test_hook_script_is_posix` (runs `sh -n` on it).

  All use a `make_repo` repo under tmp_path.
- [ ] **Step 2:** run them. Expected: FAIL. **Step 3:** implement. **Step 4:** unit suite. **Step 5:** commit.

### Task 2: `hook run` decides
**Files:** `src/odoo_ci/hooks.py` (`decide(run: dict, mode: str) -> tuple[str, str]`, `read_push_refs(stdin_text,
head) -> tuple[bool, str | None]`), `src/odoo_ci/cli.py` (`hook run`), `src/odoo_ci/config.py` (`hook`,
`hook_timeout`), `src/odoo_ci/project.py` (`RepoSettings.hook`). Tests: `tests/test_hooks.py`, `tests/test_cli.py`,
`tests/test_config.py`.
- [ ] **Step 1: failing tests.**
  - `test_decide`, a table:
    - passed → pass;
    - failed with new failures → block or warn, per mode;
    - only baseline failures → pass;
    - changed failures → block or warn;
    - unlabelled failures → block or warn;
    - error → block or warn;
    - cancelled → warn.
  - `test_hook_run_skips_deletions`: stdin `"refs/heads/x 0000… refs/heads/x abc…"`, so decision skip and no
    POST.
  - `test_hook_run_never_blocks_when_odoo_ci_cannot_run`: the fake client raises on POST, so exit 0 with a warning.
  - `test_hook_setting_repo_overrides_config`.
  - CLI with the fake client: `hook run` exits 1 on block and 0 on warn, and `--json` prints the decision.
- [ ] **Step 2:** run them. Expected: FAIL. **Step 3:** implement. Waiting reuses `_wait_and_report`'s polling,
  including labels: wait while `labels` has `unlabelled` and the labels are pending (`ui.labels_pending`), within the
  timeout. **Step 4:** unit suite. **Step 5:** commit.

### Task 3: Dashboard
**Files:** Create `src/odoo_ci/dashboard.html`. Modify `src/odoo_ci/daemon/app.py` (`GET /`, `GET /projects`),
`src/odoo_ci/cli.py` (`dashboard`), `pyproject.toml` (package data, if needed for the html). Tests:
`tests/test_daemon.py`, `tests/test_cli.py`.
- [ ] **Step 1: failing tests.**
  - `test_dashboard_page_is_served`: `GET /` gives 200 with text/html containing `<title>odoo-ci</title>`.
  - `test_projects_are_listed`.
  - CLI: `dashboard --no-open` prints `http://127.0.0.1:<port>/`.
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3:** implement the page with three views on hash routes:
  - `#/`: runs of every project, newest first, project filter, and status/labels counts as in the run table;
  - `#/run/N`: summary, failures grouped like `odoo-ci failures`, warnings;
  - `#/result/N`: the detail view, with message, base message, traceback, log tail and screenshot paths.

  Colours from CSS variables, with light and dark via `prefers-color-scheme`.
- [ ] **Step 4:** unit suite. Then check the page in the browser pane against a daemon on a scratch data dir with a
  few fake runs. **Step 5:** commit.

### Task 4: Docs
- [ ] `guide.md`: a new "Pre-push hook" section and "Dashboard" lines.
- [ ] `cli-json.md`: `hook run --json`, `GET /projects`.
- [ ] `SKILL.md`: agents do not install hooks themselves.
- [ ] `roadmap.md`: rows 13–14 ✓.
- [ ] Final review, handoff, merge, push.
