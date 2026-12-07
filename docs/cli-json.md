# odoo-ci JSON contract

Every command accepts `--json` and prints one JSON object on stdout. Errors print
`odoo-ci: <message>` on stderr, followed by `  fix: <what to do>` when odoo-ci knows, and exit 2. Fields may be added; existing fields keep their
meaning.

## Run (`odoo-ci status N --json`, `odoo-ci run --wait --json`)

```json
{
  "id": 12, "mode": "fast", "status": "failed", "phase": null,
  "project_name": "psae-acme", "project_root": "/home/me/Dev/custom/psae-acme", "version": "18.0",
  "args": {"repo": "...", "mode": "fast", "modules": [], "tags": null, "from_run": null, "committed": false,
           "reuse": true},
  "head_sha": "…", "base_sha": "…", "dirty": 1, "committed": false,
  "upstream": {"ref": "origin/18.0-x", "ahead": 2, "behind": 0},
  "uncommitted_files": [{"path": "psae_x/models/foo.py", "ignored": false, "effect": "install",
                         "why": "imported by psae_x/models/__init__.py"}],
  "snapshot": {"odoo": "…", "enterprise": "…"},
  "tags_spec": "/psae_x,/psae_y", "workers": 2,
  "counts": {"pass": 40, "fail": 1, "error": 1, "skip": 2, "warn": 6},
  "labels": {"new": 1, "baseline": 88},
  "log_warnings": {"new": 1, "baseline": 5},
  "selection": {"specs": ["/psae_x", "/sale:TestSale"], "reasons": {"/sale:TestSale": ["uses sale.order, changed in psae_x/models/sale.py: class SaleOrder"]},
                "selected_classes": 14, "total_classes": 1830, "coverage": 0.008,
                "additive": {"res.partner": ["psae_x/models/partner.py: own method _x_label() in Partner"]}},
  "warnings": ["submodule psae-internal is not initialized …"],
  "queue": null, "error": null, "created_at": 1790000000.0, "started_at": 1790000001.0, "finished_at": 1790000100.0,
  "inputs_key": "9c1e…", "reused_from": null,
  "slower": [{"test_id": "odoo.addons.sale.tests.test_sale.TestSale.test_x", "module": "sale", "klass": "TestSale",
              "method": "test_x", "queries": 498, "base_queries": 312}]
}
```

- `status`: `queued` → `running` → `passed` | `failed` | `error` | `cancelled` | `aborted`.
- `inputs_key`: a hash of what the run's results depend on: the files of the tree's modules, Odoo
  sources, base commit, tests and exclusions, the venv's installed packages, whether Chrome is there,
  demo data, how the database is prepared (`full`, `tags` and the other modes apart) and odoo-ci's
  version. `null` for modes that never reuse.
- `slower` (since 2026-10-26): passing post_install tests that ran at least ×1.1 and at least 20 more SQL
  queries than in the baseline that labels the run (passing there too, same `test_id`), biggest increase first;
  `[]` when compared and none; `null` when there is nothing to compare (no baseline yet, a baseline from before
  2026-10-26, a `baseline`/`basecheck` run). It never changes `status`, `labels` or exit codes, and the pre-push
  hook ignores it.
- `reused_from`: the id of an earlier run with the same `inputs_key` whose results this run copied instead of
  running Odoo; `null` when it ran. Its results are unlabelled copies, labelled again as usual.
  `fast`, `changed`, `module`, `tags` and `full` runs reuse; `failed`, `baseline` and `basecheck` never
  do. `--no-reuse` (`"reuse": false` in `POST /runs`) always runs.
- `phase` while running: `resolve`, `sources`, `template`, `prepare`, `tests`. `template` appears only
  while a template database is built (the first run on these sources and modules: 10–30 min; for
  `full`, the first run of this tree's files, which `full` installs fresh).
- `failed`: at least one `fail` or `error` result. `error`: the run could not complete (see `error`).
- `lane` (since 2026-12-07): `"foreground"` | `"background"`, the daemon lane that runs it. The background
  lane takes only the baselines the scheduler queued (`args.background`); every other run, a manual
  `odoo-ci baseline run` and every `basecheck` included, goes to the foreground lane. The two lanes run at the
  same time, one run each; nothing preempts.
- `held` (since 2026-12-07): `null`, or why a background run waits: `"background_hours"`,
  `"background_idle_minutes"` (both while it is queued), `"memory"` (queued, or running before one of its Odoo
  processes: less than `background_min_available_gb` available) or `"foreground_busy"` (running: its browser
  retry waits up to 30 min for an idle foreground lane). Foreground runs are never held. A background run
  cancelled by the memory floor ends `cancelled` with `error` `stopped: memory low (1.6 GB available; needs
  2 GB)`; one replaced by a manual baseline ends `cancelled` with the warning `replaced by run N (odoo-ci
  baseline run)`. Neither is queued again at once.
- `mode`: `fast` (default: the tests the change can affect), `full`, `changed`, `module`, `tags`,
  `failed`, `baseline` (a full run of the base branch, queued in the background), `basecheck`
  (the failures of another run, rerun on the base branch).
- `selection.reasons`: why each spec was selected, one text per rule: `changed in this branch`,
  `client module depending on a changed module`, `newly in scope: …`, `uses <model>, changed in …`,
  `uses <model>; high-impact change: …`, `opens a form or runs a browser on <model>, view changed in …`,
  `ran <Class.method>, changed in <path>` (traced baselines, `[general] trace = true`),
  `delegates to <model> (_inherits), changed in …`,
  `checks every view|model|settings model; changed: …`, `renders every report; changed: …`,
  `renders every report; <model> has a client report in <modules>`, `browser test; assets changed: …`.
- `labels`: failing results (fail + error) by label; only the labels that have failures appear
  (`{}` when nothing failed). `new`: does not fail on the base branch —
  yours. `changed`: the same test also fails on the base branch, but with another error (another
  fingerprint) — this change may have caused it; the result's `base_message` has the base branch's
  error. `baseline`: also fails on the base branch with the same error and sources — not yours.
  `unlabelled`: no baseline yet; a `basecheck` run is labelling them. Results a basecheck cannot
  rerun (no `module`: `install`, `stderr`) wait for the next baseline.
- `log_warnings`: the run's `warn` results (WARNING log lines, one per distinct warning) by label,
  like `labels`: `new` = the base branch does not log it, `baseline` = it does, `unlabelled` = no
  baseline yet (only a full baseline labels warnings; a basecheck cannot reproduce them). Any warning
  turns runbot's build yellow; warnings never fail a run: `status`, `labels` and exit codes ignore
  them. `{}` when there is none. `counts` has `warn` for them.
- `selection` (fast runs only, else `null`): every selected test-tags spec with its reasons, the
  share of the scope's post_install test classes selected, and `additive`: per model, the changes
  no other module can reach (own fields and methods), which select no test of their own. Any
  model change also selects the standard tests that check every model ("checks every model"), and a
  `res.config.settings` change the one that executes every settings model ("checks every settings model").
  `dropped`: specs selected but not run, with why (their module is not installed, or Odoo did not
  auto-install it) (since 2026-10-23); `tags_spec` is what ran. Runs stored before 2026-10-08 have no
  `additive`.
- `committed` (also `args.committed`; absent from `args` of older runs): the run tested the `HEAD`
  commit's export (`odoo-ci run --committed`), as runbot does, not the working tree. `dirty` still
  says whether the checkout had uncommitted changes, which such a run did not test.
- `upstream`: how far `HEAD` is from the branch runbot builds, from local refs (as of the last
  `git fetch`): `ref` is `origin/<branch>`, else an upstream of the same name (see below); `ahead` = commits runbot has
  not seen, `behind` = commits on `ref` not in `HEAD`. `{"ref": null, "ahead": null, "behind": null}`:
  the branch was never pushed. `null` on a detached HEAD and for base-branch runs.
- `uncommitted_files`: untracked and ignored files in the client's module folders. Runbot tests the
  pushed commit, so it will not see them. `effect`: `install` (runbot's install fails: a file in the
  manifest's `data`/`demo`, a `.py` an `__init__.py` imports, a module a committed module depends
  on), `tests` (runbot's tests differ: a test file `tests/__init__.py` imports, a file matching an
  `assets` glob, a file another committed file of the module names, like `file_open('m/data/x.csv')`
  or `<img src="/m/static/x.png">`, a whole module nothing depends on) or `other`. A module whose
  manifest is not committed is one entry, `"<module>/"`. `ignored`: hidden by `.gitignore`
  (`git add -f`). `export_ignored` (since 2026-10-23): committed, but `export-ignore` in
  `.gitattributes`, so `git archive` (runbot's export) leaves it out. `why` says what needs it (`""`
  for `other`). `[]` when the run did not check (base-branch and
  `--committed` runs, older runs). At most 100 entries, `install` first, then `tests`, then `other`;
  the run's warning counts them all. `node_modules`, `__pycache__`, hidden files and editor leftovers
  are never listed. The run's `warnings` list them too.
- `upstream` and runbot: runbot builds the branch of the same name, so `ref` is `origin/<branch>`,
  or `@{u}` only when it has that name (a branch cut with `git checkout -b feat origin/18.0` tracks
  the base branch, which says nothing about `feat`).
- `queue`: `null` unless the run is `queued`; then `{"ahead": N, "running": <run id> | null}`: how many
  queued runs start before it and the run it waits behind. Since 2026-12-07 both count in the run's own lane
  (two lanes run at once): `ahead` counts the queued runs of its lane that start first (foreground: basechecks,
  then oldest first; background: oldest first), `running` is the run in progress in its lane. The queue also
  has `lane` and `held` (as on the run) since 2026-12-07.

`odoo-ci run --json` without `--wait` prints `{"run_id": 12}`. `odoo-ci status --json` without an
id prints `{"runs": [<run>, …]}` (newest first).

## Results (`odoo-ci results N --json`, `odoo-ci failures N --json`)

```json
{"results": [{"id": 345, "run_id": 12, "test_id": "odoo.addons.sale.tests.test_sale.TestSale.test_x",
              "module": "sale", "klass": "TestSale", "method": "test_x", "status": "fail",
              "duration": 1.2, "message": "AssertionError: 1 != 2", "label": null, "worker": 0,
              "fingerprint": "3f1c0a9b2d4e5f60", "level": null, "occurrences": null,
              "base_message": null, "queries": 312, "base_queries": 300}]}
```

- `status`: `pass` | `fail` | `error` | `skip` | `warn`.
- `test_id` `precommit` (since 2026-10-23): the repo has a `.pre-commit-config.yaml` and a hook of
  `pre-commit run --all-files` failed on a `git archive` export of `HEAD` (named in `message`), as
  psxrunbot's precommit build; `log_tail` has its output. pre-commit missing, or unable to run (its
  hook repos need the network), is a run warning instead. A commit and config are checked once; a
  reused run checks again, a `rerun-failed` only when its source failed it.
- `worker`: the worker that ran it (0…`workers` − 1); `worker == run.workers` is the at_install part
  (a fresh database, like runbot's at_install build); `null` for the install of the run's template or
  modules.
- `test_id` `install`: the module install/upgrade failed before tests. `log:<logger>`: an ERROR
  log line outside an assertion, or a traceback logged below WARNING (runbot fails on any
  `Traceback` line) (`klass`/`method`: the test running at the time, if any).
  `stderr`: a traceback Odoo printed without logging it (a dying thread, an exception in
  `__del__`); runbot fails on these. `message` is the exception line, with "(printed N times)"
  when it repeated; `logfile` is the worker's stdout/stderr file; `traceback` starts with the
  line printed before it ("Exception in thread …") when there is one; no `module`, `klass` or
  `method`. Since 2026-10-23 an exception that ends a thread or cannot be raised (`__del__`) says
  the test running at the time in its message (`… (during psae_x:TestFoo.test_bar)`): which test
  that is depends on timing, so it is not part of the result's identity.
- `label`: `new` | `changed` | `flaky` | `baseline` | `null` (not labelled yet). Filter with
  `odoo-ci failures N --label new|changed|flaky|baseline|unlabelled` (`?label=` on the API).
  `flaky`: a browser test (tour, JS suite) that failed in a worker and passed when retried once on a
  fresh copy of the prepared database (with the errors it logged); the run `status` is unchanged.
- `queries` (since 2026-10-26): the test's SQL query count (post_install tests; `null` for the at_install part
  and results that are not a test); `base_queries`: the same test's count in the baseline that labels the run
  (`null` when it did not pass there or was not counted).
- `fingerprint`: for every `fail`/`error` result (and `warn`), a hash of the cleaned error message
  and exception; the same error on the base branch has the same fingerprint, another error in the
  same test (or from the same logger in the same test) does not. `null` for passed and skipped
  results, and for failures stored before 2026-10-22 until the daemon restarts (it fills them in).
- `base_message`: for a `changed` result, the message of the base branch's failure of the same
  test (or `null` if it had none); `null` for every other result.
- `odoo_update`: for a `baseline` result that the base branch did not have before the last Odoo
  update (the previous baseline of the same base commit, on older sources, passed it), the update,
  e.g. `"odoo 36ae520f → 840e84e9"` (spec §10, "base branch red on current Odoo"); `null` otherwise
  (since 2026-10-23).
- `warn`: a WARNING log line (`test_id` `log:<logger>`, `level` `WARNING`): runbot turns the build
  yellow, never red. One result per distinct warning in the run; `klass`/`method`/`worker` say where
  it was first logged. `occurrences`: how many times it was logged in the run (prepare, workers and
  the at_install part together); null for other results. `label` and `fingerprint` as for `log:`
  errors; it matches the baseline in any test. A run that stops early (install failure, nothing to
  run, cancelled) keeps its warnings (since 2026-10-23).
- `level` is also in these listings (see the detail).

## Result detail (`odoo-ci failure ID --json`)

All result fields plus `traceback`, `log_tail` (last lines of the worker log), `logfile`, `level`
(for `log:` results: the record's level, `ERROR`/`CRITICAL`, `WARNING` for a `warn` result, or `INFO`
for a traceback logged below WARNING; null otherwise) and `screenshots` (PNG paths, tours only).

## Explain (`odoo-ci explain N --json`)

```json
{"run_id": 12, "mode": "fast", "tags_spec": "/psae_x,/sale:TestSale", "selection": {…}}
```

`selection` is the run's `selection` (above); `null` for runs of other modes.

## Baseline (`odoo-ci baseline status --json`, `odoo-ci baseline run --json`)

```json
{"project": "psae-acme", "base_ref": "origin/staging", "base_sha": "…", "snapshot": {"odoo": "…"},
 "baseline": <run> | null, "pending": <run> | null}
```

`baseline` is the latest finished baseline for these sources and base commit, or for older Odoo
sources when the update since touches neither the framework nor a module the baseline ran; it then
has `carried_from_snapshot` (the sources it ran on). Both are `null` for a repo odoo-ci never ran;
reading the status changes nothing (no project row, no source export).
`odoo-ci baseline run --json` prints `{"run_id": N, "kept": null}` (`kept` since 2026-12-07; an older daemon
prints only `run_id`). When the project's background baseline is running (since 2026-12-07):
- `--replace`: it is cancelled and a foreground baseline queued: `{"run_id": <new>, "kept": null,
  "replaced": [<cancelled run id>]}`.
- `--keep`, and no flag with `--json` or without a terminal: nothing is queued; the running one gives the
  labels: `{"run_id": <running id>, "kept": <running id>, "next": "odoo-ci baseline run --replace starts one
  in the foreground now"}`.
- No flag in a terminal: the CLI asks (Enter keeps).

`POST /runs` takes `"on_running": "replace" | "keep"` for a `baseline` (since 2026-12-07); without it (an older
CLI) the daemon keeps. It only concerns the same project's running background baseline.

Internal, not for the CLI (since 2026-12-07, for `scripts/measure_two_lanes.py`): `POST /runs` with
`"mode": "baseline", "background": true` queues a baseline as the scheduler does (background lane, gates
apply) and answers `{"run_id": N}`; 409 when a baseline is already queued or running for the project, 400
for another mode.

## Sources (`odoo-ci sources status --json`)

```json
{"versions": {"18.0": {"odoo": {"path": "/home/me/odoo-dev/odoo-18.0", "branch": "origin/18.0", "sha": "…"}}},
 "last_fetch": "1790000000.0", "last_fetch_results": {"18.0/odoo": "ok"},
 "fetch": {"id": 3, "state": "finished", "…": "the job object, below"}}
```

`last_fetch_results` also has `project/<name>` (the fetch of an active project's base branch) and,
when queueing its baseline failed, `baseline/<name>` with the error.

`"fetch"` is the latest fetch job, or `null` only when no fetch has ever run. The last job is kept across
daemon restarts: one that was running at a restart shows `"interrupted"` (the job shape is below).

`odoo-ci sources fetch --json` prints the job object at top level, after following it until it ends:

```json
{"id": 3, "state": "finished", "origin": "api", "started_at": 1790000000.0, "finished_at": 1790000042.0,
 "sources": {"18.0/odoo": {"state": "ok", "error": null, "seconds": 41.8},
             "18.0/enterprise": {"state": "failed", "error": "Permission denied (publickey).", "seconds": 1.2}},
 "results": {"18.0/odoo": "ok", "18.0/enterprise": "Permission denied (publickey)."}}
```

- `state`: `"running"`, `"finished"`, or `"interrupted"` (the daemon restarted while it ran).
- `origin`: `"api"` (a `sources fetch`) or `"daily"` (the daily tick). A second `sources fetch` while one
  runs joins it.
- Source `state`: `"pending"`, `"fetching"`, `"ok"`, `"failed"`, `"timed out"`. `error` is git's reason
  (with a hint when there is one; a timeout reads `timed out after 15 min — raise fetch_timeout_minutes …`),
  `null` when ok.
- `results` is kept for old callers: `"ok"` or the error text per source.
- `--no-wait` prints the started (or joined) job at once, `"state": "running"`, and exits 0. It adds
  `"started"` (since 2026-10-29): `true` when this call started the job, `false` when one was already running.
- Exit code: `0` all sources ok, `1` a source failed or the job was interrupted, `130` you stopped
  waiting with Ctrl-C (the fetch goes on).

## Daemon (`odoo-ci daemon status --json`)

`GET /health`, printed as is: `{"ok": true, "version": "…", "pid": 123, "started_at": 1767312000.0,
"ssh_agent": true}`. `ssh_agent` (since 2026-11-02) is whether the daemon's environment has an SSH agent
(`SSH_AUTH_SOCK` is set); it is `false` when the shell that started the daemon had none. A daemon started
before this field existed omits it.

Since 2026-12-07 it adds the two lanes and the memory reading:

```json
"lanes": {"foreground": {"workers": 5, "running": 183, "queued": 1, "last_active": 1790000000.0},
          "background": {"workers": 2, "running": 182, "queued": 2, "held": null}},
"memory": {"available_gb": 8.9, "min_gb": 6, "stop_gb": 2}
```

`running` is the lane's run in progress (or `null`), `queued` how many runs wait for that lane,
`background.held` why the background lane does not start its next run or step (as the run's `held`).
`foreground.last_active` is when the foreground lane was last busy (now while a run is queued or running;
the idle gate counts from it). `memory.available_gb` is `MemAvailable` in GiB (`null` when unreadable);
`min_gb` and `stop_gb` are `background_min_available_gb` and `background_stop_available_gb`. A daemon from
before 2026-12-07 has neither key.

`POST /shutdown` (`daemon stop`, `daemon restart`) replies `{"ok": true, "when_idle": …, "restart": …,
"running": <run id> | null, "fetching": …, "pid": …}`; `running` is the foreground run, else the background
one. `running_runs` (since 2026-12-07) lists every run in progress, foreground first: `--when-idle` waits for
all of them (a running background baseline too), a plain stop cancels them.

## Doctor (`odoo-ci doctor --json`)

```json
{"ok": false, "checks": [{"name": "postgres", "status": "fail", "detail": "cannot connect: …",
                          "fix": "start PostgreSQL, or set [postgres] host/port/user in the odoo-ci config"}],
 "next": "start PostgreSQL, or set [postgres] host/port/user in the odoo-ci config"}
```

`status`: `ok` | `warn` | `fail`; `fix` is `null` for `ok`. Exit code 1 when a check fails, else 0.
`next` (since 2026-11-03) is the step to take now, as the text output's last line says it: the `fix` of the first
failing check; with none failing, `odoo-ci run` (or `odoo-ci run --repo <path>` for a repo other than the current
one), or `check a client repo: odoo-ci doctor --repo PATH` when no client repo was checked.
Checks: `config`, `postgres`, `<version> <source>` and `<version> venv` per configured version
(`<version> image packages` too when its venv runs), `<version> <source> remote` per source checkout, `chrome`, `data`, `daemon`, and with a repo
`repo`, `base branch`, `submodules`, `dependencies` (when the version's odoo checkout is configured),
and `requirements` when the repo has a `requirements.txt`.
A version without an enterprise source has a failing `<version> enterprise` check; `<version> design-themes`
is a `warn` (runbot does not mount it).

## Config init (`odoo-ci config init --json`)

Added in 2026-11. Prints only this JSON; the human output is not shown.

```json
{"config": "/…/config.toml", "action": "wrote", "written": ["18.0"],
 "versions": {"18.0": {"written": true, "venv": "/…/venv",
                       "sources": {"odoo": {"path": "/…/odoo", "branch": "odoo/18.0", "official": true, "fetched": true},
                                   "enterprise": {"path": "/…/enterprise", "branch": "origin/18.0",
                                                  "official": true, "fetched": true}},
                       "design_themes": {"path": "/…/design-themes"},
                       "notes": [{"text": "…", "warn": true}]}},
 "skipped": [{"kind": "enterprise", "path": "/…", "reason": "version unknown", "unsupported": false}],
 "checks": [{"name": "config", "status": "ok", "detail": "…", "fix": null}],
 "next": "odoo-ci doctor --repo <a client repo>"}
```

`action`: `wrote` (new config or `--force`) | `added` (appended at least one version) | `unchanged` (the config
already had every version found) | `none` (nothing could be written: `written` and `checks` are empty, the notes say
what to create, and the exit code is 2). `written` lists the versions this run added or wrote. Per version, `written`
is true when it is in that list; `venv` is null when none was found (such a version is not written); `sources`
has `odoo` and, when found, `enterprise`; `design_themes` is only reported, never written; `notes` are the lines
printed under the version, `warn` true for the yellow ones. `skipped` lists checkouts it did not use
(`unsupported` is true for 15.0 and saas). `checks` have doctor's shape, for the config and every version found
that is in the config afterwards; a failing check does not change the exit code. `next` (since 2026-11-03) is the
step to take now: `odoo-ci doctor` inside a client repo, else `odoo-ci doctor --repo <a client repo>`; with `action`
`none`, `run the commands in versions.*.notes, then odoo-ci config init`, or, when nothing was found at all,
`pass --root PATH where your odoo checkouts live (or --from odools.toml), then odoo-ci config init`. Exit code 2, with nothing
written (the JSON is still printed, with `action` `none`), when no version has an odoo checkout and a working venv, and when `--from` and `--root` are both given.

## Pre-push hook (`odoo-ci hook run --json`)

```json
{"run_id": 12, "decision": "block", "reason": "run 12: 1 new"}
```

`decision`: `pass` | `warn` | `block` | `skip` (nothing pushed, e.g. a deletion). `run_id` is null
when no run was queued. The hook stops waiting for labels with `warn` when the pending background baseline
is `held` by `background_hours` or `memory`, or by `background_idle_minutes` that cannot pass within its
timeout (since 2026-12-07 it reads the baseline's `held`; its reason names it). Exit code 1 for `block`, else 0. The pushed refs are read on stdin, as git
gives them to a pre-push hook.

## Projects (`GET /projects` on the daemon)

`{"projects": [{"id": 1, "name": "psae-acme", "root": "/…/psae-acme", "version": "18.0",
"last_used_at": 1790000000.0}]}`, most recently used first. The dashboard (`GET /`) reads it.

## Exit codes

`0` ok / run passed · `1` run failed · `2` error, run error/cancelled/aborted, bad usage ·
`3` `--wait` timed out (the run keeps going; poll `odoo-ci status N`).
