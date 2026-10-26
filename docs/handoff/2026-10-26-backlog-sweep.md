# Handoff 2026-10-26: backlog sweep (six branches)

Previous: `2026-10-23-parity-done.md`. The user asked to "do the backlog items too". The backlog was worked in six
themed branches, each with a plan (`docs/superpowers/plans/2026-10-23-*.md`), TDD, a fresh Opus reviewer and a fix
pass; they were merged into `sweep-integration` and checked with one real-Odoo suite (result below).

## What changed, by branch
- **errors-warnings** (sweep 1): thread and unraisable exceptions are `stray` events from bootstrap (the test that
  ran is in the message, not the identity); warnings of runs that stop early are kept; filesystem roots from the
  config (full prefixes, project roots registered before the fingerprint refresh); INFO records with an unraised
  exception are not errors; long messages keep start and end; process ids cleaned in fingerprints.
- **daemon-labels** (sweep 2): `odoo_update` ("red on the base branch since the Odoo update"); `background_hours`
  and `background_idle_minutes` (an asked-for `baseline run` ignores them); basecheck labels for `stderr`/`install`;
  preemption races; read-only `GET /baseline`; fetcher keeps fetch results.
- **selection** (sweep 3): client reports select `base:TestReports`; base-class changes, ORM-meaningful fields,
  invalid selection defaults, `_inherits` (blast reaches every delegator), stored computes declared elsewhere,
  imported field classes, inherited views without `model`, comment-only edits (tokenize), unstripped old files;
  `explain` groups and `selection.dropped`; nested-class qualnames for the impact map. Index v6.
- **runs-sweep** (sweep 4): exact modes install only what the project has (item by item); rerun-failed of a
  `--full` run (and its reruns) starts from the fresh head install; JS-suite first-run weights; reused runs (own
  warnings once, root source, pending basecheck); template gc per database and per project; `tree_key` follows
  in-tree directory links.
- **parity-sweep** (sweep 5): export-ignored files and folders in the uncommitted warning, references read once per
  module; doctor system tools and `rl-renderPM`; `odoo-ci config exclusions <build log>`; pre-commit as
  psxrunbot's precommit build (git archive export, before reuse, exit 1 only, cancel, cached per commit).
- **minors-6** (sweep 6): pre-push hook progress, no wait for a held baseline (but for a basecheck), restore of the
  saved hook (+x); `/runs?repo=` normalization; impact map (tracing per test suite, PY_RESUME, tool ids, at_install
  part traced, `notice` events, one-query `impact_tests`); daemon leftovers; stray-hook robustness; dashboard
  sequencing.

## Checked outside the code
- psxrunbot fails installs on submodule-only dependencies: build 801228 (psae-al-umnia) — backlog "Submodules".
- Cross-module test bases: 9 client classes inherit a base of another module untagged; 1 base is tagged —
  measured, not built (backlog "Selection").

## Rulings (the executor's calls)
- "WARNING printed outside logging" not built: runbot's `_check_warning` reads WARNING log lines only.
- `RESULTS_VERSION` stays 3: a bump would requeue every project's baseline; cost: a >4000-char message reads `new`
  once against an old baseline.
- A continuation line right after an exception is never the next printed block's header (display only).
- `VIEW_WIDE_TESTS` stays hard-coded: no static pattern finds TestInvisibleField without false positives.
- An own field named `name` on a new model is `touched` (the ORM gives it a meaning).
- `failed`/`tags` on a dirty tree run only their specs; `-m` runs keep at_install tests of changed modules only.
- Perf minors left: cold index of every module (27 s), client modules parsed twice, `--full` exports the unused
  base tree, full reuse pays `ensure_head` when evicted; single-worker runs keep cloning.
- gc keeps the newest row per kept database (a carried row replaces the old one).
- The venv's Python is not compared with the image's (psxrunbot names the Docker tag only).
- Impact-map recall not measured; a carried reference's `odoo_update` is never cleared; `watch` keeps waiting for
  a held baseline (the hook stops).

## Left in the backlog
`docs/backlog.md`: "Deferred from the 2026-10-23 reviews" (pre-commit home gc, doctor wording, one-level view
resolution, …), cross-module test bases (measured), excluded-tests refresh of the built-in lists, the lower-priority
runbot features (per-module stats, upgrade testing, lint on added lines), submodule mounting (needs psxrunbot
admins), Starlette's deprecation warning.

## Real-Odoo suite
Full suite on the merged tree (18.0): 726 passed, 2 failed, 31m54s. Both failures were expectations older than intended changes (a hooked stray traceback names its test in the message; stored uncommitted entries gain `export_ignored`); updated, both pass (27 s). Unit suite: 694 passed.

## Prompt for the next agent
```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md and docs/handoff/2026-10-26-backlog-sweep.md.
The roadmap and most of the backlog are done. Next: the lower-priority runbot features in docs/backlog.md
("From the runbot source"), or what the user asks. Propose a short design and wait for my answer before writing a
plan with superpowers:writing-plans.
```
