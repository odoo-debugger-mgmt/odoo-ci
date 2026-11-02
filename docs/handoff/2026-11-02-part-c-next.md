# Handoff 2026-11-02: setup-flow parts A and D merged; part C next

Previous: `2026-10-29-missing-deps-done.md` (part D), `2026-10-29-fetch-job-done.md` (part A). The setup-flow
overview and the other pending items: `2026-10-29-setup-flow-next.md`. Design (approved, calls included):
`docs/superpowers/specs/2026-10-29-setup-flow-design.md`.

## State
- `main` at `7715151` holds parts A (fetch as a background job) and D (missing dependencies explained), both
  fast-forwarded locally. The branches `fetch-job` and `missing-deps` are deleted.
- **Nothing is pushed**: `main` is 15 commits ahead of `origin`. Push only when the user asks.
- Tests on `main`: 769 passed, 35 skipped (unit + PostgreSQL). Real Odoo 18.0: 802 passed on part D's pre-fix
  code (35 min); the two real-Odoo submodule tests passed again after the fixes. The full real-Odoo suite has not
  run on the merged tip.
- `git branch -d` warns "could not lock config file .git/config" in the sandbox; the branch is deleted anyway and no
  `branch.<name>` config is left.

## What parts A and D did (details in their handoffs)
- **A:** `sources fetch` runs as a daemon job (`daemon/fetchjob.py`), one line per repo as it finishes, exit
  0/1/2/130, fail-fast git (no prompts, ssh `BatchMode=yes ConnectTimeout=20`, per-call timeout) with auth and
  timeout hints, busy / not-responding client messages.
- **D:** `scope.missing_dependencies` + `scope.explain_missing`: one error per missing module (shortest needed-by
  chain), naming the initialized submodule that provides it, the uninitialized submodules that may, or the addons
  path; with the psxrunbot consequence (build 801228). `run` raises it before any template; `doctor --repo` has a
  `dependencies` check (skipped without the version's odoo or enterprise checkout). A cached client export is redone
  once a submodule it left empty is initialized.

## Open for the user
- **Part A manual check outside the sandbox** (not confirmed done):
  `uv tool install --managed-python --python 3.12 /home/odoo/Dev/.other/odoo-ci --reinstall`, `odoo-ci daemon stop`,
  `odoo-ci sources fetch` (one line per source, exit 0), then `odoo-ci daemon stop && env -u SSH_AUTH_SOCK odoo-ci
  sources fetch` (each ssh source fails with the "no SSH agent" message within ~20 s, exit 1), then
  `odoo-ci daemon stop`.
- Push `main` when they want it on origin.

## Next: part C (doctor), then B, E
Write the plan for part C with superpowers:writing-plans (spec section "C. Doctor"), then wait for the user's
choice of execution. What C must do:
- Enterprise missing → FAIL, with the clone command and config lines; with `--repo`, say whether the repo's
  dependency closure needs an enterprise module.
- design-themes configured → WARN (psxrunbot does not mount it).
- Remote reachable: `git ls-remote --heads <remote> <branch>` per source, A's fail-fast environment, 20 s timeout,
  up to 4 at a time; FAIL "no remote …" when the checkout lacks the remote.
- `/health` gains `"ssh_agent": true|false`; doctor WARNs when the shell has an agent and the daemon does not.

Hooks from A and D that C builds on:
- A's fail-fast git environment and error hints live in `gitutil.fetch` and `daemon/fetchjob.fetch_error_text`;
  `ls-remote` should share the environment, not copy it.
- D's `doctor._dependency_checks` skips when enterprise is missing; C's enterprise FAIL is what replaces that
  silence. Its `--repo` "needs an enterprise module" line can reuse the same `build_odoo_env` + `scan_addons`
  setup.
- D ruling: a `run` without enterprise still explains enterprise modules as missing (and may name an unrelated
  submodule as a possible provider). C's doctor FAIL is the agreed answer; the run's text is unchanged.

Then B (discovery in `config init`) and E (first-run docs), one plan each, sizes and "done" in
`2026-10-29-setup-flow-next.md`.

## Deferred minors added by A and D
`docs/backlog.md` "Fetch job (2026-10-29 review)" and "Missing dependencies (2026-10-29 review)". The other
pending items, by value, are in `2026-10-29-setup-flow-next.md` "Other pending items" (unchanged).

## Housekeeping
- The untracked 0-byte files in the repo root (`.bashrc`, `.gitconfig`, `.idea`, …) are still there; not ours to
  delete.
- `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`'s phase list still lacks "Done" on phases 4–6.
- The two previous handoffs still say "not merged" in their headings; this file supersedes that.

## Prompt for the next agent
```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md, docs/handoff/2026-11-02-part-c-next.md and
section "C. Doctor" of docs/superpowers/specs/2026-10-29-setup-flow-design.md (approved, calls included). Write the
plan for part C with superpowers:writing-plans and wait for the user's choice of execution. Parts B and E follow,
one plan each. main is 15 commits ahead of origin: push only when asked.
```
