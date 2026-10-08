# odoo-ci phase 7: CLI experience (design)

Parent spec: `2026-10-02-odoo-ci-design.md` ("Delivery phases", item 7). Approved in conversation
on 2026-10-08: approach "a rendering layer plus focused modules", two plans (7a, 7b).

## Goal
The CLI is for two kinds of people, equally:
- **teammates adopting it**, who never read the code. Success: they get from install to a first
  fast run and the failures that are theirs using only `-h`, `odoo-ci doctor` and `docs/guide.md`;
- **regular users**, running the run → read → fix → rerun loop daily. Success: each view answers
  their question at once (did it pass, what is mine, why is it slow, what next) without a second
  command.

What each view *says* matters more than how it looks: the information comes first, styling only
makes it faster to read.

## Constraints
- `--json` output, its fields and the exit codes do not change (`docs/cli-json.md`): agents and the
  skill keep working. Fields may be added (one is: `queue`, below).
- Human output is not a contract and may change.
- Human output is rich when stdout is a terminal, plain text otherwise or when `NO_COLOR` is set.
  Colour never carries meaning alone: every status also has a word or symbol (✓ ✗ ! ·).
- Commands keep working without a daemon where they can (`doctor`, `config init`, `-h`).

## Information principles (every view)
1. **The verdict first.** The first line says what happened and whether anything is yours to fix.
2. **Yours, not yours, unknown** are always separate: `new` (yours), `baseline` (also failing on
   the base branch: not yours), `unlabelled` (still being checked). Never one mixed count.
3. **Ids next to everything you can open** (run ids, result ids), so the next command can be typed.
4. **End with the next command**, with real ids: `next: odoo-ci failure 345`.
5. **Explain waiting**: queue position and what is running, template builds ("first run on these
   sources: 10–30 min"), labelling in progress.
6. **Human units**: ages ("3 min ago"), durations ("6m12s"), short shas; never epochs.
7. **Summaries over dumps**: long lists are grouped and counted; `--all` shows everything.

## Views (7a)

### `odoo-ci run` (follows the run in a terminal)
In an interactive terminal without `--json`, `run` follows the run until it ends, then prints the
run summary and exits like `--wait` (0 passed, 1 failed, 2 error/cancelled). `--detach` returns at
once. Ctrl-C detaches: the run keeps going; the CLI prints how to follow or cancel it and exits
130. Without a terminal, or with `--json`, `run` behaves as today (queue and return; `--wait`
blocks). `odoo-ci watch N` follows any run the same way.

```
run 42 · fast · psae-aimshee 18.0 · base @ 1a2b3c4 · with uncommitted changes
selected 35 of 699 test classes (5%) · why: odoo-ci explain 42
⠙ queued · 1 run ahead (run 41 fast psae-sharjah, running) · last fast run here took 6m12s   0:12
⠙ building the template database (first run on these sources: 10–30 min)                    3:40
⠙ preparing: installing/updating the changed modules                                          4:02
⠙ tests · 128 passed · 2 failed · 3 skipped                                                   6:15
  ✗ 345  psae_x:TestFoo.test_bar  AssertionError: 1 != 2
```
- The spinner line is replaced in place; each failure is printed once, permanently, as it arrives
  (result id, test, first message line), so the user can open it before the run ends.
- The selection line appears once the run has a selection (fast runs).
- After the run, while `labels` has `unlabelled`, it keeps following:
  `⠙ checking 2 failures on the base branch (run 43 running)`. Ctrl-C skips the wait. (Run JSON has
  the base commit, not the base branch name: views say "the base branch"; `baseline status` names it.)

### Run summary (end of `run`/`watch`, and `odoo-ci status N`)
```
✗ run 42 failed in 6m40s · fast · psae-aimshee 18.0 · 2 min ago
  133 tests: 128 passed · 2 failed · 3 skipped
  yours (new) 1
    ✗ 345  psae_x:TestFoo.test_bar          AssertionError: 1 != 2
  not yours (baseline: also failing on the base branch) 1 · odoo-ci failures 42 --label baseline
  ! the selection covers 64% of the scope's test classes: --full takes about as long
  next: odoo-ci failure 345, fix, then odoo-ci rerun-failed 42
```
- Passed: `✓ run 42 passed in 6m40s …` and the counts; `next:` only when useful (e.g. a fast run
  before review: `odoo-ci run --full`).
- Error: the cause first (`✗ run 42 error after 2m10s: module psae_x could not be installed`), the
  `install` result with its first message lines, `next: odoo-ci failure 340`.
- Running/queued: the same lines as the follow view, without the spinner.
- New failures list up to 10, then `… 14 more: odoo-ci failures 42 --label new`.

### `odoo-ci status` (this repo's runs)
```
psae-aimshee (18.0) · base origin/staging
   id  when         mode      status    took    result
   42  2 min ago    fast      failed    6m40s   1 new · 1 baseline
   41  1 h ago      full      passed    31m02s  1 412 passed
   40  1 h ago      baseline  passed    29m55s  (base branch) 80 failing
```

### `odoo-ci failures N` (grouped)
New first, then unlabelled, then baseline. Baseline is collapsed to its count unless
`--label baseline` or `--all`. Each line: result id, test, duration, first message line; `log:`
results say "error logged outside an assertion (during Class.method)"; `install` results say
"install/update failed". Ends with `next: odoo-ci failure <first new id>`.

### `odoo-ci failure ID`
Header: test, status, label in words ("yours: does not fail on the base branch"), run, worker,
duration. Then the message, the traceback (frames inside the client repo highlighted, Odoo frames
dimmed), the log tail, screenshot paths. Ends with `rerun just this: odoo-ci run --tags
/module:Class.method`.

### `odoo-ci explain N` (grouped by rule)
```
run 42 · fast · 35 of 699 test classes (5%)
  changed modules, run whole        psae_x, psae_y · their client dependents: psae_z
  classes using a changed model     25
      account.move   18  ← psae_x/models/account_move.py: action_post() override in AccountMove
      sale.order      7  ← psae_x/views/sale.xml: view view_order_form
  high-impact changes               6
      res.partner     6  ← psae_x/models/partner.py: write() override in ResPartner
  standard checks                   TestInvisibleField (views), TestEveryModel, TestModelDeprecations (models)
  browser tests (assets changed)    0
  not selected: only your code uses them
      res.partner  own field x_note, own method _x_label()
  every class with its reasons: odoo-ci explain 42 --all
```
Groups come from the reason texts the selector already writes (stable prefixes: "changed in this
branch", "client module depending", "newly in scope", "uses …, changed in", "high-impact change",
"checks every view/model/settings model", "browser test").

### Other views
- `baseline status`: the base ref and commit, the baseline run with its age, duration and failing
  count, any pending baseline and its state.
- `sources status`: per version, each repo's branch, short sha and path; "fetched 3 h ago" (not an
  epoch), and any failed fetch with its message.
- `results N`: a table (id, status, label, test, duration, message), same name rules as `failures`.

### Errors that say what to do
Every error prints `odoo-ci: <what went wrong>` and, when known, `  fix: <what to do>` on stderr
(exit code unchanged). `OdooCiError` gains an optional `hint`; the daemon returns it with the error
(`{"detail": …, "hint": …}`) and the client re-raises it. Covered at least: no config (`odoo-ci
config init`), daemon cannot start or be reached (the log path, `odoo-ci doctor`), a version not
in the config, a path outside a git repo, no finished run for `--failed`, a daemon older than the
CLI (`odoo-ci daemon stop`; the next command starts the new one).

### Help, examples, completion
- `-h` and `--help` on every command and group.
- Every command's help has an "Examples" epilog with 1–3 real invocations; the top-level help ends
  with "New here? `odoo-ci doctor`, then docs/guide.md".
- Shell completion on (`odoo-ci --install-completion`), completing run ids (recent runs of this
  repo, only when the daemon answers within 0.5 s) and `--label` values.

### Daemon addition
Run JSON gains `queue`: `null` unless queued; else `{"ahead": N, "running": <run id> | null}`,
where `ahead` counts the queued runs that start before this one (interactive before background,
then by id) and `running` is the run in progress. Documented in `docs/cli-json.md`.

## Setting it up (7b)

### `odoo-ci doctor [--repo PATH] [--json]`
Runs locally (works when the daemon is broken). Each check: ✓ ok, ! warning, ✗ failure, a detail
line, and a `fix:` line for anything not ok. Exit 1 if any check fails.
- The config file exists and parses, with its versions. (odoo-ci's own Python lacking `sqlite3` is
  caught earlier, by the entry point guard below: nothing of odoo-ci can import without it.)
- PostgreSQL: can connect and create databases.
- Per configured version: each source path exists, is a git repo and has its tracked branch; the
  venv's python runs; runbot's test packages are installed (websocket-client, phonenumbers,
  pdfminer.six; for 16.0 `setuptools<81`); fix lines use `uv pip install --python …` when the
  venv has no pip.
- Chrome/Chromium is found (tours).
- The data directory is writable, with free disk space reported.
- The daemon: running or not, and its version against the CLI's.
- With `--repo` (default: the current directory when it is in a git repo): the project resolves
  (version, base branch found, client modules found), submodules are initialized.

`--json`: `{"ok": bool, "checks": [{"name", "status", "detail", "fix"}]}` (added to the contract).
An entry point guard turns a missing `_sqlite3` into one readable line before any import fails.

### Guided `config init`
- `--from odools.toml` keeps today's behaviour, and is still the default when that file exists.
- Otherwise it detects the usual layout under `~/odoo-dev`, `~/Dev`, `~/src` (or `--root PATH`,
  repeatable): `odoo-<v>`, `enterprise-<v>`, `design-themes-<v>`, `venv-<v>` for 16.0–19.0. It
  prints what it found per version, writes a commented config, then runs doctor's config checks.
- Re-running with an existing config adds only versions that are missing from it (never edits
  existing sections) and says what it added; `--force` rewrites as today.

### `docs/guide.md` and README
- README: one screen (what it is, install, five commands, links to the guide and contract).
- Guide sections: what it does · install and set up (`config init`, `doctor`) · the daily loop ·
  reading results (labels, `explain`, `log:` and `install` results, warnings) · baselines ·
  per-repo settings · troubleshooting (one entry per doctor check) · for agents (`--json`, the
  skill) · command reference.
- The doc test that checks mentioned commands exist covers the guide too.

## Architecture
- `ui.py`: the console (TTY and `NO_COLOR` aware), formatters (ages, durations, shas, test names,
  status symbols), and one render function per view, each taking plain dicts (the JSON shapes) and
  writing to a console. No HTTP, no daemon.
- `follow.py`: the follow loop (`watch`, `run`): polls the run and its failures through the
  client, drives a progress line from `ui`, handles Ctrl-C.
- `doctor.py`: check functions returning `Check(name, status, detail, fix)`; no printing.
- `layout.py`: detects source/venv layouts for `config init`.
- `cli.py`: command wiring only: arguments, client calls, `--json` vs `ui` rendering.
Tests render views into `Console(record=True, width=100, no_color)` and compare text; the follow
loop runs against a fake client yielding run states; doctor checks use tmp dirs and fakes, plus
one PostgreSQL test.

## Out of scope
A full-screen TUI or dashboard (phase 4); "% done" (the number of tests is not known in advance);
changing JSON meanings; translations.
