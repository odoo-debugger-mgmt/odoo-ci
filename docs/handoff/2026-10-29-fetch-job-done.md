# Handoff 2026-10-29: setup-flow part A (fetch as a background job) built

Previous: `2026-10-29-setup-flow-next.md`. Plan: `docs/superpowers/plans/2026-10-29-fetch-job.md` (executed
subagent-driven, a review after each task, then a whole-branch review and one fix wave). Spec section A:
`docs/superpowers/specs/2026-10-29-setup-flow-design.md`.

## What is on branch `fetch-job` (not merged, not pushed)
- `gitutil.fetch` fails fast: no prompts (`GIT_TERMINAL_PROMPT=0`, empty askpass), ssh `BatchMode=yes
  ConnectTimeout=20` appended to the user's own ssh command (`GIT_SSH_COMMAND`, `core.sshCommand`, `GIT_SSH`),
  `LC_ALL=C`, stdin `/dev/null`, a per-call timeout (SIGTERM to git's process group, then SIGKILL). Errors carry an
  auth hint (no SSH agent, no prompt possible, unknown host key) and a timeout hint (`fetch_timeout_minutes`).
- `daemon/fetchjob.py` `FetchJobs`: one job in `meta` (`fetch_job`), sources in parallel (`fetch_parallel`, default
  3), one at a time per git common dir (worktrees of one clone), per-source state, `interrupted` after a restart;
  `last_fetch_results` merged per group (sources vs client repos).
- Daemon: `POST /sources/fetch` starts or joins the job and returns at once; `GET /sources/fetch`; `GET /sources`
  has `fetch`. The daily tick shares the job: it skips the sources while one runs, and fetches client repos with the
  timeout.
- Client: a timeout says "busy" (health answers) or "not responding" (pid from daemon.json, `kill <pid>` hint).
- CLI `odoo-ci sources fetch`: one line per repo as it finishes, exit 0/1/2/130, `--no-wait`, `--json` (the job,
  `results` kept; `started` with `--no-wait`); a clear error against a daemon running older code. `sources status`
  shows a running or interrupted fetch. Docs: `docs/cli-json.md`, `docs/guide.md` (both new keys).
- Tests: 753 passed, 34 skipped (unit + PostgreSQL; real Odoo not needed for this part).

## Decisions taken during execution (check these)
- The "not responding" hint says `kill <pid>`, not the spec's `odoo-ci daemon stop`: `daemon stop` cannot reach a
  hung daemon (its health check times out, it prints "daemon not running"). Spec and plan copy updated.
- A timeout keeps the spec's "timed out after 15 min" and adds a hint naming `fetch_timeout_minutes`.
- `fetch_error_text` (fetchjob.py) formats every fetch error, for the job and the tick alike.
- The CLI's `sources fetch` was broken between commits c3c431f and 6d1ddc0 (the POST shape changed one task before
  the CLI); only a bisect of this branch would meet it.
- Added from the final review: git < 2.31 grouping, `LC_ALL=C`, SIGTERM first, a real-fetch job test, `started`
  in `--no-wait` JSON, the old-daemon message.

## Not done yet
- **Manual check outside the sandbox** (plan Task 6), by the user:
  `uv tool install --managed-python --python 3.12 /home/odoo/Dev/.other/odoo-ci --reinstall`, `odoo-ci daemon stop`,
  then `odoo-ci sources fetch` (expect one line per source, exit 0), then `odoo-ci daemon stop && env -u
  SSH_AUTH_SOCK odoo-ci sources fetch` (expect each ssh source `failed: … the daemon has no SSH agent …` within
  ~20 s, exit 1), then `odoo-ci daemon stop` again.
- Merge `fetch-job` into main (and push) when the user says so.
- Deferred minors: `docs/backlog.md` "Fetch job (2026-10-29 review)".

## Next
Part D (missing dependencies explained, submodules) with superpowers:writing-plans, then C, B, E (order in the
previous handoff). Other pending items: `2026-10-29-setup-flow-next.md` "Other pending items".
