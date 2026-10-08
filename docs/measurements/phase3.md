# Phase 3 measurements: fast selection and baseline labels

Measured 2026-10-06/07 on the `phase3-selection-baseline` branch, same machine as Step 0
(12 cores / 30 GB). Every number below comes from output recorded while executing Task 9 of
`docs/superpowers/plans/2026-10-05-odoo-ci-phase3-selection-baseline.md`. Nothing else ran
during the timed runs.

## Index cost
- Worst case, every module of odoo + enterprise 18.0 indexed without cache (Task 2): **1338
  modules in 24.4 s**, 3181 test classes, of which 1896 are post_install + `standard`. No file
  failed to parse. (Sanity check: `grep` finds 3766 top-level classes in those `tests/`
  directories; the rest have no `test*` method.)
- A run indexes only its scope, once per source snapshot (standard modules are cached; client
  modules are re-indexed every run). Uncached scope indexing in the replay below: **6.1 s**
  (313 modules), **7.5 s** (471), **6.2 s** (547).

## Replay of the Step 0 PRs
`scripts/replay_selection.py` on scratch clones at each PR's head (aimshee: a local clone at
`8053638`; sharjah and alan: `gh repo clone` + `pull/N/head`), against today's odoo/enterprise
18.0 and 19.0 checkouts. The changed-file list of each replay equals the file list of the
Step 0 diff (`~/Dev/odoo-ci-step0/replay/*.diff`), checked with `git diff --name-only` against
the same merge base the script uses.

| PR | specs | classes | coverage | expected tests (Step 0) | hit? |
|---|---|---|---|---|---|
| aimshee#28 | 246 | 275/542 | 50.7% | `/base:TestInvisibleField` | HIT (rule d) |
| sharjah#115 | 44 | 33/699 | 4.7% | `/planning:TestUserAccess`, `/web:MobileWebSuite`, `/sharjah_employee_update` | HIT ×3 (rules b, e, a) |
| sharjah#116 | 99 | 138/778 | 17.7% | `/hr_appraisal:TestHrAppraisalRequestUi` | HIT (whole `/hr_appraisal`, see below; rule b also selects it) |
| alan#44 | — | — | — | install failure (`pdc_management` only in the unmounted submodule) | reproduced: `scope error … pdc_management … not available` |

**Hit rate: 5/5** PR-caused failures selected, the same as Step 0's paper replay with (a)–(e).
alan#44 fails before selection exactly as runbot did.

Where the selections come from (classes per reason, from the scripts' output):
- aimshee#28: `account.move` touched (rule b) **165**, `sale.order` 25, `res.company` 24,
  `account.move` high-impact (`_compute_*` override, rule c) 18, `res.config.settings` 5,
  `account.move.line` 4, `sale.order.line` 2, `/sale` whole as "newly in scope" (30 classes),
  `/base:TestInvisibleField` (rule d).
- sharjah#115: `hr.employee` (rule b) 19 classes, 12 client modules depending on a changed
  module, 6 changed modules, 5 browser classes (rule e: the PR changes SCSS), rule (d).
- sharjah#116: `res.company` (rule b) **85**, `res.config.settings` 8, four "newly in scope"
  whole modules (`hr`, `hr_appraisal`, `mail`, `sharjah_hr_appraisal`: 44 classes), rule (d).

## Real loop (aimshee#28)
Scratch clone `~/Dev/odoo-ci-smoke/psae-aimshee` at `8053638` (as in Phase 2's parity check),
18.0 sources pinned to runbot's commits (`2bce6a999c4e` / `cbe7b36fe9d`), `venv-18.0` (now with
runbot's test packages), 5 workers, the parity data dir (so the template built in Phase 2 was
reused). Config: `~/Dev/odoo-ci-phase3/config.toml` with `fetch_interval_hours = 1000`, so the
daemon did not fetch (and queue a baseline) at start-up: the loop had to start with the fast
run. The daemon and CLI ran outside the sandbox (a sandboxed daemon's port is not reachable
from another sandboxed command).

| run | mode | wall | result |
|---|---|---|---|
| 5 | fast (`odoo-ci run --wait`) | **20.7 min** (1240 s) | `failed`: 2177 pass, 64 fail, 17 error, 13 skip; 247 specs, 276/544 classes (51%) |
| 6 | basecheck (queued by the scheduler) | **70 s** | reran run 5's 81 failures on the base export: 80 still fail, 1 passes |
| 7 | baseline (queued by the scheduler) | preempted after 29 s | `cancelled`, warning `preempted by an interactive run; requeued as run 9` |
| 8 | tags (interactive, started during run 7) | **24.8 s** wall from the CLI, waited 2.8 s in the queue | `passed` |
| 9 | baseline (requeued run 7) | **47.5 min** (2852 s) | `failed`: 5458 pass, 69 fail, 31 error, 49 skip (100 failing results) |

- **Labels of run 5 after the basecheck: 1 new, 80 baseline.** The only `new` failure is
  `log:odoo.addons.base.tests.test_views (during TestInvisibleField.test_uncommented_invisible_field)`:
  the PR's `invisible="1"` field, the one failure Step 0 attributed to the PR. Every other
  failure the fast run hit also fails on `staging`.
- All 81 failing results of run 5 are among the 102 failing results of Phase 2's full parity
  run 2 on the same inputs.
- `odoo-ci status 5` printed `failures: 1 new, 80 baseline (not yours)` and
  `next: odoo-ci failures 5 --label new`.
- Preemption: run 8 was created while baseline run 7 was in its tests phase; the executor
  cancelled run 7 (its databases were dropped), ran run 8 at once, then started run 9.

- **The baseline matches Phase 2's parity run** (run 2: full run of the PR head, same sources,
  which matched runbot's 91 post_install + 2 at_install failures exactly). Baseline run 9's 100
  failing results are run 2's 102, minus the PR's own `test_views` log error (the baseline
  tests `staging`, without the PR) and the two `TestConfigManager` failures that only happen
  inside the sandbox (run 2 ran sandboxed, this daemon did not), plus one:
  `base` `TestQWebBasic.test_render_barcode` (`cannot import desired renderPM backend
  rlPyCairo`). `venv-18.0` lacks `rl-renderPM`, which Step 0's overlay venv had.
- `odoo-ci baseline status` then printed `baseline: run 9 failed, 100 failing tests` for
  `origin/staging @ f9713f585cc3`.
- **The baseline took 47.5 min, against 29.6 min for run 2,** because of a sharding bug (finding 1):
  worker 4 ran 2353 s of tests while the four others ran 780–1000 s.

## Findings
1. **Bug: fast runs corrupt the duration history used for sharding.** Task 1 added `fast` to
   `store.HISTORY_MODES`, so `module_durations` takes a module's total from the latest fast
   run that ran *any* of its classes. After run 5, `web` weighed 2 s (run 2: 1715 s) and
   `base` 12 s (223 s). The sharder packed `web`'s JS suites together with `mail`, `purchase`
   and others on one worker, and baseline run 9 took 47.5 min instead of about 30. To fix:
   only runs that run whole modules (`full`, `baseline`, `changed`, `module`) may feed module
   durations. **Fixed on this branch after the final review** (`fast` removed from
   `HISTORY_MODES`; `test_fast_runs_do_not_replace_the_duration_history`).
2. **Rule (b) still explodes on core accounting models, even at class level.** aimshee#28
   touches `account.move` (a `_compute_*` method and fields), and 165 classes in modules
   that extend `account.move` mention it. The fast run selected 51% of the scope's classes and
   took 20.7 min against 29.6 min for Phase 2's full run (70%). The 60% threshold did not
   trigger. Follow-up: weigh classes by how they use the model (`create` / field access in the
   test body vs. a passing mention in setUp), or cap rule (b) per model and warn, before
   tracing (Phase 6) replaces the static rule. `res.company` (85 classes in sharjah#116) is the
   same problem.
3. **"Newly in scope" fires for dependencies that were already in scope.** `added_deps` holds
   every dependency added to a manifest (for a new module: all of them), and rule (a) runs each
   one whole, even when another client module already had it in scope: `/sale` (30 classes)
   for aimshee#28; `/mail` (38), `/hr` (5), `/hr_appraisal` (1) for sharjah#116. The spec's
   intent is "modules the change adds to the scope". Over-selection only (no miss); the fix is
   to pass the base scope to the selector and keep the deps outside it. sharjah#116's hit on
   `/hr_appraisal:TestHrAppraisalRequestUi` survives the fix: rule (b) selects it (the class
   names `hr.appraisal`, which the PR's new `hr_appraisal.py` extends).
4. **The real-Odoo test suite got slow after the venv fix.** With `websocket-client` in
   `venv-18.0`, every full-mode fixture run executes `web`'s JS suites (~30 min each). The
   test config now excludes `/web:WebSuite` and `/web:MobileWebSuite`; the whole suite with
   real Odoo takes 14.5 min (181 passed, none skipped).
5. The replay's class counts differ by 1–2 from the runner's (275/542 vs 276/544 for
   aimshee#28): the runner indexes the source exports pinned to runbot's commits, the script
   today's odoo/enterprise checkouts.
6. **`venv-18.0` still differs from runbot's image:** `rl-renderPM` is missing (one extra
   `base` failure in the baseline). Step 0's "venv requirements check beyond the three packages"
   item stands.
7. The run summary of a `basecheck` run prints `failures: N unlabelled`: basecheck results are
   never labelled (they are the reference), so the line is noise there.

## Wider replay (2026-10-08)
Every merged feature PR of psae-aimshee and psae-sharjah-government that is still reachable
(`gh pr list --state merged`; head = the PR head, base = merge base with the merge commit's
first parent; PRs whose merge commit is gone with its branch are skipped: 1 and 14). Script:
`~/Dev/odoo-ci-phase3/replay_many.py` (scratch), against today's odoo/enterprise 18.0.

| repo | PRs | median coverage | > 30% | > 20% | < 5% |
|---|---|---|---|---|---|
| aimshee | 20 | 4.2% | 8 | 8 | 10 |
| sharjah | 32 | 7.5% | 1 | 3 | 10 |

- **Rule (b) selects 87–88% of all selected classes** (aimshee 1867 of 2110, sharjah 1999 of
  2296); rule (c) 6–7%, rule (a) 3–5%.
- Most of it is not justified by the change. aimshee PR #6 adds a One2many field and a new
  helper method to `account.move` and a new helper to `res.partner`, overriding nothing, and
  rule (b) selects 263 classes (49.5%). Rule (b) treats any changed line inside a model class
  as "the model is touched", whatever the change.
- Rule (c) flags every changed `_compute*` method, stored or not (aimshee #21: a non-stored
  client compute on `res.partner` adds 38 classes).
- The added-dependency fix (`select_tests(base_scope=…)`) shrinks 10 of 52 PRs, by 80 classes in
  all: real but small.
- The replay found a crash, now fixed: a PR that modifies a binary file in a module (sharjah's
  fonts) made `analyse_changes` raise `UnicodeDecodeError`, so a fast run would have ended in
  `internal error`.

