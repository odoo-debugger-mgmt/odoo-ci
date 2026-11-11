# Brief: design the two-lane daemon (foreground / background) with the user

You are picking up one piece of user feedback on odoo-ci and turning it into a written design.
Do not write code. Talk it through with the user (use the superpowers:brainstorming skill), then
write `docs/superpowers/specs/2026-11-11-two-lanes-design.md` and commit it. Read `CLAUDE.md`
first. The overall design is `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`, and §9 covers
background baselines.

## What the user reported (psae-algergawi-metals 18.0, 2026-11-11)
- Their first `odoo-ci run` started the daemon. It took a new source snapshot and queued baselines
  for three projects. Baseline 170 started, was preempted 5 s later by an interactive full run,
  and was requeued as 182. Run 182 then waited 83 min behind four interactive runs and restarted
  from zero. Their manual `odoo-ci baseline run` (186) waited behind 182 for over an hour. To them
  it looked like a stuck run. The data is in `~/.local/share/odoo-ci/odoo-ci.sqlite`, runs 168–186
  (read-only).
- What they want: a baseline is a nice-to-have background task, and an interactive run is what
  they are waiting on. They want two lanes running at the same time: a foreground lane for
  interactive runs and a background lane for baselines. Today there is a single executor thread
  that preempts a baseline and requeues it.
- Their machine: 12 cores and 30 GB RAM. A single 5-worker run already saturates it (load average
  10.7–14.6, 9 GB available).
- What they suggested:
  - a small background worker count (a new `background_workers`, default 1–2);
  - the background lane's Odoo and Chrome processes started with `nice 19` / `ionice -c3`;
  - Postgres is shared and its backends cannot be niced, so the low worker count is the main lever;
  - a memory guard: don't start or continue the background lane below some `MemAvailable`
    threshold;
  - no SIGSTOP pausing, because tours and wall-clock timeouts fail after a resume and become
    false "flaky" labels;
  - no more preempt-and-restart;
  - keep `background_hours` / `background_idle_minutes` as optional gates on when a baseline
    *starts* (they use `20:00-07:00` and `30`).

## Where the code stands (checked 2026-11-11)
- `daemon/executor.py`: one thread and one `_current` run. `wake()` preempts a running background
  run when an interactive one is queued. `_loop` requeues the preempted run (`preempted by an
  interactive run; requeued as run N`).
- `store.py`: `BACKGROUND_MODES = ("baseline",)`. `next_queued` orders interactive runs first and
  filters scheduler-queued baselines (`args.background`) outside the configured hours.
  `queue_info` and `has_queued_interactive` assume a single queue. Since commit 6525778, "background"
  means only a baseline the scheduler queued (`store.BACKGROUND_SQL`, `store.is_background`). A
  manual `baseline run` is ordered with interactive runs, preempts a running background baseline, and
  replaces a queued one (`Store.replace_background_baselines`).
- Since fd185b6, `odoo-ci daemon restart [--when-idle]` exists (`Executor.stop_when_idle` holds the
  queue). A lane design must keep it working with two runs in progress.
- `config.py`: `workers`, `http_port_base` (18069), `background_*`, and `background_allowed()`.
- **Things that assume one run at a time** (the design has to say what happens to each):
  - HTTP ports are `http_port_base + worker index` (`runner.py` ~789, 853, 920, 959). Two
    concurrent runs would collide.
  - `templates.TemplateManager.ensure` has no lock. Two runs needing the same template key could
    both build it. Template builds are 10–30 min and the heaviest step.
  - Run DB names are per run id (`odooci_run_<ns>_<id>_w<n>`), so they are fine.
  - `cancel`, `stop` and `queue_info["running"]` in the executor/app, and status output in
    `cli.py`/`ui.py`, show one running run.
  - Source exports (`sources.py`) and the fetch job (`daemon/fetchjob.py`) may run while a
    baseline is mid-run.
- JSON output is a stable contract (`docs/cli-json.md`): add fields, never change their meaning.

## What to settle with the user
These are open questions, not a script. They know how the machine feels under load.
1. How much slowdown of their own run is acceptable while a baseline runs alongside. This decides
   the `background_workers` default, the nice/ionice levels, and whether the background lane
   should back off further when the foreground lane is busy.
2. The memory guard: the threshold, and what "don't continue" means. Should it pause before the
   next shard, or abandon the run? Mid-test pausing is ruled out.
3. Template builds: may the background lane build a template while the foreground lane builds
   one, or are builds serialized? Should a foreground run that needs a template the background
   lane is already building wait for it?
4. Which lane runs a manual `odoo-ci baseline run`, and which runs a `basecheck` (today it is
   interactive and short)?
5. What `odoo-ci status` / `--json` should show with two runs in progress at once.
6. Whether preemption disappears completely, or survives as a fallback (e.g. memory pressure).
7. Whether the `background_hours` / `background_idle_minutes` gates still apply to a lane that no
   longer competes for the single slot.

## Done looks like
A committed design doc that a builder could plan from without going back to the user. It covers:
intent; goals and non-goals; the lane model; resource controls (workers, nice/ionice, memory
guard); the shared resources listed above and how each is made safe; CLI and JSON changes; config
keys with defaults; and what was left to the builder. Mark your own calls as yours.
