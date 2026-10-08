# Handoff — 2026-10-08: model-change classification shipped, phase 7 (CLI experience) planned

## State
- **Shipped and pushed (`main`):** classification of model changes (rule b only for overrides and
  ORM-level changes, own additions "additive", rule f: base's every-model checks and
  `TestResConfigExecute` for settings) plus six fixes from its final review. Step 0 replay still
  5/5; 52 merged PRs select 5% (aimshee) and 14% (sharjah) fewer classes. Real-Odoo suite: 214
  passed. Measurements: `docs/measurements/selection-classify.md`.
- **Phase 7 added to the parent spec** ("Delivery phases" item 7, pushed) and **designed**:
  `docs/superpowers/specs/2026-10-08-odoo-ci-cli-experience-design.md`.
- **Two plans, not executed yet:**
  - 7a, using it: `docs/superpowers/plans/2026-10-08-odoo-ci-phase7a-cli-using-it.md` (10 tasks):
    `ui.py` views, `follow.py` (`run` follows live in a terminal, `watch`), the `queue` field,
    errors with `fix:` hints, a stale-daemon warning, `-h`, examples, completion.
  - 7b, setting it up: `docs/superpowers/plans/2026-10-08-odoo-ci-phase7b-cli-setting-up.md`
    (7 tasks): guarded entry point (sqlite3), `doctor`, guided `config init`, `docs/guide.md`,
    a one-screen README. 7b depends on 7a.
- **Git:** the phase 7 spec, both plans and this handoff are committed on `main` but **not pushed**;
  push only when the user asks.
- **Not reviewed by the user yet:** the user asked for the plans and this handoff directly, without
  a separate spec review. The first thing to do is to give them both plan paths and ask whether
  the plans capture what they want; their emphasis: what each view *says* (useful information,
  verdict first, yours vs not yours, next command), more than how it looks.

## Next: execute 7a, then 7b
- Recommended executor: **native** (`superpowers:executing-plans`): the plans carry the full code
  and every later task consumes earlier ones (`ui` → `follow` → CLI). One fresh whole-branch review
  at the end of each plan; ask the user before spawning the reviewer.
- 7a Task 10 and 7b Task 7 are manual checks in a real terminal: CliRunner and the sandbox's
  shell are not TTYs, so the live view is only seen in the user's terminal panel or under
  `script -qc "<cmd>" /dev/null`.
- After 7b the console script changes (`odoo_ci.entry:main`): the user must reinstall their tool
  (`uv tool install --reinstall --managed-python --python 3.12 /home/odoo/Dev/odoo-ci`) and run
  `odoo-ci daemon stop`.

## Selection follow-ups (backlog, measured, not planned)
- A narrowed view rule (a model touched only by views keeps only the classes that open a `Form` or
  are browser tests) saves 10% (aimshee) / 4% (sharjah) of selected classes: one PR (aimshee #5)
  drops 241 → 111. Worth a task next to the whitespace "class header" fix, not a plan of its own.
- `base:TestReports` (renders every report, client ones too) is never selected; the classification
  minors from the final review are listed in `docs/backlog.md`.

## Useful artifacts (scratch, not in git)
| Path | What |
|---|---|
| `~/Dev/odoo-ci-phase3/config.toml` | a working config (parity data dir, runbot-pinned sources) for manual checks via `ODOOCI_CONFIG` |
| `~/Dev/odoo-ci-phase3/repos/{psae-aimshee,sharjah,sharjah-batch,alan}` | scratch clones (PR heads as `refs/pr/*` in aimshee and sharjah-batch); never use `~/Dev/custom` |
| `~/Dev/odoo-ci-phase3/{classify,fix}-{aimshee,sharjah}.tsv` | per-PR selection before/after classification and after the review fixes |
| `~/Dev/odoo-ci-testdata` | `ODOOCI_TEST_DATA` for the real-Odoo tests |

## Lessons
- GitHub (`gh`, `git fetch`/`push` to GitHub) is blocked inside the sandbox: run those with the
  sandbox off. A sandboxed odoo-ci daemon is unreachable from other sandboxed commands (separate
  network namespace): run daemon + CLI with the sandbox off for manual checks.
- Real-Odoo tests take ~17 min: start them with `run_in_background` and wait with an until-loop or
  a monitor; never run a timed measurement while they run.
- The executing-plans `task-done` script stops silently if the test command prints nothing.
- Inside the sandbox, `git status` shows `/dev/null` placeholders (`.bashrc`, `.gitconfig`, …) in the
  repo: never stage them; stage files explicitly.
- `cd` into another repo in a shell command moves the session's working directory there: use
  absolute paths (`cd /home/odoo/Dev/odoo-ci && …`) and never write in `~/odoo-dev` checkouts.

## Prompt for the next agent

```text
Execute phase 7 of odoo-ci in this repo (/home/odoo/Dev/odoo-ci): first plan 7a, then plan 7b.

Read first, in this order:
1. CLAUDE.md
2. docs/handoff/2026-10-08-phase7-start.md (this handoff: state, lessons, artifacts)
3. docs/superpowers/specs/2026-10-08-odoo-ci-cli-experience-design.md (the phase 7 design)
4. docs/superpowers/plans/2026-10-08-odoo-ci-phase7a-cli-using-it.md (10 tasks)
5. docs/superpowers/plans/2026-10-08-odoo-ci-phase7b-cli-setting-up.md (7 tasks; depends on 7a)

Before starting: confirm with me that the plans capture what I want (I care most about what each
view says: verdict first, yours vs not yours, next command), unless I already did in this chat.

Use superpowers:executing-plans (native execution): TDD for every step, one commit per task, a
ledger, a ruling recorded for any deviation. Work on a feature branch per plan (not main), merge
each when its review is done and I agree.

Constraints:
- never modify ~/odoo-dev checkouts or ~/Dev/custom client repos; never touch my
  ~/.config/odoo-ci config: manual checks use ODOOCI_CONFIG=~/Dev/odoo-ci-phase3/config.toml or a
  scratch copy, and scratch clones under ~/Dev/odoo-ci-phase3/repos;
- run the real-Odoo tests with the env vars in CLAUDE.md, in the background
  (run_in_background + an until-loop; ~17 min);
- the live views need a real terminal: CliRunner and the sandbox shell are not TTYs (use my
  terminal panel or `script -qc "<cmd>" /dev/null` with the sandbox off);
- push only if I ask.

At the end of each plan:
- the final whole-branch review: ask me before spawning a reviewer; if I don't want one,
  self-review and say so;
- report: what each view now prints for a real run (paste the human output of run/watch, status,
  failures, failure, explain, doctor), every ruling you made, deferred minors, and anything a
  newcomer following docs/guide.md would trip on.
- After 7b, remind me to reinstall the tool (the console script changes) and stop the daemon.
```
