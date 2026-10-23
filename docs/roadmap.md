# Roadmap — what is left (as of 2026-10-22, after row 3)

Planning unit: one **session** = one agent session through design → plan → execution → final
review, like the venv check (2026-10-20/21). Dates assume about one session per working day and are
targets, not commitments. Each item points to its source: `docs/backlog.md` (section), the runbot
comparison `docs/measurements/runbot-coverage.md` (gap N) or the design spec's "Delivery phases".

Order rule: first close the holes where odoo-ci says **green while psxrunbot says red**, because
those break the tool's promise. Then full-run fidelity, then speed, then the planned phases.

## Timeline

| # | Target | Item | Size | Source | Needs from the user |
|---|--------|------|------|--------|---------------------|
| **M1** | | **Close the green-here, red-on-runbot holes** | | | |
| 1 ✓ | Wed 10-21 | Untracked/ignored files in module folders, unpushed commits (done: `uncommitted.py`, `--committed`) | S | gap 1; backlog "Runbot parity" | — |
| 2 ✓ | Wed 10-21 | Refresh the excluded-tests list + venv minors (done: 16.0–19.0 from builds of 2026-10-21; found psxrunbot's new build layout — install_all, a separate JS-suite build, pre-commit: `docs/measurements/runbot-builds-2026-10-21.md`) | S | gap 4; backlog "From the runbot source"; handoff 2026-10-21 | — |
| 3 ✓ | Thu 10-22 | "Baseline, different error": match failures on message fingerprint too (done: label `changed`, `base_message`; replay on the user's store: 38 of 91 `baseline` test failures become `changed`) | S | gap 5; backlog "Labels and baselines" | — |
| 4 ✓ | Tue 10-27 | Check template builds for stray tracebacks/warnings; document "no network on runbot" (done 10-22: `install_warnings`, guide) | S | gap 9; backlog "Errors and warnings" | — |
| **M2** | | **Full-run fidelity** | | | |
| 5–6 ✓ | Wed 10-28 → Thu 10-29 | `--full` builds its post_install DB from a template of the head tree (fresh install, as runbot; done 10-22: `ensure_head`, cached per tree) | M | gap 3; backlog "Runbot parity" | accept the extra template build time per `--full` |
| 7 ✓ | Fri 10-30 | Parity check: one `--full` run vs one real psxrunbot build of the same commit (done 10-23: aimshee build 807573, same 5626 tests in the same parts, no difference but sandbox artifacts; `docs/measurements/parity-aimshee-2026-10-23.md`) | S | spec "Assumptions" | — |
| — | Mon 11-02 | **Minors sweep 1** ✓ (10-22: warnings-only run text, warning occurrences in `results`, `daemon stop` without the stale warning, install traceback = last ERROR, baseline retry backoff 6 h, replay_prs scratch guard, guide fix) (at_install part, errors/warnings, CLI polish) | S | backlog | — |
| **M3** | | **Speed** | | | |
| 8 ✓ | Tue 11-03 | Reuse results for identical inputs (client tree hash + snapshot + specs) (done 10-22: `inputs_key`, `--no-reuse`) | M | backlog "From the runbot source" | — |
| 9 ✓ | Wed 11-04 | First-run shard weights (post_install tests only) + split threshold at half a share (done 10-22: `TestClass.tests`, `heuristic_weight(entry)`) | S | backlog "Sharding" | — |
| 10 ✓ | Thu 11-05 | Narrow rule (b) for views (−10% aimshee selected classes) + `base:TestReports` selection (done 10-22: `view_touched`, `forms`, `reports`) | S–M | backlog "Selection" | — |
| **M4** | | **Phase 5: invalidation and flaky tests** | | | |
| 11–12 ✓ | Fri 11-06 → Mon 11-09 | Invalidate templates/baselines when the Odoo snapshot moves (done 10-22: carry-over when the update misses the scope); `flaky` label and retry of failed tours on a fresh clone (also load-induced flakiness, gap 6) | M–L | spec phase 5; backlog "Labels and baselines" | retry policy (how many, which tests) |
| — | Tue 11-10 | **Minors sweep 2** (partly, 10-22: comment/blank lines in a class, ORM magic fields, imported field classes, the base model's methods) (selection classification gaps, docs) | S | backlog | — |
| **M5** | | **Phase 4: dashboard and pre-push hook** | | | |
| 13–14 ✓ | Wed 11-11 → Thu 11-12 | Pre-push hook (fast run, block on `new` failures) and a local dashboard of runs (done 10-22: `hook install/run`, `hook = warn|block`, `odoo-ci dashboard`) | M | spec phase 4 | what the dashboard is for; whether the hook blocks or warns |
| **M6** | | **Phase 6: traced impact map** | | | |
| 15 ✓ | Fri 11-13 | Measure the overhead of a coverage-traced baseline run (`COVERAGE_DYNAMIC_CONTEXT=test_function`) (done 10-22: tracer 0.91x, coverage 1.69x → go, `docs/measurements/tracing-overhead.md`) | S | spec phase 6; backlog "Selection" | — |
| 16–19 ✓ | Mon 11-16 → Thu 11-19 | Impact map from coverage contexts → hybrid selection (traced + static rules), replay measurement (done 10-22: tracer, impact table, union rule (t); replay +1.4% classes, `docs/measurements/traced-selection-replay.md`) | L | spec phase 6 | go/no-go after session 15's numbers |

Running total: about 19 sessions, mid-November for M1–M5 and late November for M6.

## Decisions taken on 2026-10-22 (user: "finish everything", autonomous)
- `--full` always builds its post_install DB from a fresh install of the head tree (rows 5–6).
- Retries (rows 11–12): failed tours/JS suites (HttpCase) rerun once on a fresh clone; pass on retry → `flaky`.
- Pre-push hook (rows 13–14): whether it blocks or warns is a user setting.
- After each item: merge to `main` and push. Executor's calls are listed in each handoff.
- Executor's calls: the dashboard is for browsing run history and failures; go/no-go after row 15 is decided
  from its numbers.

## Not scheduled (decide later)
- psxrunbot configuration for client submodules (backlog "Submodules"): needs the psxrunbot owners.
- Lint and static checks (gap 13): psxrunbot runs pre-commit when a repo has a config; no local client repo has one (backlog).
- psxrunbot's own image package list and `.odoorc` defaults (gaps 2, 15): need a psxrunbot build log.
- Timeouts, log size limit, duplicate module names (gaps 10–12): low importance.

## How to use this file
- Before each session, the newest file in `docs/handoff/` names the next item and has its brief.
- After each session, tick the row (or move it) here, and add new findings to `docs/backlog.md`.
