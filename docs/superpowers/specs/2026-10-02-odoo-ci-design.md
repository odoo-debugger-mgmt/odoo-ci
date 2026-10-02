# odoo-ci — local, change-aware runbot for Odoo PS repos

Status: design approved 2026-10-02 · Author: salm@odoo.com

## Context

PS process now requires a green psxrunbot build before a reviewer is assigned. psxrunbot
installs the client modules **plus their full dependency closure** and runs the tests of
every module in that closure (standard sale/stock/account/... included). That takes ~3h,
so every "push fix → wait → still red" cycle burns hours, and small customizations break
many standard tests.

Goal: a tool every PS dev installs locally that reproduces the runbot verdict much faster
by running **only the tests a change can affect**, lets the dev finish everything in one
sitting, and exposes clean APIs so AI agents can run tests, read failures, rerun and fix.

Success = local fast loop in minutes; "fast run green" ⇒ runbot very likely green, with a
background full run (same scope as runbot) as the safety net before assigning a reviewer;
failures that already exist on the base branch are labelled "not yours" automatically.

Decisions made with the user: local tool packaged for the PS team · hybrid test selection
(static rules day one → execution-traced impact map once a full run exists) · standalone
package with CLI (`--json`) + MCP server · local web dashboard · optional git pre-push
hook · architecture A (local daemon; everything else is a client) · daemon runs full base
runs in the background. Out of v1: talking to real runbot, upgrade-from-dump tests.

## Architecture

New repo `/home/odoo/Dev/odoo-ci` (name tentative), Python ≥3.12, installed with
`uv tool install`. Four clients, one daemon:

```
 CLI (odoo-ci …, --json) ─┐
 MCP server (stdio)  ─────┼──HTTP(localhost)──► odoo-ci daemon (FastAPI)
 git pre-push hook  ──────┤                      ├─ scheduler/queue (interactive > background)
 dashboard (browser) ─────┘                      ├─ planner (scope, selection, sharding)
                                                 ├─ DB manager (templates, clones, GC)
                                                 ├─ worker pool → odoo processes in project venv
                                                 │     via bootstrap.py (stdlib only)
                                                 └─ SQLite store (~/.local/share/odoo-ci)
```

Daemon auto-starts on first CLI/MCP call (pidfile + port file), like cc's daemon.

## Components

1. **Project resolver** — repo path → Odoo version (branch prefix `18.0-…`, else
   `.gitmodules` branch, else manifest `version`), odoo/enterprise/themes paths + venv
   (read from `~/Dev/odools.toml` profiles produced by `tools/odools-sync`, overridable in
   `~/.config/odoo-ci/config.toml`), addons path = configured dirs + repo root + submodules
   (same rule as `psae-ai/scripts/odoo-dev`). Optional per-repo `.odoo-ci.toml`: base
   branch, extra/excluded modules, demo-data flag, excluded tests.
2. **Scope builder** — installable client modules → transitive `depends` closure +
   triggered `auto_install` modules (manifest AST parse, cached per Odoo/enterprise SHA).
   This closure is the "full run" scope = runbot scope.
3. **Static index** (per version + SHA, cached) — AST scan of all addons: model
   ownership (`_name`/`_inherit`), test classes per module with tags (`@tagged`,
   `tests/__init__.py` imports), view inheritance (`inherit_id`).
4. **Selector** (hybrid)
   - Diff = working tree (incl. uncommitted) vs merge-base with base branch.
   - Changed lines → enclosing functions / class bodies (AST of old+new file); XML/CSV →
     touched models/views; manifest changes → scope change.
   - *Static rules:* all tests of changed modules + client modules depending on them;
     post_install tests of closure modules that define/inherit the touched models;
     widening rules for high-blast-radius changes (create/write/unlink/compute override,
     new required field, ACL/record-rule, manifest deps) → model-wide.
   - *Traced map (when available):* tests whose recorded trace hit a changed function or
     touched model; new code with no history falls back to static rules. Union of both.
   - If the selection exceeds a threshold (default >60% of scope, configurable) → recommend `full`.
   - Every selection stores an **explanation** (test ← reason) for humans and AI.
5. **DB manager** — template DB per key (version, odoo SHA, enterprise SHA, closure,
   base commit of repo+submodules): installs the closure at base revision without tests,
   saved as `odooci_tpl_<hash>` + filestore. Run = clone template (`CREATE DATABASE …
   TEMPLATE`, filestore `cp --reflink=auto`) → *prepare* (`-u` changed modules, `-i` new
   ones, runs selected at_install tests) → clone prepared DB once per worker. LRU GC of
   `odooci_*` DBs/filestores with a disk cap.
6. **Worker pool** — N workers (default `min(cores/2, 6)`), each own DB clone and unique
   `--http-port` (HttpCase/tours). Shards by test class using historical durations
   (longest-first). Each runs `venv/python bootstrap.py <odoo args> --test-tags <spec>
   --stop-after-init`. Interactive runs preempt background ones.
7. **bootstrap.py** — injected into the project venv's python; patches Odoo's test result
   class to stream NDJSON events (start/pass/fail/error/skip, duration, traceback, captured
   log tail) and, when tracing is on, records per test: executed code objects via
   `sys.monitoring` (PY_START, disabled per code object after first hit → near-zero cost)
   and models accessed via an `Environment.__getitem__` hook. No log parsing.
8. **Scheduler & background jobs** — queue with priorities. Background jobs: **full base
   run** in a dedicated git worktree (`~/.local/share/odoo-ci/worktrees/<repo>@<sha>`, never
   touching the dev's checkout) when the base branch gets new commits (periodic `git fetch`)
   or the Odoo/enterprise SHA changes; traced, so it refreshes the impact map, the duration
   history and the **baseline** (known failures). Concurrency cap + quiet-hours config.
9. **Classifier** — every failure is labelled: `new` (yours), `baseline` (also fails on
   latest base full run at same Odoo SHA → "not yours", exception #1 candidate), or
   `flaky` (auto-retried once on a fresh clone and passed). Optional precise check: rerun
   just the failing tests on a base-branch worktree.
10. **Store** (SQLite): projects, runs (mode, SHAs, selection explanation, status),
    test_results (module, class, method, status, duration, traceback, log excerpt,
    classification), templates, impact_map (test → functions/models), baselines.
    Full logs per worker on disk.

## Interfaces

- **CLI**: `odoo-ci run [--fast(default)|--full|--failed|--module M|--tags T] [--wait] [--json]`,
  `status`, `results <run>`, `failure <test>`, `explain <run>`, `baseline [--now]`,
  `cancel`, `daemon start|stop|status`, `hook install [--block]`, `gc`.
- **MCP tools** (thin wrapper over the daemon API; async-friendly): `run_tests(repo, mode,
  modules?, tags?)` → run_id; `wait_for_run(run_id, timeout)`; `get_run(run_id)` (summary
  + counts by classification); `list_failures(run_id, classification?)`;
  `get_failure(test_id)` (traceback, log excerpt, test source location, the changed code
  it hit, baseline status); `rerun_failed(run_id)`; `explain_selection(run_id)`;
  `cancel_run(run_id)`; `baseline_status(repo)`.
- **Dashboard** (FastAPI + Jinja + htmx, no JS build): projects → runs per branch → run
  page (live progress, filterable tests, tracebacks, labels, selection explanation,
  rerun buttons), baseline/template status.
- **pre-push hook**: runs `--fast --wait`, prints summary; warns by default, blocks with
  `--block`.

## Error handling

Install/upgrade failure in prepare → run fails with the install traceback as the single
"failure" (that is what runbot shows too). Worker crash/timeout → its unfinished classes
are marked `error` and requeued once. Missing Chrome for tours → those tests `skipped`
with a clear reason. Stale Odoo checkout (last commit older than 7 days, configurable) → warning on
every run, recorded SHAs shown. Daemon restart → interrupted runs marked `aborted`.

## Fidelity items to verify first (spike before building selection)

Get one real psxrunbot build log and confirm: exact module list (closure + auto_install),
demo data on/off per version, test tags used, at_install vs post_install handling. Also
verify per version (16–19) that post_install tests run on an existing DB with `--test-tags`
and no `-u`. Odoo 15 is out of scope (its venv is Python 3.14).

## Delivery phases (each usable on its own)

1. Resolver, scope, template/clone, single worker, bootstrap NDJSON, SQLite, CLI with
   `--full/--module/--tags/--failed`, daemon + queue.
2. Parallel sharding + MCP server.
3. Static selector + `explain` (fast mode becomes default).
4. Dashboard + pre-push hook.
5. Background base runs, baseline classification, flaky retry.
6. Tracing in bootstrap → impact map → hybrid selection.

## Assumptions (not yet confirmed)

- "Done" = fast run green ⇒ runbot very likely green; the full run is the guarantee.
- Uses the developer's existing Odoo/enterprise checkouts and local Postgres; the tool
  never pulls or modifies those checkouts, it only records their SHAs and warns when stale.
- Supported Odoo versions: 16.0–19.0.
- Runbot parity is checked by comparing one full local run with
  one real runbot build on the same commit.

## Verification

- Unit: scope closure, version detection, diff→function mapping, selection rules, sharding.
- Integration: fixture client repo (based on `~/Dev/custom/estate`) against real Odoo 18:
  template build, clone, `-u`, parallel run, NDJSON results, failure classification.
- End-to-end: `psae-al-gheena-pharma` (18.0): full run vs runbot result on the same commit
  (same failures), then an intentional breaking change → fast run selects and catches it in
  minutes; MCP driven from Claude Code (`run_tests` → `list_failures` → fix → `rerun_failed`).
