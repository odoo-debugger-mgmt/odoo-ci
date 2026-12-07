---
name: odoo-ci
description: Run, read and fix Odoo tests locally with odoo-ci, the local change-aware psxrunbot. Use in an Odoo PS client repo when asked to run tests, check whether runbot will be green, investigate failing Odoo tests or tours, or before requesting a PR review. Not for writing new tests (see odoo-tests).
---

# odoo-ci: the local runbot loop

`odoo-ci` runs the same kind of tests as psxrunbot (the client modules plus every module they
depend on) on this machine, from a cached database, in parallel. Always pass `--json` and
parse the output; the shapes are in `docs/cli-json.md` of the odoo-ci repo.

## In a sandboxed agent shell

- Run `odoo-ci` commands outside the sandbox. They start and reach a daemon that writes under
  `~/.local/share/odoo-ci` (inside Claude Code's sandbox: `Read-only file system: …/daemon.log`).
- The sandbox gives `$TMPDIR` another path than an unsandboxed shell: `--json` output an
  unsandboxed `odoo-ci` command saves there is not where the next sandboxed command looks. Pipe it
  (`odoo-ci status N --json | jq …`) in the same command, or save it under the repo or `~/Dev`.

## The loop

1. `odoo-ci run --json` (run it inside the client repo). Default mode `fast`: only the tests
   the change can affect (uncommitted work included). Returns `{"run_id": N}` at once.
   `odoo-ci explain N --json` says why each test was selected.
2. `odoo-ci status N --json` until `status` is `passed`, `failed`, `error`, `cancelled` or
   `aborted`. Poll every 30–60 s. The first run of a project builds a template database and
   can take 10–30 minutes. If your shell allows long commands, `odoo-ci run --wait --timeout 3000 --json` does both.
3. `failed`: read the run's `labels`. Labels arrive after the run: while `labels` has
   `unlabelled`, a quick check on the base branch is still running; poll `odoo-ci status N
   --json` until it is gone, or treat unlabelled failures as yours. Then
   `odoo-ci failures N --label new --json` lists the failures that are yours,
   `odoo-ci failures N --label changed --json` the tests that fail on the base branch with
   another error (compare `message` with `base_message`), and
   `odoo-ci failure <result id> --json` gives each one: `message`, `traceback`, `log_tail`,
   `screenshots` (for a tour, open the PNG).
4. Fix the code, then `odoo-ci rerun-failed N --json`: only the failures, a few minutes. Repeat
   until there is no `new` failure and every `changed` failure is fixed or explained.
5. Before saying the work is ready for review: `odoo-ci run --full --json` (same scope as
   runbot, long) must end with no `new` and no `unlabelled` failure, and every `baseline`
   failure must be reported to the user as "already failing on the base branch". Report each
   `changed` failure with both errors (`message` here, `base_message` on the base branch).
   If the run's `uncommitted_files` has an `install` or `tests` entry, runbot will not see that
   file: tell the user to commit it (or commit it if that is your job), or check with
   `odoo-ci run --committed --json`, which tests the `HEAD` commit as runbot does.

## Reading results

- Run `status` `error`: the run itself failed (install or upgrade error, crash, timeout). Read
  `error` on the run and the result whose `test_id` is `install`. No test ran; fix this first.
- A `test_id` starting with `log:` is an ERROR log line outside an assertion. Runbot fails on
  these too. `klass` and `method` name the test that was running, if any.
- A `test_id` `stderr` is a traceback Odoo printed without logging it (a dying thread). Runbot
  fails on these too. It names no test; read its `traceback`.
- Read the run's `warnings`: uninitialized submodules, errors logged by the base install,
  nothing to run.
- `slower` on the run lists tests that run clearly more SQL queries than on the base branch: a
  performance hint to check (a query in a loop?), never a failure.
- Labels: `new` = yours to fix. `baseline` = the same test fails on the base branch with the
  same error: not caused by this change; report it, do not fix it here.
  `flaky` = a tour or JS suite that failed, then passed on a retry: not caused by this change;
  report it, do not fix it.
  `changed` = the same test fails on the base branch with another error (`base_message`): this
  change may have caused the difference; treat it as yours unless the two errors are clearly
  unrelated to it. `unlabelled` =
  no baseline yet (results without a module, `install` or `stderr`, wait for a full baseline);
  wait a few minutes (`odoo-ci status N --json` shows `labels`) or treat it as yours.
- `log_warnings` on the run, results with `status` `warn`: WARNING lines. Runbot turns the build
  yellow, not red, and they never make `status` `failed`. List them with
  `odoo-ci results N --status warn --json`; fix the `new` ones that come from the user's modules.
- A fast run warning that the selection covers most of the scope: run `--full` instead.

## Rules

- Never say tests pass without a run whose `status` is `passed`; quote its run id.
- Do not edit Odoo or enterprise source to make a test pass. If a failure looks like a bug in
  standard Odoo, tell the user instead of working around it.
- Do not start several runs at once; your runs are queued one at a time (a background baseline may run
  beside them: it does not slow the queue).
- A run with `reused_from` set copied the results of an identical earlier run: they are as valid as a
  fresh run's. To check a failure you think is flaky, use `odoo-ci run --no-reuse` or `rerun-failed`.
- Do not install or remove the pre-push hook (`odoo-ci hook install`) yourself: it changes how
  the user's pushes behave. Suggest it to the user instead.
- `--wait` exit codes: 0 passed, 1 failed, 2 error or cancelled, 3 still running at `--timeout`.

## Other commands

- `odoo-ci run --module NAME --module NAME2 --json`: tests of these modules.
- `odoo-ci run --tags "/module:Class.test_method" --json`: an exact Odoo test-tags spec.
- `odoo-ci run --failed --json`: rerun the failures of this repo's latest finished run.
- `odoo-ci cancel N`, `odoo-ci sources status --json`, `odoo-ci daemon status`.
- `odoo-ci baseline status --json`: is there a baseline for the current sources; a pending one has `lane` and
  `held` (why a background baseline waits: `background_hours`, `background_idle_minutes`, `memory`,
  `foreground_busy`; null when it does not). Labels wait for it: tell the user why rather than waiting hours.
- `odoo-ci baseline run --json`: run one now in the foreground. If the project's background baseline is
  already running, it is kept (`"kept": <id>`: it gives the labels; follow that run) unless you pass
  `--replace`, which throws its work away: only with the user's go-ahead.
- `odoo-ci doctor --json`: when a run fails with a setup error (no config, PostgreSQL, a venv, the
  daemon): each failing check has a `fix`; tell the user, do not change their machine yourself.
