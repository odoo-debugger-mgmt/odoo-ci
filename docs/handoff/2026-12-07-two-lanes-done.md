# Handoff: two lanes built (2026-12-07)

The daemon now runs two lanes at the same time, a foreground and a background one, with one run each,
as designed in `docs/superpowers/specs/2026-11-11-two-lanes-design.md`. The plan is
`docs/superpowers/plans/2026-12-07-two-lanes.md` (12 tasks, all ticked). It was built on branch
`worktree-agent-ac7ef7c66f244ae95` from 4a555dd. Nothing is pushed.

## What changed, per design section
- **Lane model.** `lanes.Lane` holds a lane's workers, port base, priority, timeout factor and two hooks
  (`hold`, `contended`). `make_lanes(cfg)` builds both lanes. `Executor` runs one thread per lane and has no
  preemption: `_preempted`, the requeue, `store.has_queued_interactive` and `store.last_interactive_activity`
  are gone. `store.next_queued(lane)` puts foreground basechecks first, then orders by id. `lane_of(run)`
  sends a run with `args.background` to the background lane and every other run to the foreground lane. The
  runner takes `execute(run_id, cancel, lane)` and uses the lane's values in place of `cfg.workers` and
  `http_port_base`.
- **Manual baseline.** It runs in the foreground with all workers and ignores the gates. `POST /runs` takes
  `on_running`:
  - `keep` (the default, and what an older CLI gets): no run is created; the reply is
    `{"run_id": <running>, "kept": <running>}`.
  - `replace`: the running background baseline is cancelled through `Executor.replace` and gets the warning
    `replaced by run N (odoo-ci baseline run)`; it is not queued again.

  On the CLI side, `odoo-ci baseline run` takes `--replace`, `--keep` and `--follow`. Without a flag it asks
  in a terminal (`r replace / k keep [k]`), showing progress and `about N min left` (estimated from the
  previous baseline's result count). Without a terminal, or with `--json`, it keeps and prints the
  `--replace` hint (`"next"`).
- **Resource controls.**
  - Background processes get `background_workers` workers (default 2, clamped to `workers`). Every
    background Odoo process starts as `nice -n 19 ionice -c3` (no `ionice` when it is missing; `doctor`
    warns), and bootstrap writes `oom_score_adj` 1000. The same priority covers the background lane's
    exports (`git archive`) and the fetcher's.
  - Background processes get `run_timeout × 4`.
  - Memory: `memory.MemoryGuard` has a start gate (6 GB), checked before a background run and before each of
    its Odoo processes (`held: "memory"`). A watchdog cancels the run after 30 s below 2 GB, with the error
    `stopped: memory low (X GB available; needs Y GB)`.
  - The browser retry of a background run waits up to 30 min for an idle foreground lane
    (`held: "foreground_busy"`). A contended background run, one that ran beside a foreground run at any
    time, retries every browser failure: no `MAX_RETRIED` cap.
- **Shared resources.**
  1. Ports come from fixed, disjoint ranges: foreground `http_port_base … +workers+1`, background from
     `+workers+2`.
  2. Templates are built once per key. If a foreground run needs a key the background lane is building, it
     takes the build over: the niced build yields (`BuildYielded`), the key is reserved for the foreground
     run, and the background run waits, then reuses the result. A taker cancelled while it waits frees the
     key.
  3. Pins: a run pins its snapshot and tree exports until it ends, and its template database until the
     prepare clone (`RunPins`, released in `Runner.execute`'s `finally`). Both GCs skip pinned items. A
     stale export whose folder is pinned is re-exported to `<dest>-2` (`-3`, …).
  4. `cancel`, `stop` (both lanes, one 30 s deadline), `running` (the foreground run, else the background
     one) and `running_all` cover both lanes. `queue_info` counts per lane.
  5. The fetcher exports at low priority.
  6. `stop_when_idle` holds both lanes and waits for both runs and the fetch.
  7. `Scheduler.after_run` is serialised, and `load_index` writes through `<file>.<pid>.<tid>.tmp`.
- **CLI / JSON** (`docs/cli-json.md`, every new field marked "since 2026-12-07"):
  - Runs have `lane` and `held`; `queue` is per lane and adds `lane` and `held`.
  - `/health` adds `lanes` and `memory`; `/shutdown` adds `running_runs`.
  - `daemon status` shows both lanes. `daemon stop` and `daemon restart` name every running run (`runs 183
    and 182`). A reply without the new fields keeps the old text.
  - The `status` list marks background runs `bg` and says why a held one waits (`ui.held_text`, all four
    reasons). `baseline status` shows the pending run's lane and reason.
  - The hook reads the pending baseline's `held`.
  - The dashboard has a lane column, and its result column shows `waiting: <held>` for a held run.
- **Config.** New keys `background_workers`, `background_min_available_gb` and
  `background_stop_available_gb`, with validation (stop must be below the start gate).
  `background_gate(cfg, now, last_active)` says which gate is closed. The idle gate now counts from
  `store.foreground_last_active`. `config init` writes `# background_workers = 2`.
- **Docs.** `docs/guide.md` gained a "Two lanes" section, the baseline choice and the config keys.
  `skill/odoo-ci/SKILL.md` now covers `held`, `kept` and `--replace`. The backlog entry is marked done, with
  what is left. The two-lanes spec status line records the deviations, and the 2026-10-02 spec §7 and §9
  point to it.

## My calls (the design left them open, or the code needed them)
- `queue_info` tests were rewritten to the per-lane meaning (spec Q5). `next_queued` kept a single-queue mode
  while the tasks went in; Task 8 removed it.
- `priority.py` holds `low_priority_prefix` and `OOM_SCORE_ADJ`. In `worker.py` they would have created an
  import cycle (worker → odoo_cmd → sources → gitutil).
- The take-over protocol: yield, then reserve the key for the taker, then the background run waits. It is
  described above.
- Holds are `Lane.hold(run_id, cancel, step)` callbacks with two steps: `process`, then `retry` for the
  browser retry. `contended` means the foreground lane had a run at any time while the background run ran.
- "Foreground lane idle", as the retry hold uses it, means nothing running and nothing queued in the
  foreground.
- GB means GiB (`MemAvailable` / 1024², as `free -g` shows it).
- `/health` `lanes.background.held` is the executor's value: it covers a running run held before a step.
  `on_running` is not stored in the run's args.
- `--follow` behaves as `--wait` (it follows live in a terminal), after printing the kept or queued line.
- `held_text` reads the gate hours from the CLI's own config. The memory reading and the foreground
  activity come from `/health`.
- `daemon status` shows a held background lane as `waiting for <held>`.
- `config.background_allowed` is removed; nothing used it any more.
- The template gc calls the source gc outside its guard. The source gc waits for an export in progress, and
  a niced export must not block the other lane's `ensure()`. This came from the final self-review.

## Deviations from the design (also in its status line)
- The memory floor is sampled for the whole background run, not only "in its tests". A template build or a
  prepare is an Odoo process as large as a shard, and the floor is there to stop before the OOM killer.
- The Q1 measurement was not run (the machine was shared). It is `scripts/measure_two_lanes.py`, for the
  user to run.

## Test evidence
- Unit + PostgreSQL suite: 1030 passed, 37 skipped (`uv run --extra dev python -m pytest -q`). Ruff has no
  new findings on the touched files versus 4a555dd. The repo's ruff selects a wide rule set, and those files
  had findings before.
- Real Odoo 18.0: `tests/test_lanes_odoo.py::test_a_foreground_and_a_background_run_at_the_same_time`
  passed in 5 min 12 s (`ODOOCI_TEST_DATA=~/Dev/other/odoo-ci-testdata-lanes`). It ran a foreground `module`
  run and a background `baseline` through one `Runner`, and observed:
  - both runs ended `failed` (the fixture fails on purpose) with no `error`;
  - one template row, built once: the background lane's niced build was taken over (cancelled), and the
    foreground built it at normal priority;
  - every Odoo port stayed inside its lane's range, and no result mentions `Address already in use`;
  - the background Odoo processes ran at nice 19 and the foreground ones at nice 0;
  - no pins were left afterwards.

  `task-done` ran it a second time.
- The executor's lane tests were repeated 5 times in a row without a failure. They use timing (0.05 s
  memory samples, 0.3 s grace).

## Deferred
- **The Q1 measurement.** For the user: `uv run python scripts/measure_two_lanes.py --repo <client repo>
  --phase alone`, then `--phase beside` with `background_workers = 2`, then again with 1, restarting the
  daemon in between (see its `--help`). The rows go to `docs/measurements/two-lanes.md`. If the foreground
  run is more than 15% slower beside a 2-worker baseline, change the default to 1. `--phase beside` queues
  its background baseline by writing to the daemon's store, as the scheduler would; there is no API for that.
- **`--db_maxconn` for background processes.** Only needed if the measurement's `pg_stat_activity` peak
  nears `max_connections`.
- **`odoo-ci status N` and `watch` of a single held run** say `queued`, not why it waits.
- **A narrow race:** a queued background baseline that the executor starts between the API's
  `running_background_baseline` check and `replace_background_baselines` is neither kept nor replaced, so
  that one baseline runs twice (once in each lane).
- **SourceManager exports are serialised** under one lock, as before. A niced background export can make a
  foreground run's `sources` phase wait for it (the spec accepted the serialisation).

## Not verified
- How much the foreground slows down beside a background baseline (Q1), how low `MemAvailable` drops and
  the `pg_stat_activity` peak: that needs the measurement on a real client repo.
- `ionice` only acts under the BFQ I/O scheduler. The test checked niceness, not I/O priority.
- The memory floor and the start gate against real memory pressure (unit tests inject readings).
- Real Odoo 16.0, 17.0 and 19.0: only 18.0 ran.
