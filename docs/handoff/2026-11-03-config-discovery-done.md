# Handoff 2026-11-03: part B (config init discovery) built on `config-discovery`; part E next

Previous: `2026-11-02-doctor-checks-done.md`. Setup-flow overview: `2026-10-29-setup-flow-next.md`. Design:
`docs/superpowers/specs/2026-10-29-setup-flow-design.md` section "B. Discovery in `config init`".
Plan: `docs/superpowers/plans/2026-11-03-config-init-discovery.md`.

## State
- Branch `config-discovery` (from `main` at `89a4168`, 13 commits) holds part B. **It is not merged into `main`,
  and nothing is pushed.** Push and merge only when the user asks.
- Tests on the branch: 856 passed, 35 skipped (unit + PostgreSQL; the part C branch had 792). Real Odoo was not
  run: no run code changed.
- Each task was reviewed; a final whole-branch review found two Important issues (the printed venv command
  created a venv `find_venv` never found for `odoo18`-style names; `--json` printed nothing when nothing was
  writable) and a fix wave (`5b422b0..7a7fe67`, 6 findings) addressed them; re-review clean.

## What part B did
- `config init` finds odoo, enterprise and design-themes checkouts by content (manifests, `release.py`, git
  remote), not by folder name alone, under `~/Dev`, `~/odoo`, `~/odoo-dev` and the other default roots
  (`--root` adds one; `--from <odools.toml>` uses its profiles as the candidates instead of the walk).
- Each checkout gets its real remote and `<remote>/<version>` branch; conflicting candidates are resolved and the
  pick is always said; a checkout with no official remote is written anyway with a note.
- Venv lookup, then per-version lines with what is missing and the commands to create it (venv, clone, remote add).
- design-themes is reported "not added" (psxrunbot does not mount it); 15.0 and saas are listed as unsupported.
- It ends with doctor's checks of what it wrote (`check_config`, `check_version`, `check_remotes`).
- `--json` for agents (`docs/cli-json.md`); prints the findings with action `none` and exits 2 when nothing can
  be written. `--from` and `--root` together exit 2.

## Calls the plan made (check these)
- odools.toml: without `--from` the folders are walked and odools.toml only supplies a venv when the folders
  have none; with `--from` its profiles replace the walk.
- Walk: depth 0-3 per root; never descends into checkouts, module folders, venvs, hidden folders,
  `node_modules`, `__pycache__`; a checkout reached twice counts once.
- Path version: regex on the path components plus the root's name; innermost single match wins.
- Unsupported versions (15.0, saas) listed under `skipped`, printed dim.
- Enterprise/design-themes version from a sibling odoo only when the parent's odoo checkouts agree.
- No venv command run: the venv goes next to the odoo checkout, named like it; Python 3.12 (3.10 for 16.0).
- No remote: written with `origin/<v>` plus a `git remote add` note.
- Closing checks cover every version this run found that is in the config afterwards.

## Controller rulings (check these)
- R1: `layout.release_version` returns the raw series or None; support is decided with `config.SUPPORTED_VERSION`.
- R2: discovery prefixes notes lacking the kind/version ("odoo 18.0: ...").
- Below 16 a path match needs the `.0` suffix (so `enterprise-15.0` is unsupported, dates are not read as versions).
- `pick_remote` falls back to the first remote by name (unofficial); None only with no remote.
- A venv picked for several versions gets a yellow note.
- `--from` unreadable/malformed is a clean error; `--from` with `--root` is refused.
- Per-version JSON `written` means written by this run; `venv: null` means unusable.
- `find_venv` also tries the sibling name the venv command creates; `--json` with nothing writable prints JSON.

## Runs on this machine (inside the sandbox, scratch config, nothing real touched)
`ODOOCI_CONFIG=~/Dev/.other/odoo-ci-smoke/config-discovery.toml uv run --extra dev python -c "from odoo_ci.entry
import main; main()" config init` (config deleted first), then the same with `--json`.
- Text run: 1.4 s wall, exit 0. 16.0, 17.0, 18.0, 19.0 and 20.0 found under `~/odoo-dev` with
  odoo-/enterprise-/venv- folders, all written with `origin/<v>`; design-themes "not added" for 16.0-19.0; 15.0
  odoo, enterprise and design-themes skipped as unsupported. Closing checks: config OK, odoo/enterprise OK;
  venv WARN for 16.0, 19.0, 20.0 (no websocket-client, phonenumbers, pdfminer.six), 17.0 and 18.0 OK; image
  packages WARN everywhere; remote lines FAIL fast (sandbox denies github.com:22: "Connection closed by UNKNOWN
  port 65535"), expected. Summary: "10 problems to fix, 8 warnings".
- JSON run: 1.1 s, exit 0, action `wrote`, `written` = 16.0-20.0, per-version sources with `official` and
  `fetched`, design_themes path and notes.
- Final review, read-only: walk of the five default roots 0.05 s; `discover` 0.18 s; a full `config init` over a
  copy of the user's real config 1.6 s with closing checks. 16.0-20.0 found, 15.0 dim unsupported, design-themes
  "not added"; a re-run appended only 20.0.

## Open for the user
- **Part B manual check, outside the sandbox** (not done): reinstall
  (`uv tool install --managed-python --python 3.12 /home/odoo/Dev/.other/odoo-ci --reinstall`), then
  `ODOOCI_CONFIG=/tmp/odoo-ci-try.toml odoo-ci config init`: their real layout found, real remotes in `branch`,
  remote checks OK. Compare their own `~/.config/odoo-ci/config.toml` with what discovery wrote.
- The part A and part C manual checks are still unconfirmed.
- Merge `config-discovery` into `main` (and `doctor-checks`, if not yet) and push when they want it.

## Next: part E (first-run docs, size S)
"done" criteria in `2026-10-29-setup-flow-next.md`.

## Deferred minors
`docs/backlog.md` "Config discovery (2026-11-03 review)" (26 items, from the task and final reviews).

## Prompt for the next agent
```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md, docs/handoff/2026-11-03-config-discovery-done.md,
docs/handoff/2026-10-29-setup-flow-next.md and the part E section of
docs/superpowers/specs/2026-10-29-setup-flow-design.md. Write the plan for part E (first-run docs) with
superpowers:writing-plans and wait for the user's choice of execution. Branches doctor-checks (part C) and
config-discovery (part B) are not merged into main and nothing is pushed: merge or push only when asked.
```
