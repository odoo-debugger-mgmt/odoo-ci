# Two lanes: foreground and background runs (design)

Status: approved, 2026-12-07; **built 2026-12-07** (plan `docs/superpowers/plans/2026-12-07-two-lanes.md`,
handoff `docs/handoff/2026-12-07-two-lanes-done.md`). Deviations, each the builder's call: the memory floor is
sampled during the whole background run, not only its tests (a template build or a prepare is an Odoo process
as large as a shard, and the floor is there to stop before the OOM killer); "GB" is GiB (`MemAvailable` / 1024²,
as `free` shows it); the measurement (Q1) is a script for the user, `scripts/measure_two_lanes.py`, not run yet.
After the review (same day): the start gate is checked once per step (the workers step as a whole, as Q2 sizes
it), not by each process on the same reading; a started run waits for memory at most 30 min, then stops.
Written from `docs/handoff/2026-11-11-two-lanes-brief.md`; the user then
answered the questions in the last section (answers recorded there and under *Decided by the user*).
Answers to the brief's seven open questions that the user did not change keep their reasoning below, now
marked **Confirmed**; Q4 was changed by the user. Every other decision is marked *(my call)*.

## Intent

A baseline is a background task the user can do without; an interactive run is what they are waiting for.
Today one executor thread runs one run at a time. When an interactive run is queued, it cancels a running
background baseline and queues it again, so the baseline restarts from zero. On 2026-11-11 that made
baselines look stuck (runs 168–186). This design gives the daemon two lanes that run at the same time:
**foreground** for the user's runs and **background** for the scheduler's baselines. The background
lane is kept small and low priority, so it slows the user's runs a little and never makes them wait.

## Decided by the user

- Baselines are a background task; interactive runs have priority.
- Two lanes, foreground and background, running at the same time.
- A small `background_workers` count (default 1–2).
- Background Odoo and Chrome processes run under `nice 19` / `ionice -c3`.
- Postgres backends cannot be niced, so the low worker count is the main lever.
- A memory guard on `MemAvailable`.
- No SIGSTOP pausing: tours and wall-clock timeouts fail after a resume and turn into false flaky labels.
- No more preempt-and-restart.
- `background_hours` / `background_idle_minutes` stay as optional gates on when a baseline *starts*.
- (2026-12-07) `background_workers = 2`; memory gates 6 GB to start, cancel below 2 GB for 30 s;
  `background_idle_minutes` counts from the foreground lane's last activity; `daemon restart --when-idle`
  waits for a running background baseline.
- (2026-12-07) A manual `odoo-ci baseline run` meeting a *running* background baseline of the same project
  lets the user choose: replace it now, or keep it and let it finish (see *A manual baseline*).
- Machine: 12 cores, 30 GB RAM. One 5-worker run already gives a load of 10.7–14.6, with 9 GB available.

## Goals

1. An interactive run never waits for a background run, and no background run is restarted because of an interactive one.
2. While a baseline runs alongside, a foreground run is at most about 15% slower (to be measured; see Q1).
3. The background lane never pushes the machine into swap or the OOM killer.
4. A queued or running background run always says why it waits or what it does (the "looks stuck" complaint).
5. The JSON contract only gains fields.

## Non-goals

- More than one run per lane. A short foreground run still waits behind a long one: run 210 (`tags`,
  0.4 min) waited 20 min behind full run 209. That is a separate topic (a "quick" lane, later).
- Changing workers while a run is in progress (dynamic shards that workers pull from a queue). Later.
- cgroups or systemd slices (`CPUWeight`, `IOWeight`). They would be a stronger lever but need
  systemd-run in the user's session. Later.
- Making Postgres itself lower priority.

## What the run history shows (runs 160–220, read-only)

- Baselines with 5 workers take 31–52 min of wall time and 112–172 worker-minutes of test time. Their
  at_install part takes 7–13 min. Estimated with an idle foreground: about 60–90 min with 2 workers,
  2–3 h with 1.
- Template builds take 50–80 s for base templates and 55–184 s for head (`--full`) templates on this
  user's projects, not 10–30 min as the brief says. A niced build under foreground load can take many
  times longer.
- `basecheck` runs take 0.6–2.4 min. Run 184 (a basecheck) waited 39 min behind full run 183.
- Since the user set `background_hours = "20:00-07:00"`, baselines start at 20:00 and run one after another.
- Measured on this machine: Postgres `max_connections = 100`. The NVMe disk uses the `none` I/O
  scheduler, so `ionice -c3` has no effect on it (it only acts under BFQ). `ulimit -e` is 0: a process
  cannot lower its nice value again once raised.

## Lane model

- **Two lanes, one run each.** *(my call)* `Executor` keeps its public API (`start`, `wake`, `cancel`,
  `running`, `stop`, `stop_when_idle`) and runs one thread per lane. Each lane has its own current run,
  worker count, HTTP port range and process priority. It passes these to `Runner.execute(run_id, cancel,
  lane)`, and the runner uses the lane's values in place of `cfg.workers` and `cfg.http_port_base`.
- **Which run goes where.** The background lane takes only the baselines the scheduler queued
  (`args.background`, today's `store.BACKGROUND_SQL`). Everything else goes to the foreground lane,
  including a manual `odoo-ci baseline run` and every `basecheck` (Q4). The lane is derived from the run's
  args, so it needs no new column. *(my call)*
- **Order within a lane.** Foreground: basechecks first (Q4), then by id. Background: by id.
  `store.next_queued(lane=...)` replaces the single queue.
- **No preemption** (Q6). `wake()` only wakes the lanes. The requeue code in `_loop`
  (`preempted by an interactive run; requeued as run N`) and `_preempted` are deleted. The runner keeps
  the warning text in `RUN_NOTES` for old runs.
- **Gates** (Q7) apply only to *starting* a background run: `background_hours`,
  `background_idle_minutes`, and the memory gate. A background run that has started is never stopped
  because a gate closes.
- **A manual baseline** runs in the foreground lane with all workers and ignores the gates. It cancels
  the project's *queued* background baselines, as today (`replace_background_baselines`); nothing is lost.
  When a background baseline of the project is already *running*, the user chooses (user's decision,
  2026-12-07; the mechanism is my call):
  - `--replace`: cancel it (warning `replaced by run N (odoo-ci baseline run)`, not queued again) and
    queue the foreground baseline now.
  - `--keep`: queue nothing; the running background baseline gives the labels. The command prints its id
    and progress, and `--follow` (if given) follows that run.
  - Neither flag, in a terminal: the CLI asks, showing the running baseline's id, progress and an estimate
    of what is left (`r` replace / `k` keep; Enter = keep). Neither flag without a terminal, or with
    `--json`: keep, and say so with the `--replace` hint (`--json`: `"kept": <run id>` and a `next` line).
    Keeping is the default because replacing throws away work.
  - The daemon decides nothing itself: `POST /runs` (mode `baseline`) gets `on_running: "replace" | "keep"`; without it
    (an older CLI) it keeps. The scheduler does not queue another baseline while a manual one is pending
    (`pending_baseline`).

## Resource controls

- **Workers.** `background_workers` (default 2, Q1), clamped to `workers`. It counts shards, like
  `workers`. A baseline also runs its at_install part as one more process, so at peak it runs
  `background_workers + 1` Odoo processes. *(my call: same meaning as `workers`)*
- **Process priority.** Every Odoo process of the background lane starts as `nice -n 19 ionice -c3 …`:
  template build, prepare, workers, at_install part, browser retry. Chrome is Odoo's child and inherits
  both. bootstrap.py (stdlib only) also writes `1000` to `/proc/self/oom_score_adj`, so if memory runs
  out the kernel kills background processes before foreground ones or Postgres. Unprivileged users may
  raise this value. *(my call: OOM score.)* When `ionice` is missing, the process runs without it and
  `doctor` warns. The guide says that ionice only helps under the BFQ I/O scheduler. *(my call)*
- **Exports for the background lane and the fetcher** (`git archive`, `cp --reflink`) run under the same
  `nice`/`ionice`. *(my call)*
- **Memory guard** (Q2). The background lane starts a run, and each of its Odoo processes, only when
  `MemAvailable` (from `/proc/meminfo`) is at least `background_min_available_gb` (default 6). Until then
  the run waits with `held: "memory"`, checked every 10 s. While a background run is in its tests, the
  lane samples memory every 5 s. If `MemAvailable` stays below `background_stop_available_gb` (default 2)
  for 30 s, the lane cancels the run with the error `stopped: memory low (1.6 GB available; needs 2 GB)`.
  It is not queued again at once. The scheduler queues it again at its next trigger (after a run, after
  the daily fetch), and the start gate holds it until memory is back. Mid-test pausing is never done.
- **Timeouts.** Background processes get `run_timeout × 4` as their per-process timeout. A niced shard
  may get almost no CPU for hours while foreground runs go on. *(my call)*
- **Tours under load.** A niced tour that gets little CPU can fail on its wall-clock timeout. Such a
  failure stored in a baseline would label the user's real failure of the same test `baseline` or
  `changed`. Two mitigations, both *(my call)*:
  - In a background run, the browser retry (`_retry_browser_failures`) starts only once the foreground
    lane is idle, waiting at most 30 min (`held: "foreground_busy"` meanwhile).
  - If the run's tests overlapped a foreground run, the `MAX_RETRIED` cap (10) does not apply: the shared
    cause is known (CPU), so it is not one to give up on.

  The measurement checks how many browser failures a contended baseline has compared with an idle one.

## Shared resources, and how each is made safe

1. **HTTP ports.** One run uses `workers + 2` consecutive ports. `base` is for prepare, `base + i` for
   worker i, `base + len(shards)` for the at_install part and `base + len(shards) + 1` for the retry
   (runner.py lines 810, 874, 941, 980). Fixed, disjoint ranges per lane: foreground
   `http_port_base … http_port_base + workers + 1`, background starting at `http_port_base + workers + 2`
   (`background_workers + 2` ports). Defaults: 18069–18075 and 18076–18079. No allocator is needed.
   Chrome's debugging port is 0 in Odoo 16–19 (the OS picks one), so it cannot collide. *(my call)*
2. **Template builds** (Q3). Today two runs that need the same key would both build it. Worse,
   `_install` first drops `odooci_tmp_<tag>_<key>` and the final database, which ends the other build's
   connections.
   - Add a per-key lock in `TemplateManager`, shared by `ensure` and `ensure_head`. A run that finds its
     key being built waits for the build, then rereads the row.
   - Builds of different keys may run at the same time, in either lane.
   - **Take-over:** when the foreground lane needs a key that the background lane is building, it stops
     that build (the build's own cancel event, not the run's). The background run raises an internal
     "build yielded" signal, not `RunCancelled`, waits for the key, then goes on with the foreground's
     template. The foreground builds at normal priority: a niced process cannot be un-niced.
3. **Garbage collection.** Today it only works because runs never overlap.
   - `TemplateManager.gc` may drop a template database between `ensure()` and `pg.clone()` of a run in
     the other lane.
   - `SourceManager.gc(keep)` deletes every export no template row names. That includes the snapshot or
     base tree a running run uses, for example while its template is still building.
   - `SourceManager._export` replaces a client tree export in place (`rmtree(dest)`) when a submodule was
     initialized since, even while another run's Odoo runs from it.

   Fix *(my call)*: running runs pin what they use (their template database until the prepare clone is
   done, their snapshot exports and tree export until the run ends). The pins are in memory, held by
   `TemplateManager` and `SourceManager`, and released in `Runner.execute`'s `finally`. Both GCs skip
   pinned items. A re-export whose destination is pinned is written to a new folder (`…@<sha12>-2`) and
   never replaces the old one.
4. **Cancel, stop, status with two runs.**
   - `cancel(run_id)` looks in both lanes, then in the queue.
   - `stop()` cancels both lanes and joins both threads within one shared 30 s deadline. The CLI's
     `wait_gone` allows one minute.
   - `running()` returns the foreground run, else the background run. A new `running_all()` returns both.
   - `store.queue_info` counts per lane (below).
   - `cli`/`ui` show both runs.
5. **Source exports and the fetch job.** The fetch job only runs `git fetch` (remote refs in the
   developer's checkouts). A run takes its snapshot once at start (`sources.current`), so a fetch in the
   middle of a run changes nothing for it. The lanes may run on different snapshots after a fetch; labels
   already go by snapshot (`find_reference`), so this needs no change. What changes: the fetcher's
   `sources.current()` export runs at low priority, and pins (item 3) protect exports in use. `_export`
   already serializes on `SourceManager._lock`.
6. **`daemon restart --when-idle`.** `stop_when_idle` holds *both* lanes: no new run starts in either.
   It calls `then()` once both lanes are idle and no fetch runs. A running baseline is waited for, not
   cancelled (question 5 for the user). The `/shutdown` reply keeps `running`, `when_idle`, `restart`,
   `fetching` and `pid` with their meanings. It adds `running_runs` (every run in progress). The CLI
   prints them all: `daemon restarts when runs 183 and 182 finish`.
7. **Smaller items.** *(my call)*
   - `Scheduler.after_run` gets one lock: two lanes can finish at once and label the same runs.
   - `index.load_index` writes through a unique temporary name (pid and thread), not `<module>.tmp`.
   - Store: the single SQLite connection with its RLock is enough.
   - Run databases are per run id; build databases are per key and covered by the lock.
   - Postgres connections: peak Odoo processes go from 7 to about 11. The measurement records the peak
     of `pg_stat_activity`. If it nears `max_connections`, background processes get `--db_maxconn 8`
     and `doctor` warns.

## CLI and JSON changes (all additions; `docs/cli-json.md` gets them with "since" dates)

- **Run:** `lane`: `"foreground"` | `"background"`. `held`: `null` | `"background_hours"` |
  `"background_idle_minutes"` | `"memory"` | `"foreground_busy"`. It is set while a background run
  waits for a gate (queued) or for memory or an idle foreground before one of its steps (running).
  Stored in a new `runs.held` column that the lanes write.
- **`queue`** (queued runs): `ahead` counts only queued runs of the *same lane* that start before it.
  `running` is the run in progress *in its lane*: still "the run it waits behind". It adds `lane` and `held`.
- **`GET /health`** (`daemon status --json`) adds:
  ```json
  "lanes": {"foreground": {"workers": 5, "running": 183, "queued": 1},
            "background": {"workers": 2, "running": 182, "queued": 2, "held": null}},
  "memory": {"available_gb": 8.9, "min_gb": 6, "stop_gb": 2}
  ```
- **`POST /shutdown`** adds `running_runs: [183, 182]`.
- **Human output:**
  - `daemon status`: `daemon running (pid 123, version …) · foreground: run 183 (tests), 1 queued · background: run 182 (tests, 2 workers), 2 queued`.
  - `status` list: background runs show `bg`. A held one shows why and when it may start, for example
    `waiting · background hours 20:00–07:00 (starts 20:00)`, `waiting · 30 min after your last run
    (~16:40)` or `waiting · memory: 4.1 GB available, needs 6 GB`.
  - `baseline status`: the pending baseline shows its lane and the same reason.
  - The dashboard adds a lane column.
  - The pre-push hook's `_baseline_held` reads the pending baseline's `held` instead of recomputing the
    gates.
- **Removed behaviour:** no more `preempted by an interactive run; requeued as run N` warnings.

## Config keys (`[general]`)

| key | default | meaning |
|---|---|---|
| `workers` | `min(cores/2, 5)` | unchanged: foreground lane shards |
| `background_workers` | `2` (Q1) | background lane shards; an integer ≥ 1, clamped to `workers` |
| `background_min_available_gb` | `6` (Q2) | start gate: the background lane starts a run or a process only with this much `MemAvailable` |
| `background_stop_available_gb` | `2` (Q2) | below this for 30 s, the running background run is cancelled; must be < the start gate |
| `background_hours` | unset | unchanged syntax; start-only gate (Q7) |
| `background_idle_minutes` | `0` | start-only gate; now means "the foreground lane has had nothing queued or running for N minutes" (Q7) |
| `background_baselines` | `true` | unchanged |
| `http_port_base` | `18069` | unchanged; the background range follows the foreground one |

Nice 19 and `ionice -c3` are fixed, with no config key. *(my call: the user chose these values.)*
`config init` writes `# background_workers = 2` under `# workers = 5`.

## Migration from today's behaviour

- No data migration beyond the new `runs.held` column (added to `store.MIGRATIONS`). Runs already
  queued keep their lane: scheduler baselines go to the background lane, everything else to the
  foreground.
- Configs without the new keys work unchanged. Users without gates will now see baselines start at once,
  alongside their runs, at 2 niced workers. The guide's baseline section (guide.md lines 192–207) says so,
  and says how to keep them to quiet hours.
- Delete the preemption code and its tests in `tests/test_daemon.py`. Today these are
  `test_interactive_run_preempts_a_background_baseline`, `…finished_as_it_was_preempted…`,
  `…users_cancel_during_a_preemption…`, `…preempted_baseline_is_not_requeued…` and
  `…user_asked_for_preempts_a_background_one…`. Replace them with the lane tests below.
  `store.has_queued_interactive` goes.
- `store.last_interactive_activity` is replaced by a foreground-lane idle check (Q7).
- Update spec `2026-10-02-odoo-ci-design.md` §7 ("Interactive runs preempt background ones") and §9 so
  they point here. Add a `skill/odoo-ci` note: a background run's `held` says why it waits.
- A newer CLI talking to an older daemon finds no `lanes`, `lane` or `running_runs`. It falls back to
  `running` and the old output.

## Test strategy (TDD, failing test first, as CLAUDE.md says)

- **Executor (FakeRunner, no Odoo):**
  - a foreground run starts while a background run runs, and the background run is not cancelled;
  - gates hold only the background lane;
  - basechecks go before other queued foreground runs;
  - `cancel` finds a run in either lane;
  - `stop` cancels both within the deadline;
  - `stop_when_idle` waits for both lanes and the fetch, and starts nothing meanwhile;
  - a manual baseline cancels the project's running background baseline, which is not queued again.
- **Store:** `next_queued(lane=…)`; `queue_info` per lane (`ahead`, `running`, `lane`, `held`); the
  `held` column; the idle check with a foreground run that has been running for an hour (the gate stays
  closed).
- **Config:** parsing and validation of the new keys (integer ≥ 1, stop < min, clamping).
- **Ports:** for many `workers` / `background_workers` pairs, the two lanes' ranges never overlap and
  each run stays inside its lane's range.
- **Priority:** `run_odoo` with a background lane, using a stub bootstrap that prints `os.nice(0)`,
  `ionice -p` and `/proc/self/oom_score_adj` (a real subprocess, no Odoo).
- **Memory guard:** an injected `meminfo()`. The start gate holds the run with `held: memory`; a low
  reading for 30 s cancels the background run (the foreground run is untouched); one short dip does not.
- **Templates and GC (PostgreSQL tests):**
  - two threads `ensure()` one key and it is built once;
  - take-over: the background build stops, the foreground builds, the background run goes on with that
    template;
  - `gc` skips a pinned template; `SourceManager.gc` keeps pinned exports;
  - a pinned tree is re-exported to a new folder.
- **CLI/ui:** `status` and `daemon status` with two running runs; a held background run; JSON fields
  present; `tests/test_docs.py` still passes.
- **Real Odoo (the `ODOOCI_TEST_ODOO` suite):** one test runs a foreground `module` run and a background
  baseline of the fixture project at the same time. Both finish; the template is built once; there are
  no port errors.
- **Measurement, before setting the default** (on the user's machine, recorded in
  `docs/measurements/two-lanes.md`): the same 5-worker full run alone, then alongside a 2-worker
  baseline, then alongside a 1-worker baseline. Record wall time, load, the lowest `MemAvailable`, the
  peak of `pg_stat_activity`, and the browser failures in the contended baseline. If the slowdown is over
  15%, the default becomes 1.

## Left to the builder

- Exact classes (`Lane` object or two instances of a lane-aware executor) and how `held` is written and
  cleared.
- How the build take-over is signalled (`BuildYielded` or similar), and the form of the pins.
- Sampling intervals and the exact wording of human messages.
- Whether `--db_maxconn` for background processes is needed (from the measurement).
- The dashboard layout of the lane column.
- Later, not now: `baseline run --background`, more background workers at night when the foreground is
  idle, shards pulled from a queue, a quick lane for short foreground runs.

## Drift between the brief and the code (checked 2026-12-07 at 7f4354c)

- The port lines are 810, 874, 941, 980 (the brief says ~789, 853, 920, 959). A run uses `workers + 2`
  ports: prepare, workers, at_install, retry.
- Since 5c5f820 and 7f4354c, `daemon stop` and `restart` wait up to a minute for the old daemon to exit
  (`wait_gone`). `restart` waits for the new daemon to answer (`wait_started`). The `/shutdown` reply has
  `pid` and `fetching`, and a reply without `when_idle` marks an older daemon. `__main__` calls
  `executor.stop(timeout=30)` before it respawns. The two lanes must therefore stop within that time
  (item 4).
- `queue_info["running"]` is computed in `store.queue_info` (the lowest running id in the database), not
  in the executor or the app.
- `last_interactive_activity` leaves out every `baseline`-mode run, manual ones included. It also counts
  a running foreground run from its `created_at`. With two lanes, the idle gate would open in the middle
  of a long foreground run.
- Template builds on this user's projects take 50–184 s, not 10–30 min.
- Single-run assumptions the brief does not list:
  - `_install` drops the build and final databases first;
  - the two GCs delete what another run uses, and `_export` replaces a tree in place;
  - `load_index` writes through a fixed `.tmp` name;
  - two lanes would call `Scheduler.after_run` at the same time;
  - the fetcher exports snapshots at normal priority.
- The 2026-11-11 incident, read in the data: manual baseline 186 was queued at 16:59:31. Background
  baselines 178 (started 17:00:52) and 182 (17:46) still went first, because that daemon (started 15:34)
  ran code from before 6525778 (committed 18:48 that day). Run 182 waited 86 min behind full run 183, two
  basechecks and baseline 178. The current code already puts a manual baseline first; what is left is
  the preemption and the single slot.

## The brief's seven open questions

**Q1. Acceptable slowdown, and the `background_workers` default.** **Confirmed (2026-12-07).** Target: a foreground run at most about 15% slower while a baseline runs. Default
`background_workers = 2`, with nice 19 and no further back-off when the foreground is busy. A nice-19
process gets about 1.5% of a CPU against a nice-0 one, so the CPU already goes to the foreground. More
back-off would mostly save memory, and the memory guard covers that. Back-off inside a run would need
shards pulled from a queue; today each worker runs one fixed shard. Two workers finish an idle baseline in
about 1–1.5 h, one in 2–3 h. The measurement above confirms the choice, and the default becomes 1 if the
slowdown is over 15%. A user who gates baselines to the night can set it to 5.

**Q2. The memory guard.** **Confirmed (2026-12-07).** A start gate at
`background_min_available_gb = 6`, applied before the run and before each background Odoo process. A
stop floor at `background_stop_available_gb = 2` held for 30 s: it *cancels* the background run (not
queued again at once; the start gate then holds the next one). "Pause before the next shard" does not
exist today: a worker process runs its whole shard, so the only points between steps are prepare,
starting the workers, the at_install part and the retry, and the gate checks all of them. Sizing: 9 GB is
available during a 5-worker run, and one Odoo worker with Chrome takes about 1–1.5 GB, so a 2-worker
baseline (3 processes) needs 3–4.5 GB. A 6 GB start gate lets it start next to such a run, and a 2 GB
floor stops it well before the OOM killer. The `oom_score_adj` of 1000 is the last line of defence.

**Q3. Template builds.** *(my call; not one of the user's questions.)* One build per key at a time;
different keys may build in parallel in both lanes. A run that needs a key being built waits for it. If
the foreground needs a key the background lane is building, it takes the build over: the niced build
stops, and the foreground builds at normal priority. The background run waits for that build and goes on;
it is not restarted. Builds take 1–3 min on these projects, but a niced build under load can take many
times longer, and an unprivileged process cannot be un-niced.

**Q4. Which lane runs a manual baseline and a basecheck.** **Changed by the user (2026-12-07):** lane and
workers as below, but replacing a *running* background baseline is the user's choice, not automatic (see
*A manual baseline* in the lane model). The original proposal follows.
Both go to the foreground lane. A manual `baseline run` is the user asking for labels now. It uses all
workers and ignores the gates (as it does today since 6525778). It replaces the project's background
baseline, queued or running: a running one is cancelled, not queued again. A `basecheck` also goes ahead
of other queued foreground runs: it takes 0.6–2.4 min and labels a run the user already has (run 184
waited 39 min behind a full run).

**Q5. What `status` / `--json` show with two runs.** **Confirmed (2026-12-07, with the design).**
- Each run has `lane` and `held`.
- `queue.ahead` and `queue.running` are per lane, so their meaning stays "runs before it" and "the run
  it waits behind".
- `daemon status` shows both lanes and memory (`/health` gains `lanes` and `memory`).
- `/shutdown` keeps `running` (the foreground run, else the background one) and adds `running_runs`.
- Human output marks background runs and says why a held one waits and when it may start.

**Q6. Does preemption go completely?** **Confirmed (2026-12-07, with the design).** Yes. No interactive
run stops a background run. A running background run ends early only through the memory floor (Q2), a
manual baseline of the same project (Q4), `odoo-ci cancel`, or a daemon stop without `--when-idle`. In
none of these is it queued again at once.

**Q7. Do the gates still apply?** **Confirmed (2026-12-07, with the design).** Yes, as the user said:
both stay optional, off by default, and only decide when a background run *starts*. With two lanes, the
idle gate counts from the foreground lane's last activity: nothing queued or running in the foreground
for `background_idle_minutes`. Today it counts from when the last interactive run was queued or finished,
which would let a baseline start in the middle of a long foreground run. Gates never apply to the
foreground lane. Memory is a third start gate and is always on.

## Questions for the user (answered 2026-12-07)

1. `background_workers = 2` by default, measured once, 1 if the foreground slows by more than 15%: **yes**.
2. Memory: start a background process only with ≥ 6 GB available; cancel (not pause) below 2 GB for 30 s: **yes**.
3. A manual `baseline run` and a running background baseline of the same project: **the user chooses**
   (`--replace` / `--keep`, asked in a terminal; keep by default). Lane: foreground, all workers.
4. `background_idle_minutes = 30` means 30 minutes with nothing queued or running in the foreground (and,
   when `background_hours` is set, inside those hours too): **yes**.
5. `daemon restart --when-idle` waits for a running background baseline: **yes**.
