# Handoff 2026-11-02: part C (doctor setup checks) built on `doctor-checks`; part B next

Previous: `2026-11-02-part-c-next.md`. Setup-flow overview and the other pending items:
`2026-10-29-setup-flow-next.md`. Design: `docs/superpowers/specs/2026-10-29-setup-flow-design.md` section "C. Doctor".
Plan: `docs/superpowers/plans/2026-11-02-doctor-setup-checks.md`.

## State
- Branch `doctor-checks` (from `main` at `b045892`) holds part C. **It is not merged into `main`, and nothing is
  pushed.** Push and merge only when the user asks.
- Tests on the branch: 792 passed, 35 skipped (unit + PostgreSQL; `main` had 769). Real Odoo was not run: no run
  code changed.
- Each task was reviewed; a final whole-branch review found three Important issues (unpasteable enterprise config
  line, an initialized submodule's dependency blamed on enterprise, a branch without `/` giving an `origin/` fix)
  and a fix wave (`c750a2a..6013af4`) addressed all six findings; re-review clean.

## What part C did
- **Enterprise:** a version without an enterprise source fails (`<v> enterprise`) with the clone command and the
  config lines; with `--repo` it says which needed modules are on no addons path (initialized submodules that
  provide a module keep their own message). An existing enterprise checkout is not re-cloned in the fix.
- **design-themes** configured: WARN (psxrunbot does not mount it), with the removal line.
- **Remote reachable:** `<v> <source> remote` per source, `git ls-remote --heads <remote> <branch>` with fetch's
  fail-fast environment (`gitutil.ls_remote`, `gitutil.remotes`), 20 s timeout, 4 at a time. FAIL with git's
  reason, an auth hint for the shell, a "no remote" fix naming the checkout's remotes, and a bare-branch message.
  An unreadable checkout fails its own line only.
- **SSH agent:** `/health` has `ssh_agent`; doctor WARNs when the shell has an agent and the daemon does not.

## Run on this machine (inside the sandbox, scratch config)
`ODOOCI_CONFIG=~/Dev/.other/odoo-ci-smoke/config-doctor.toml uv run --extra dev python -c "from odoo_ci.entry
import main; main()" doctor` (18.0 odoo, enterprise, design-themes checkouts; data dir under
`~/Dev/.other/odoo-ci-smoke/doctor-data`). Took 0.96 s, exit 1, no crash, no hang. config, postgres, odoo,
enterprise, venv, chrome, data, daemon (not running) OK; design-themes WARN (not mounted), image packages WARN,
system tools WARN. The three remote lines (`odoo`, `enterprise`, `design-themes`) FAIL fast: "origin: Connection
closed by UNKNOWN port 65535" with the fix `run git -C <checkout> ls-remote --heads origin 18.0 in this shell` (the
sandbox denies github.com:22). Summary: "3 problems to fix, 3 warnings".

## Open for the user
- **Part C manual check, outside the sandbox** (not done):
  1. `uv tool install --managed-python --python 3.12 /home/odoo/Dev/.other/odoo-ci --reinstall`
  2. `odoo-ci doctor`: every remote line OK within ~20 s.
  3. `env -u SSH_AUTH_SOCK odoo-ci doctor`: ssh remotes FAIL with "this shell has no SSH agent".
  4. `odoo-ci daemon stop && env -u SSH_AUTH_SOCK odoo-ci daemon start`, then `odoo-ci doctor`: the daemon check
     WARNs (daemon lacks the shell's SSH agent).
  5. `odoo-ci daemon stop`.
- The part A manual check from `2026-11-02-part-c-next.md` is still unconfirmed.
- Merge `doctor-checks` into `main` and push when they want it.

## Next: part B (discovery in `config init`), then E
Part B: `config init` discovers sources laid out as `~/odoo/<version>/{odoo,enterprise,design-themes}` and the
`odoo-<v>`/`enterprise-<v>`/`venv-<v>` folders; sizes and "done" in `2026-10-29-setup-flow-next.md`. Then E
(first-run docs), one plan each.

## Deferred minors
`docs/backlog.md` "Doctor checks (2026-11-02 review)" (13 items, from the task and final reviews). Earlier ones:
"Fetch job" and "Missing dependencies" sections.

## Prompt for the next agent
```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md, docs/handoff/2026-11-02-doctor-checks-done.md,
docs/handoff/2026-10-29-setup-flow-next.md and the part B section of
docs/superpowers/specs/2026-10-29-setup-flow-design.md (approved, calls included). Write the plan for part B
(discovery in `config init`) with superpowers:writing-plans and wait for the user's choice of execution. Part E
follows. Branch doctor-checks (part C) is not merged into main and nothing is pushed: merge or push only when asked.
```
