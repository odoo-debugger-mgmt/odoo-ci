# Handoff — 2026-10-22: first-run shard weights, half-share split (roadmap row 9)

## State
- Branch `shard-weights` (on top of `selection-views`), merged to `main` with rows 10 and 13–14 and pushed after one
  combined real-Odoo run. Plan: `docs/superpowers/plans/2026-10-22-shard-weights.md`. Executor's calls (autonomous
  execution, 2026-10-22).
- **`index.TestClass.tests`:** test methods per class, inherited same-module ones included. `INDEX_VERSION` is 5;
  row 10 took 4.
- **`sharding.heuristic_weight(dir, entry)`:** without duration history, a module weighs
  `0.5 + Σ post_install tests × (10 if browser else 2)`. The text count is used when the index does not know the
  module.
- **`plan_shards`** splits a module heavier than half a worker's share (it used to be a full share) when per-test
  history exists. `runner._shards` passes the test index of the modules without history.
- **`store.module_durations` / `test_durations`** leave out the at_install part (`worker >= run.workers`): workers
  never run those tests.
- **Measured by the reviewer** on aimshee's first full run, simulated:
  - slowest of 5 workers: 2768 s with the old weights, 3309 s with post_install counts only, 2282 s with the
    browser weight;
  - full runs with history: 1343 s → 1240 s (the ideal);
  - a stock-heavy subset: 314 s → 255 s.

  The browser factor comes from one project: check it against another full run.
- **Final review** (fresh reviewer, Opus 5.5): 0 Critical, 2 Important (both fixed: the browser weight, and history
  without the at_install part), 5 Minor.
- **Deferred minors:**
  - the first full run indexes every module without history before its workers (27 s cold, then cached per
    snapshot);
  - non-full modes parse client modules twice;
  - inherited test counts are approximate;
  - no unit test of the `_shards` wiring;
  - `_leaves` makes leaves of `setUpClass` rows.
