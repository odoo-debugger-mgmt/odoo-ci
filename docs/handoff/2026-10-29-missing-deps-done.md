# Handoff 2026-10-29: setup-flow part D (missing dependencies explained) built

Previous: `2026-10-29-fetch-job-done.md` (part A, merged into main). Plan:
`docs/superpowers/plans/2026-10-29-missing-deps.md` (executed inline, then one whole-branch review and one fix
pass). Spec section D: `docs/superpowers/specs/2026-10-29-setup-flow-design.md`.

## What is on branch `missing-deps` (not merged, not pushed)
- `scope.missing_dependencies(roots, tree, index, repo_root, sha)`: the modules the roots depend on that the index
  lacks, one per module with its shortest needed-by chain. The source is the initialized submodule that provides it,
  else every submodule not checked out at `sha` (possible providers), else unknown.
  `scope.explain_missing` gives the (message, fix) for each, including the psxrunbot consequence (build 801228).
  `submodule_only_deps` is gone.
- Run: the check runs before `compute_scope` in every mode, whatever `submodules` is, and raises one `ScopeError`
  with one message per missing module (no template build).
- Doctor `--repo`: a `dependencies` check, FAIL per missing module with the run's text, OK when none. The
  "not needed" submodules line is left out when a missing module may come from an uninitialized submodule. The
  check is skipped when the version, its odoo checkout (no `odoo/addons/base`) or its enterprise checkout is
  missing.
- A cached client export is redone once a submodule it left empty has been initialized (the error tells users to
  do that; the stale export would fail the next run).
- Docs: guide Troubleshooting (`dependencies`, `submodules`), `cli-json.md` checks list, spec status line.
- Tests: 769 passed, 35 skipped (unit + PostgreSQL) after the fixes. Real Odoo 18.0: 802 passed on the pre-fix
  code (35 min), and the two real-Odoo submodule tests again after the fixes.

## Decisions (check these)
- Plan decisions 1–5 (approved): `git -C <repo>` in commands, one error per module (shortest chain), the export
  warning stays, doctor reads the checkouts' working trees, a `dependencies` OK line.
- Review re-grade: the stale cached export after initializing a submodule was Minor, treated as Important and fixed.
- A run without enterprise configured still explains enterprise modules as missing; part C makes missing
  enterprise a doctor FAIL.
- Deferred minors: `docs/backlog.md` "Missing dependencies (2026-10-29 review)".

## Next
Part C (doctor: enterprise FAIL, design-themes WARN, `ls-remote`, `/health` ssh_agent) with
superpowers:writing-plans, then B, E. Other pending items: `2026-10-29-setup-flow-next.md` "Other pending items".
The part A manual check outside the sandbox is still open (`2026-10-29-fetch-job-done.md`).
