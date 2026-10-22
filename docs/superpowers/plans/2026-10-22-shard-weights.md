# First-Run Shard Weights and Split Threshold — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** better balanced workers.
- Without duration history, a module's weight counts only the post_install test methods, which are what workers run.
  Today it counts every `def test_`, at_install ones included: in the first parity run, `base` got a worker to
  itself.
- A module heavier than **half** a worker's share is split by class when per-test history exists. Today the split
  only happens above a full share, which is knife-edge: `web` at 1381 s against a 1387 s share was not split.

**Architecture:**
- `index.TestClass` gains `tests: int`, the number of `test_*` methods, including inherited ones resolved in the same
  module. `INDEX_VERSION` goes to 3 (caches rebuild).
- `sharding.plan_shards` takes an optional `test_index: Mapping[str, ModuleIndex]`. A module without history weighs
  `0.5 + 2.0 * <its post_install test methods>` when the index knows it, and the text heuristic otherwise.
- The split condition becomes `weight > target / 2`.
- `runner._shards` passes the test index of the modules that have no history (`load_index`, cached per snapshot).

**Tech Stack:** Python 3.12 (`ast`), pytest, `uv`.

**Spec:** roadmap row 9; `docs/backlog.md` "Sharding". The design calls are the executor's (autonomous execution,
2026-10-22).

## Global Constraints
- Static analysis never imports Odoo.
- TDD; commit per task (`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`); stage files explicitly.

## Review Focus
1. A module with only at_install tests, without history, weighs 0.5, not its test count. Covered by
   `test_first_run_weight_counts_post_install_tests_only`.
2. A module at 0.6 of a share, with per-test history, is split; one at 0.4 is not. Covered by
   `test_plan_shards_splits_above_half_a_share`.
3. An old index cache (v2) is not loaded as v3: the cache directory name carries the version, so this holds by
   construction. Covered by asserting `index_cache_dir(...).name.endswith("-v3")`.

---

### Task 1: Test counts in the index
**Files:** `src/odoo_ci/index.py` (`TestClass.tests`, `INDEX_VERSION = 3`, the class resolver counts `test_*`
methods, inherited ones from the same module included). Test: `tests/test_index.py`.
- [ ] **Step 1:** failing test `test_test_classes_count_their_test_methods`. A module with:
  - a base class with 2 tests;
  - a subclass adding 1;
  - a helper method that is not a test.

  The subclass counts 3 and the base counts 2. Also assert `index_cache_dir(...).name.endswith("-v3")`.
- [ ] **Step 2:** run it. Expected: FAIL (no field `tests`).
- [ ] **Step 3:** implement. Read how `_test_classes` resolves bases (`resolved`), and add a count the same way.
- [ ] **Step 4:** unit suite green. **Step 5:** commit "index: test method count per class".

### Task 2: Post_install weights and the half-share split
**Files:** `src/odoo_ci/sharding.py`, `src/odoo_ci/runner.py` (`_shards`). Test: `tests/test_sharding.py`.

**Interfaces:**
- Produces:
  - `plan_shards(specs, workers, history, index, tests=None, test_index=None)`;
  - `heuristic_weight(module_dir: Path, entry: ModuleIndex | None = None) -> float`.
- [ ] **Step 1: failing tests.**
  - `test_first_run_weight_counts_post_install_tests_only`: with an entry holding a post_install class (3 tests)
    and an at_install class (10 tests), the weight is `0.5 + 2.0 * 3`; without an entry, the text heuristic.
  - `test_plan_shards_splits_above_half_a_share`: two workers and per-test history.
    - Module `a` has 0.6 of the total weight and 3 classes; `b` and `c` share the rest.
    - `a` is split into class specs.
    - With `a` at 0.4, it is not split.
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3:** implement; `runner._shards` loads the test index for the modules of `specs` that have no history
  (`self._test_index(...)`, which needs `project`, `snapshot`, `tree`: pass them through).
- [ ] **Step 4:** unit suite; real-Odoo suite (background). **Step 5:** commit "Shards: post_install weights on a first
  run; split modules above half a share".

### Task 3: Docs
- [ ] `backlog.md`: remove both Sharding items. `roadmap.md`: row 9 ✓. Final review, handoff
  `docs/handoff/2026-10-22-shard-weights-done.md`, merge, push.
