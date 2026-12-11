# odoo-ci user guide

## What it does
On your machine, odoo-ci runs the tests psxrunbot runs for an Odoo PS client repo: your modules
plus every module they depend on. It installs them once into a cached template database, then each
run clones it and runs the tests in parallel workers. By default it runs only the tests your change
can affect, and it tells you which failures are yours and which already fail on the base branch.

It behaves like runbot where it matters: runbot's known-broken tests are excluded per version
(`exclude_tests` in the config; built in for 17.0 and 18.0; runbot changes them over time:
`odoo-ci config exclusions <a recent build's test_post_install.txt URL>` prints the current list to
paste); at_install tests always run while their
modules are installed into a fresh database, like runbot's at_install build (a full run, and a
rerun of its failures, installs every client module there; other runs install only the modules
they add, update or name, with their dependencies, so `--full` is the exact check); client submodules (e.g. `psae-internal`) are **not** on
the addons path, because runbot does not mount them (`submodules = true` in `.odoo-ci.toml` if
yours does; submodules are found up to three levels below the repo root, e.g. `odoo-ps/psae-internal`); each
worker listens on its own port, and its database's `web.base.url` names that port, as runbot's names the
one port it installs and tests on (tests that build a URL from `http_port`, such as project's
`test_wizard_confirm` in 18.0+, pass as there). A background daemon runs everything; it starts on first use, fetches the configured
Odoo sources once a day, and runs from exported snapshots of the tracked branches, never from your
working checkouts of Odoo.

Runbot turns a build yellow on any WARNING log line, and then skips its traceback check. odoo-ci
reports each distinct WARNING as a `warn` result, labelled `new` or `baseline` like failures once a
baseline exists: the run summary says `runbot: yellow, …` (`runbot: red (failures); without them
yellow, …` when a failure turns the build red anyway) and lists the new ones
(`odoo-ci results N --status warn` lists all). Warnings never fail a run. Tracebacks logged at INFO
and printed ones still fail it, with a note that runbot would show them only as yellow while the
build has warnings. A fast run sees only the warnings of what it runs: `--full` is the exact check.
Runbot colours its at_install and post_install builds separately; odoo-ci reports one run. Warnings
that come from the machine (a missing wkhtmltopdf or Chrome) appear on the base branch too, so they
are labelled `baseline`.

## First run
Three commands, in this order (install odoo-ci first: see "Install and set up"). `config init` and `doctor` each
end with a `next:` line that says what to do now.

1. `odoo-ci config init` finds your odoo and enterprise checkouts and their venvs (by content, under `~/odoo-dev`,
   `~/odoo`, `~/Dev`, `~/src`, `~/work`), writes the config with each checkout's real remote and branch, and ends
   with doctor's checks of what it wrote. Anything missing (enterprise, a venv) comes with the command that creates
   it; run it, then `odoo-ci config init` again. It ends with `next: odoo-ci doctor` (inside a client repo) or
   `next: odoo-ci doctor --repo <a client repo>`.
2. `odoo-ci doctor --repo .` in a client repo checks the config, PostgreSQL, each version's sources (enterprise is
   required; each remote must answer without a prompt), the venvs against runbot's packages, Chrome, the data
   directory, the daemon (its SSH agent), and the repo (base branch, dependencies, uncommitted files). Its last
   line is the fix of the first failing check, e.g. `next: start PostgreSQL, or set [postgres] …`; once nothing
   fails it is `next: odoo-ci run`. Fix, run doctor again, until it says so. "Troubleshooting" explains each check.
3. `odoo-ci run` runs the tests your change can affect and follows them live (see "The daily loop").

## Install and set up
Needs: Python ≥3.12 installed by uv, a local PostgreSQL where your user can create databases, one
checkout and one venv per Odoo version, Chrome or Chromium for tours.

```bash
uv tool install --managed-python --python 3.12 /path/to/odoo-ci
odoo-ci config init     # finds your odoo and enterprise checkouts, writes the config, runs doctor's checks
odoo-ci doctor          # checks everything; each problem comes with the command that fixes it
odoo-ci sources fetch   # fetches the tracked branch (`<remote>/<version>`, as config init writes it) of odoo, enterprise, design-themes
                        # runs in the daemon: one line per repo as it ends, exit 1 if any failed;
                        # --no-wait starts it and returns (odoo-ci sources status follows it)
```

`sources fetch` runs up to `fetch_parallel` fetches at once (`[general]`, default 3; sources sharing one git
directory go one after another) and kills a fetch that takes longer than `fetch_timeout_minutes` (`[general]`,
default 15; the failure says so and names the key).

- `config init` looks under `~/odoo-dev`, `~/odoo`, `~/Dev`, `~/src` and `~/work` (down to three folders
  deep; `--root PATH`, repeatable, looks there instead). It recognises odoo, enterprise and design-themes
  checkouts by content, whatever the folders are called. An odoo checkout's version is the one in its
  `release.py`; an enterprise or design-themes checkout's comes from its folder name and checked-out branch,
  else from the odoo checkout next to it. It never contacts a remote; it only reads your checkouts.
  - Every pick is printed. The remote written is the one whose URL is `odoo/odoo` or `odoo/enterprise`
    (preferring `origin`), so `branch` is e.g. `odoo/18.0`. Several checkouts of one version: the one with an
    official, fetched remote wins; a tie, or a pick without an official remote, is printed in yellow
    (`several … checkouts, using …; edit the config to choose`, `no official remote: check branch`);
    otherwise `also found: … (not used)`. An enterprise or design-themes checkout on branch 17.0 in a
    folder named 18.0 is skipped (`on branch 17.0 but in a folder named 18.0`), as is one whose version is
    unknown (`version unknown`); 15.0 and saas are
    listed dim as unsupported.
  - design-themes is found but not added: `design-themes <v> found at <path>: not added (psxrunbot does not
    mount it)`. Without an enterprise checkout, the version is still written, with the line `no enterprise: …`
    and the clone command.
  - The venv is looked for in the odoo checkout, next to it, then in the roots; `odools.toml` supplies one
    only when the folders have none. A version without a working venv is not written; the message gives the
    `uv venv` and `uv pip install` commands to create it (Python 3.12, 3.10 for 16.0).
  - `--from odools.toml` imports the version profiles of an odools file instead of walking folders (not with
    `--root`); remotes, conflicts and notes are the same.
  - It ends with doctor's checks of the versions it found (config, checkouts, venv, remotes) and `next: odoo-ci
    doctor --repo <a client repo>`. A failing check is your to-do list, not an error. `--json` prints what it
    found and wrote (`docs/cli-json.md`).
  - It never changes a config that exists: re-running it only adds the versions it lacks (`--force`
    rewrites it). The config is `~/.config/odoo-ci/config.toml` (`ODOOCI_CONFIG` to use another).
- Each venv should hold what runbot installs: every `requirements.txt` of the build (Odoo's, and
  your repo's if it has one) at their pinned versions, plus the test packages of runbot's image:
  `websocket-client`, `phonenumbers`, `pdfminer.six` (16.0 also `setuptools<81`). Without
  `websocket-client`, Odoo silently skips every tour and JS suite; another `lxml` or `Werkzeug` can
  change results. Each run warns once about missing packages and other versions, and `odoo-ci
  doctor` lists them with the exact install command for your venv. Doctor also lists the other
  packages of runbot's image (`aiosmtpd`, `paramiko`, `xmlsec`, …): without them Odoo skips the
  tests that need them.
- After upgrading odoo-ci or editing `config.toml`, run `odoo-ci daemon restart --when-idle`: the
  daemon finishes the running run (no queued run starts meanwhile), then restarts with the new
  code and settings. Without `--when-idle` (and with `daemon stop`) a running run is cancelled and
  a running `git fetch` is stopped (it shows as interrupted). `kill <pid>` (SIGTERM, or SIGINT) does
  the same as `daemon stop`: Odoo, Chrome and git processes do not outlive the daemon.

## The daily loop
```bash
cd ~/Dev/custom/psae-acme
odoo-ci run                      # fast: the tests your change can affect, followed live
odoo-ci failure 345              # one of yours: message, traceback, log tail, screenshots
odoo-ci rerun-failed 42          # after fixing: only the failures
odoo-ci run --full               # before asking for review: everything runbot runs
odoo-ci run --committed          # test what you committed (HEAD), as runbot will
```

- `odoo-ci run` follows the run in your terminal: queue position, what it is doing, each failure as
  it happens, then a summary that says what is yours and the next command. Ctrl-C detaches: the
  run goes on, `odoo-ci watch 42` follows it again, `odoo-ci cancel 42` stops it.
- `--detach` returns at once; piped or with `--json`, `run` always returns at once.
- A run whose inputs match an earlier finished run (same files in your modules, Odoo sources, base
  commit and selected tests) reuses its results at once and says so: an amend that changes nothing,
  or a second `odoo-ci run` on the same tree. `--no-reuse` runs anyway, e.g. to check a failure you
  think is flaky. `rerun-failed` always runs.
- The first run of a project, or after the Odoo sources moved, builds the template database:
  10–30 minutes. Later runs start from it in seconds.
- `--full` runs its post_install tests on a fresh install of your tree (`-i` of every client
  module, no tests), as runbot's install build: changed `noupdate` data is loaded, `post_init_hook`s
  run, `migrations/` scripts do not. The first `--full` of a tree builds that install (as long as a
  template build); a later `--full` of the same files reuses it. What that install logs (errors,
  warnings, printed tracebacks) is reported in the run: it is your tree, as on runbot's install
  build. `rerun-failed` of a `--full` run starts from the same fresh install (rebuilt when your files
  changed). Other modes start from the base branch's template and update the changed modules:
  confirm a failure that only `--full` shows with `--full`.
- A repo with a `.pre-commit-config.yaml` gets psxrunbot's precommit check too: `pre-commit run --all-files` on an export of `HEAD` (never in your checkout; commit your fixes, uncommitted changes are not checked); a failure is a `precommit` result, rerun by `rerun-failed` (install pre-commit, e.g. `pipx install pre-commit`; its first run fetches the hook repos).
- `odoo-ci status` lists this repo's runs; `odoo-ci status 42` shows one run's summary again.
- Other modes: `--module NAME` (repeatable), `--tags "/module:Class.test_method"`, `--failed`
  (the failures of this repo's latest run).

## Reading results
- **Labels.** Each failure is `new` (yours: it does not fail on the base branch), `changed` (the
  same test fails on the base branch, but with another error: check whether your change caused it;
  `odoo-ci failure ID` shows the base branch's error under "on the base branch"), `baseline` (not
  yours: it also fails on the base branch with the same error, on these Odoo sources or on older ones
  when the update since touches nothing the baseline ran) or not
  labelled yet (a quick check on the base branch is running; the summary says so).
  A failed tour or JS suite is retried once on a fresh copy of the database; if it passes then,
  it is `flaky` (not yours; rerun it if in doubt). Up to 10 are retried: more points to a shared
  cause.
  `odoo-ci failures 42` lists yours and the changed ones first; `--label baseline` or `--all` lists
  the others. The first line of a summary already says it:
  `✗ run 42 failed in 6m40s (1 yours, 2 changed, 3 not yours)`.
- **Why these tests.** `odoo-ci explain 42` groups the selection by rule: your changed modules and
  the client modules depending on them (whole), test classes using a model you changed, every class
  using a model after a high-impact change (create/write/unlink overrides, stored computes, required
  fields, access rules), the classes that open a form or run a browser on a model whose views you
  changed (a view change alone does not select the other classes using the model), the standard
  checks of every view and every model, `base:TestReports` when a report action or a report template
  changes, browser tests after an asset change. It also lists what selected nothing because only your own code uses it.
  Baselines also record which of your functions each test reached (`trace = true` in `[general]`, the
  default; it costs nothing measurable: `docs/measurements/tracing-overhead.md`). A fast run then adds
  the classes whose tests ran a method you changed ("classes that ran a changed method"), on top of
  the rules above.
  `--all` shows every class with its reasons.
- **A run in `error`** did not get to run tests: usually a module failed to install. The summary
  shows the `install` result; `odoo-ci failure <id>` has the traceback.
- **`log:` results** are errors logged outside an assertion, and tracebacks logged at INFO (mail's
  "Failed to render template"). Runbot fails on them too. `odoo-ci failure <id>` names the test
  they happened in and the command to rerun it.
- **`stderr` results** are tracebacks Odoo printed without logging them, e.g. a thread that died.
  Runbot fails on them too. They name no test (a thread's or `__del__`'s exception says in its
  message which test was running): `odoo-ci failure <id>` shows the traceback, the line printed
  before it ("Exception in thread …") and the worker output file. On runbot, a
  traceback (printed, or logged at INFO) in a build already yellow from a WARNING line only keeps
  it yellow; odoo-ci reports it either way.
- **Warnings** in the summary matter: a fast selection that covers most of the scope (run `--full`),
  a venv missing test packages, an uninitialized submodule, Chrome missing. The run that builds a
  template also says what the base revision's install did that runbot's install build would colour:
  errors logged (red), tracebacks printed or logged at INFO (red, or only yellow when the install
  also logged WARNING lines, as for test runs) and WARNING lines (yellow, summed up in one line).
  They belong to the base branch, not to your change.
- **No network on runbot.** Runbot's test containers have no network. A test that calls an outside
  service (a payment provider, a carrier, an IAP endpoint, a URL fetched in an onchange) passes here
  and fails there. Mock the call, as Odoo's own tests do.
- **What runbot will not see.** Runbot tests the pushed commit; odoo-ci runs your checkout. A run
  warns about files in your module folders that are not committed, in three groups: "breaks
  runbot's install" (a file in the manifest's `data`/`demo`, a `.py` an `__init__.py` imports, a
  module a committed module depends on), "runbot's tests differ" (a test file, an asset, a module
  nothing depends on) and "not seen". `git add` them (`git add -f` if `.gitignore` hides them), or
  run `odoo-ci run --committed` to test exactly the `HEAD` commit. The summary's base line also says
  `2 commits not pushed (origin/…)` or `branch not pushed`: runbot has not built those commits yet.
  `odoo-ci doctor` has the same check (`client files`).

## Baselines
To label failures, odoo-ci runs the full test suite of your base branch (e.g. `origin/staging`) in
the background whenever the Odoo sources or the base commit change. A baseline that
ended in error, or that you cancelled, is not queued again for 6 hours (`odoo-ci status` lists it, mode
`baseline`, with its error): `odoo-ci baseline run` starts one now.

### Two lanes: your runs and background baselines at the same time
The daemon has two lanes, one run each, and they run at the same time:
- the **foreground** lane runs your runs (`odoo-ci run`, the hook's runs, a manual `odoo-ci baseline run`,
  and the quick base-branch checks of your failures, which go first) with `workers` workers;
- the **background** lane runs the baselines odoo-ci queues itself, with `background_workers` workers
  (default 2), at the lowest priority (`nice 19`, `ionice -c3`, and the kernel's out-of-memory killer picks
  them first). A background baseline starts at once, beside your runs; it does not stop when you start a run,
  and your run does not wait for it. `odoo-ci status` marks its runs `bg`.

The background lane starts a run (and each of its steps: prepare, the workers, the retry) only with
`background_min_available_gb` (default 6) of memory available (`MemAvailable`); until then the run waits,
`waiting · memory: 4.1 GB available, needs 6 GB`. A run that has started waits at most 30 min for memory,
then stops (`stopped: memory low for 30 min …`); `daemon stop --when-idle` does not wait for it. If available memory stays below
`background_stop_available_gb` (default 2) for 30 s, the background run is cancelled (`stopped: memory low
…`) and queued again at the next trigger. Its browser retry waits (up to 30 min) until the foreground lane is
idle, so a tour starved of CPU is not stored as a base-branch failure. `ionice` only matters under the BFQ
I/O scheduler; `odoo-ci doctor` warns when `ionice` is missing (`sudo apt install util-linux`).
`odoo-ci daemon status` shows both lanes: `daemon running (pid 123, version …) · foreground: run 183
(tests), 1 queued · background: run 182 (tests, 2 workers), 2 queued`. `odoo-ci daemon restart
--when-idle` waits for both lanes (a running background baseline too).

A background baseline next to a run of yours slows it a little: its processes get almost no CPU while yours
need it, but they take memory. To keep baselines to quiet times, use `background_hours` and
`background_idle_minutes` below; with baselines only at night you can raise `background_workers` up to
`workers`. `scripts/measure_two_lanes.py` measures the slowdown on your machine (see its `--help`).

How many workers: each one is an Odoo process with its own PostgreSQL connection and, for tours, its own
Chrome, and a full run starts its at_install part beside them. The default (a quarter of the cores, at
most 3: 3 on 12 cores, 2 on 8) leaves your machine usable while a full run goes. Fewer workers never
change a result (each worker tests its own copy of the database) and make tours less likely to time out on
a busy machine; they only make a run longer, about in proportion: a full suite measured at 32 min on 5
workers takes about 45 min on 3, 65 min on 2. On a machine that does nothing else, raise `workers` (5 was
the old default). `odoo-ci daemon restart --when-idle` picks up a change.

Until it exists, a quick check reruns just your failures on the base branch.
When the daily fetch moves the Odoo sources, the template and the baseline carry over when the
update touches neither the framework (`odoo/`, outside `addons`) nor a module of your project's
scope: no 10–30 min rebuild for an update of modules you do not use. The run then says "template
carried over from …", and `baseline status` shows `carried_from_snapshot`.
`odoo-ci baseline status` shows it (and, for a pending one, its lane and why it waits); `odoo-ci baseline
run` queues one now. Turn background baselines off with `background_baselines = false` in `[general]`, or
keep them to quiet times: `background_hours = "20:00-07:00"` (local time; a queued baseline waits for that
window) and `background_idle_minutes = 30` (it starts only once the foreground lane has had nothing queued or
running for 30 minutes). Both only decide when a background baseline *starts*: one that has started is not
stopped when the window closes.

`odoo-ci baseline run` is yours: it runs in the foreground lane with all workers, ignores those windows,
waits only for your runs queued before it, and replaces a background baseline that has not started yet.
When the project's background baseline is already running, you choose:
- `odoo-ci baseline run --keep` (the default): queue nothing; the running baseline gives the labels.
  `--follow` follows it.
- `odoo-ci baseline run --replace`: cancel it (its work so far is lost) and run one in the foreground now.
- Without a flag, in a terminal, it asks (`r replace / k keep [k]`), showing the running baseline's
  progress and about how long it has left; without a terminal (or with `--json`) it keeps, and says how to
  replace it.

The config keys, in `[general]`:

```toml
workers = 3                         # foreground lane workers; 1 or more (default: a quarter of the cores, at most 3)
background_workers = 2              # background lane workers; 1 or more, at most `workers`
background_min_available_gb = 6     # start a background run or process only with this much MemAvailable
background_stop_available_gb = 2    # below this for 30 s, cancel the running background run (< the start gate;
                                    # unset with a start gate of 2 or less: half the start gate)
background_hours = "20:00-07:00"    # optional: start background baselines only within these hours
background_idle_minutes = 30        # optional: ... only after 30 min with nothing in the foreground lane
```
A baseline failure that the base branch did not have before the last Odoo update (same base commit,
older sources) says "red on the base branch since the Odoo update (odoo a → b)": not yours, but a
standard change broke the client code (or a standard bug).

## Per-repo settings
Optional, in `<repo>/.odoo-ci.toml`:

```toml
base_branch = "staging"         # default: origin/staging, then origin/<version>, origin/main, origin/master
                                # "staging" means origin/staging; "upstream/staging" is used as given
modules = ["psae_x", "psae_y"]  # default: installable modules at the repo root
exclude_modules = []
demo = false                    # default: the Odoo version's own default
submodules = false              # runbot does not mount client submodules; true if yours does (found up to 3 levels deep, e.g. odoo-ps/psae-internal)
hook = "warn"                   # pre-push hook: "block" refuses a push with failures of yours; default: config.toml's [general] hook, else "warn"
```

## Pre-push hook and dashboard
- `odoo-ci hook install` adds a git pre-push hook to the repo (in `core.hooksPath` if you set one).
  Each `git push` then runs a fast run of `HEAD`, as runbot will build it, and waits for its labels.
  - With `hook = "warn"` (the default) it prints the summary and the push goes.
  - With `hook = "block"` (in `.odoo-ci.toml`, or `[general] hook` in `config.toml`), failures that
    are yours or may be (`new`, `changed`, not labelled yet) stop the push, and so does a run in
    error that has failing results (e.g. a module that does not install).
  - Failures of the base branch and warnings never block. Neither does odoo-ci being down or failing
    itself, a run (or its labels) still going after `hook_timeout` (`[general]`, 1800 s), nor a push
    of another branch than the checked-out one (odoo-ci tests `HEAD`): the push goes, with a warning.
    A repo odoo-ci does not know (no Odoo version, no base branch) is skipped.
  - Skip it once: `git push --no-verify` or `ODOOCI_HOOK=off git push`.
  - `odoo-ci hook uninstall` removes it. An existing pre-push hook is never replaced without
    `--force`, which keeps a copy as `pre-push.odoo-ci-backup`. A `core.hooksPath` set in your
    global git config also needs `--force`: a hook there runs in every repository.
- `odoo-ci dashboard` opens `http://127.0.0.1:<daemon port>/`:
  - every project's runs, newest first;
  - a run's failures grouped by label, and its WARNING lines;
  - one failure, with the base branch's error for a `changed` one.

  It refreshes while a run is going. It only reads.

## Troubleshooting
Run `odoo-ci doctor` first: each line below is one of its checks.
- **config**: no config (`odoo-ci config init`, then `odoo-ci doctor`), or one that does not
  parse or has a value of the wrong type: fix the line doctor names, or rewrite it with
  `odoo-ci config init --force`.
- **postgres**: cannot connect, or your role cannot create databases. Start PostgreSQL, set
  `[postgres]` host/port/user, or `ALTER ROLE <you> CREATEDB` as the postgres user.
- **<version> odoo / enterprise / design-themes**: the path is not a git checkout, or lacks its
  tracked branch. Fix the path, or `git -C <path> fetch origin`.
  No enterprise source is a FAIL (runbot always has enterprise): clone it, the fix has the command.
  A configured design-themes warns (runbot does not mount it): remove it unless your runbot has it.
- **`sources fetch` fails with "Permission denied (publickey)"** (or a hint about the SSH agent): the
  daemon fetches over SSH without prompts, so it needs a key from an agent. Start your agent and
  `ssh-add`, then `odoo-ci daemon stop` (the next command starts a daemon that sees the agent) and
  `odoo-ci sources fetch` again. A fetch that "timed out" hit `fetch_timeout_minutes` (default 15, in `[general]`):
  raise it, or run the `git fetch` it names once yourself. A fetch the daemon lost in a restart shows as interrupted: run it again.
- **venv**: missing, broken, or unlike what runbot installs: packages missing from Odoo's
  `requirements.txt` or runbot's test packages, or at other versions than its pins. Install them
  with the command doctor prints (uv venvs have no pip: `uv pip install --python <venv>/bin/python …`).
- **image packages**: other packages of runbot's image (`aiosmtpd`, `paramiko`, `xmlsec`, …); only
  the tests that need them are skipped here. Runs do not warn about them.
- **requirements**: your repo's `requirements.txt` is not installed in its version's venv; runbot
  installs it for every build.
- **remote** (`<version> <source> remote`): doctor runs `git ls-remote` from your shell, without prompts, for
  each source checkout. Fix the agent (`ssh-add`) or the remote/branch the line names. A remote that passes here
  but fails in `sources fetch` points at the daemon's environment (see **daemon**).
- **chrome**: without Chrome or Chromium, tours are skipped here but run on runbot.
- **data**: the data directory (`~/.local/share/odoo-ci`, or `data_dir` in `[general]`) must be
  writable, with room for templates and run databases.
- **daemon**: "running older odoo-ci code" after an upgrade: `odoo-ci daemon stop`. If it does not
  start, its log is `daemon.log` in the data directory. "running without an SSH agent, unlike this
  shell": the daemon was started from a shell with no agent, so its `sources fetch` over SSH fails;
  `odoo-ci daemon stop` from this shell, and the next command starts a daemon that sees your agent.
- **repo**: the Odoo version of the repo (from the branch name, `.gitmodules` or the manifests)
  must be in the config; run odoo-ci inside the client repo or pass `--repo`.
- **base branch**: the base branch is not in your clone: `git fetch origin`, or set `base_branch`
  in `.odoo-ci.toml`.
- **submodules**: only needed with `submodules = true` in `.odoo-ci.toml`:
  `git submodule update --init`. An uninitialized submodule a client module needs shows under
  **dependencies** instead.
- **dependencies**: a module the client modules depend on is not on the addons path. The message names the
  submodule that provides it, or may provide it, with the command to run. psxrunbot fails the same way, since
  it does not mount submodules: copy the module into the repo, or ask for a psxrunbot trigger dependency.
  Without enterprise, doctor lists what the repo needs beyond odoo and the repo (one line, with the
  `<version> enterprise` check's commands as the fix) instead of explaining each module.

## For AI agents
Every command takes `--json` and prints one JSON object (contract: `docs/cli-json.md`); exit codes
are stable. The skill in `skill/odoo-ci/SKILL.md` teaches the run, failures, fix, rerun loop; copy
it into your agent's skills directory or ship it with psae-ai.

## Command reference
| command | what |
|---|---|
| `odoo-ci run` | queue a run (fast by default) and follow it |
| `odoo-ci watch N` | follow a run |
| `odoo-ci status [N]` | this repo's runs, or one run's summary |
| `odoo-ci failures N` | failures, yours first |
| `odoo-ci failure ID` | one failure in full |
| `odoo-ci results N` | every result |
| `odoo-ci explain N` | why these tests |
| `odoo-ci rerun-failed N` | only the failures |
| `odoo-ci cancel N` | stop a run |
| `odoo-ci baseline status` / `odoo-ci baseline run` | the base-branch reference |
| `odoo-ci sources status` / `odoo-ci sources fetch` | the Odoo sources |
| `odoo-ci daemon status` / `start` / `stop` | the background daemon |
| `odoo-ci config init` | write the config |
| `odoo-ci doctor` | check the setup |

`odoo-ci <command> -h` shows each command's options and examples.
