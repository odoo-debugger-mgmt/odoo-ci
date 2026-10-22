# Handoff — 2026-10-22: the roadmap, done in one day (rows 3–19, but row 7)

The user asked on 2026-10-22 to "finish everything" autonomously, push after each item and make the calls.
Their own decisions are listed in `docs/roadmap.md` ("Decisions taken on 2026-10-22"); every other call is in the
handoff of its row and in its plan's "Design decisions".

## What is on `main` (pushed)
| row | what | handoff |
|---|---|---|
| 3 | `changed` label: same test fails on base with another error | `2026-10-22-baseline-changed-done.md` |
| 4 | template build checks; "no network on runbot" | `2026-10-22-template-build-checks-done.md` |
| 5–6 | `--full` from a fresh install of the head tree | `2026-10-22-full-head-template-done.md` |
| 8 | reuse results for identical inputs | `2026-10-22-reuse-carry-flaky-done.md` |
| 9 | first-run shard weights, half-share split | `2026-10-22-shard-weights-done.md` |
| 10 | narrow view rule, `base:TestReports` | `2026-10-22-selection-views-reports-done.md` |
| 11–12 | carry-over across Odoo updates; flaky browser tests | `2026-10-22-reuse-carry-flaky-done.md` |
| 13–14 | pre-push hook (warn/block setting), dashboard | `2026-10-22-hook-dashboard-done.md` |
| 15–19 | tracing overhead (go), tracer, impact map, union rule, replay | this file |
| minors 1–3 | about 30 backlog items | this file, `docs/backlog.md` |

## Rows 15–19 (this branch)
- **Row 15, measured** (`docs/measurements/tracing-overhead.md`, aimshee client modules + sale + stock, 255 tests):
  - plain 244.6 s; odoo-ci tracer 223.1 s (0.91×, noise); `coverage run` with test contexts 413.7 s (1.69×);
  - go/no-go threshold 1.5×, set before measuring: **go**, with the odoo-ci tracer, not coverage.
- **Row 16, tracer:** `bootstrap.Tracer`.
  - `sys.monitoring` PY_START, DISABLE per code object, re-armed at each test start and after each test (so
    setUpClass hits count);
  - realpath roots;
  - per-test `trace` events with `ODOOCI_TRACE_ROOTS`.
- **Row 17, impact table:**
  - an `impact` table (unique rows, pruned to the latest traced baseline of a project);
  - baselines run traced when `[general] trace = true`, now the default.
- **Row 18, union rule:**
  - `ChangeSet.functions` (changed methods as `Class.method`, path from the module's parent);
  - selector rule (t) adds the classes whose tests ran a changed method, as a **union** with the static rules,
    which is what spec §5 says. The plan first said "replace"; the final review showed that dropped tests;
  - `explain` group "classes that ran a changed method".
- **Row 19, replay** (`docs/measurements/traced-selection-replay.md`), with the partial map of row 15:
  - 1841 → 1867 classes over 20 aimshee PRs (+1.4%);
  - the map selected classes in 12 PRs and added classes static rules miss in 6. Recall against real failures is
    not measured; re-measure on a full traced baseline.
- **Final review** (fresh reviewer, Opus 5.5): 2 Critical, both fixed. One was setUpClass hits being lost; the
  other was rule (t) replacing rules (b)/(c) and dropping ACL, record-rule and view changes. Union per the spec
  fixed the latter, and with it Important I1 and I3. I4 (realpath) and I5 (growth) are fixed; I2 (load-time
  hits) is deferred, since it only over-selects now.

## Minors sweep 3 (merged here)
- **Hook:** wording without refs; tag pushes skipped by the remote ref; `install` says the mode in effect and
  reports invalid settings after installing; `hook_timeout` validated (floats yes, booleans no).
- **Dashboard:** runs of a deleted root; unknown labels shown; polling resumes after an error.
- **Reuse:** no fast-run selection copied onto other modes; `code_key` at daemon start; a unit test of `_reuse`.
- **Misc:** `tree_key` skips hidden and editor files; the install result's traceback; "baseline" wording.

## Not done
- **Row 7, parity check** (one `--full` vs one real psxrunbot build of the same commit). It needs a psxrunbot
  build of a repo that is on this machine. psxrunbot pages are behind Cloudflare, so I could not find one. The
  build logs I could reach (psrunbot12, build 806968) are for `psae-advanced-services-and-maintenance` and name no
  commit. Needs from the user: a psxrunbot build URL, or a log folder, for one of the repos in
  `~/Dev/custom/<v>/`.
- **Backlog:** `docs/backlog.md` "Deferred from the 2026-10-22 reviews" lists every minor the final reviews
  raised and that was not fixed; the older sections are unchanged.
- **"Base branch red on current Odoo" label** (spec §10): not built.

## Lessons
- Run each real-Odoo suite alone. Two at once collide on `odooci_run_N` names: run ids restart per test store.
- A process started with `&` in a sandboxed Bash call dies when that call returns: use `run_in_background`.
- Several branches merged into one integration branch save a 25-minute real suite per row. Keep per-branch unit
  suites and reviews.
- Reviewers found a real problem in every row. The pattern that helped most: a fresh reviewer per branch,
  findings re-graded by effect, and each fix proven by a test that failed first.
- Time on this machine: a real-Odoo suite takes 25–28 min now (546–578 tests).

## Prompt for the next agent
```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md and docs/handoff/2026-10-22-roadmap-done.md.
The roadmap is done but row 7 (parity check: needs a psxrunbot build URL from the user). Next: ask the user for
that URL, or pick items from docs/backlog.md ("Deferred from the 2026-10-22 reviews" first). Propose a short
design and wait for my answer before writing a plan with superpowers:writing-plans.
```
