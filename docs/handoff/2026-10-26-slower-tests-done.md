# Handoff 2026-10-26: slower tests (per-test query counts)

Previous: `2026-10-26-backlog-sweep.md`. The user picked from the lower-priority runbot features in the backlog
("From the runbot source").

## Decided
- **Upgrade testing: dropped.** Version-to-version upgrades need Odoo's private upgrade scripts. Fast runs already
  do base → head (`_prepare`: base template plus `-u <changed>`), and runbot's module-state check adds nothing
  there: Odoo 16–19 already log an ERROR for stuck states, and odoo-ci reports it red. Recorded in `docs/backlog.md`.
- **Lint on added lines (semgrep): skipped.** psxrunbot runs none, and its rules live in its database.
- **Per-module stats → per-test query counts ("slower tests"), built.** Measured first
  (`docs/measurements/query-counts.md`):
  - 98% of tests had the same count across two identical runs (max ±3), and 96.5% when a class ran alone (max 33,
    a portal test).
  - Browser tours were as stable.
  - No false positive at ×1.1 / +20.

## What changed (branch `slower-tests`, plan `docs/superpowers/plans/2026-10-26-slower-tests.md`)
- `bootstrap.py`: `result` events carry `queries` (`odoo.sql_db.sql_counter` from startTest to stopTest).
- `store.py`: results gain `queries` and `base_queries`.
  - `set_base_queries(run, base)` matches passing tests on `test_id`.
  - `slower(run)` applies `queries*10 >= base*11 and queries-base >= 20`. It returns `None` when nothing was
    compared.
  - The run JSON gets `slower`; reuse copies `queries`, not `base_queries`.
- `runner.py`: the at_install part stores no count (`result_from_event(..., queries=False)`).
- `scheduler.py`: the baseline that labels a run (now or when it finishes later) also compares counts. A basecheck
  never compares.
- CLI summary: a line plus up to 10 tests. Run table: `40 passed · 2 slower tests`. Dashboard: a section on the run
  page and the same text in the list. `docs/cli-json.md` and `SKILL.md` updated.
- Never affects status, labels, exit codes or the pre-push hook.

## Executor's calls
- Comparison uses `test_id` (file included), so two classes with the same name in one module never mix.
- A carried baseline compares too: its Odoo update touches nothing in scope.
- The dashboard's run list skips the slower part for error runs, as the CLI does.
- Some real-Odoo assertions were added after the implementation; the unit tests were red first.

## Checks
- Unit suite: 709 passed, 34 skipped.
- Real-Odoo suite (18.0): 743 passed in 32m13s.
- Dashboard checked with headless Chrome on a seeded store. The browser pane cannot reach a server started inside
  the sandbox.

## Final review (fresh Opus reviewer)
- Ready with fixes; no Critical findings. Both fixes were test-first:
  - a baseline finishing later now also compares passing runs, and runs a basecheck already labelled
    (`Store.runs_awaiting_comparison`);
  - an index on `results(run_id, test_id)` makes `set_base_queries` linear: about 1 s per run on a real baseline
    before, quadratic growth.
- Deferred minors:
  - run lists embed the whole `slower` list of each run;
  - the CLI shows 10 slower tests with no "… N more" line;
  - same-name classes in two files of a module print the same name.

## Left
`docs/backlog.md` "From the runbot source":
- setUpClass counts are not compared.
- at_install tests are not counted.
- Thresholds are measured on 18.0 aimshee only.
- Also the three deferred minors above.

## Prompt for the next agent
```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md and docs/handoff/2026-10-26-slower-tests-done.md.
The lower-priority runbot features are settled (slower tests built; upgrade testing and semgrep dropped). Next: what
the user asks, or the deferred minors in docs/backlog.md. Propose a short design and wait for my answer before
writing a plan with superpowers:writing-plans.
```
