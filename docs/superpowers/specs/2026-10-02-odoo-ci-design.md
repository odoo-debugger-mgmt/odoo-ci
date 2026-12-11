# odoo-ci — local, change-aware runbot for Odoo PS repos

Status: design in review (rev 2, 2026-10-02) · Author: salm@odoo.com

## Context

PS process now requires a green psxrunbot build before a reviewer is assigned. psxrunbot
installs the client modules **plus their full dependency closure** and runs the tests of
every module in that closure (standard sale/stock/account/... included). That takes ~3h,
so every "push fix → wait → still red" cycle burns hours, and small customizations break
many standard tests.

Goal: a tool every PS dev installs locally that reproduces the runbot verdict much faster
by running **only the tests a change can affect**, lets the dev finish everything in one
sitting, and gives AI agents a clean way to run tests, read failures, rerun and fix.

Success = local fast loop in minutes; "fast run green" ⇒ runbot very likely green, with a
full run (same scope as runbot) as the safety net before assigning a reviewer; failures
that already exist on the base branch are labelled "not yours" automatically.

Decisions made with the user:
- Local tool, packaged for the PS team; standalone Python package.
- Hybrid test selection: static rules from day one → execution-traced impact map once a
  full run exists for the project.
- AI interface = the CLI with `--json` output + an `odoo-ci` skill shipped in psae-ai.
  **No MCP server** (agents in Claude Code / Codex / Gemini / Cursor all have a shell; MCP
  can be added later as a thin wrapper if a shell-less client ever needs it).
- Local web dashboard; optional git pre-push hook.
- Architecture: one local daemon; CLI, hook and dashboard are its clients.
- Odoo/enterprise/themes source repos are configured per version with a tracked branch;
  the daemon fetches them daily; a change in source (or in a project's base branch)
  invalidates that project's cache and triggers a background full run.

Out of v1: talking to the real runbot, upgrade-from-client-dump tests, MCP server.

## Terms

- **Project** — one client repo on disk (e.g. `~/Dev/custom/psae-al-gheena-pharma`)
  including its submodules (`psae-internal`). Branches are not projects: every run is
  "project X, working tree at commit Y, compared to base branch Z".
- **Scope** — the project's installable modules + their transitive `depends` + the
  `auto_install` modules they trigger. A **full run** runs every test in the scope (=
  runbot). A **fast run** runs the selected subset.
- **Source snapshot** — for one Odoo version: the exact commits of odoo, enterprise and
  design-themes the tool runs against.
- **Baseline** — the result of a full run of a project's base branch on one source
  snapshot. Always per project (installed modules and merged client code change which
  tests fail), never shared between projects.

## Architecture

New repo `/home/odoo/Dev/odoo-ci` (name tentative), Python ≥3.12, installed with
`uv tool install`.

```
 CLI (odoo-ci …, --json) ─┐                      odoo-ci daemon (FastAPI, localhost)
 git pre-push hook  ──────┼──HTTP(localhost)──►  ├─ source manager (fetch, worktrees, change detection)
 dashboard (browser) ─────┘                      ├─ scheduler/queue (interactive > background)
 AI agents use the CLI                           ├─ planner (scope, selection, sharding)
                                                 ├─ DB manager (templates, clones, GC)
                                                 ├─ worker pool → odoo processes in project venv
                                                 │     via bootstrap.py (stdlib only)
                                                 └─ SQLite store (~/.local/share/odoo-ci)
```

The daemon auto-starts on the first CLI call (pidfile + port file), like cc's daemon.

## Components

1. **Project resolver** — turns "I'm in this folder" into everything needed to start
   Odoo, so `odoo-ci run` works with no arguments and agents can't pass wrong flags:
   Odoo version (branch prefix `18.0-…`, else `.gitmodules` branch, else manifest
   `version` — branches like `4828617-record-rules-salm` have no prefix), venv, source
   snapshot for that version, addons path (source exports + repo root; client submodules
   only with `submodules = true`, because runbot does not mount them — Step 0), base branch
   (default `staging`, overridable).
   It is also the cache key root: nothing cached for one project leaks into another.
   Optional per-repo `.odoo-ci.toml`: base branch, extra/excluded modules, demo-data flag,
   `submodules`. Per-version `exclude_tests` (runbot's known-broken tests; built in for
   18.0) live in config.toml. A run warns when the project venv lacks runbot's test-only
   packages (`websocket-client` — without it Odoo skips every tour and JS suite —,
   `phonenumbers`, `pdfminer.six`).
2. **Source manager** — config lists, per version, the source repos (odoo, enterprise,
   design-themes) by path + tracked branch (e.g. `origin/18.0`); defaults imported from
   `~/Dev/odools.toml`.
   - Runs `git fetch` on them daily (only updates remote-tracking refs; never touches the
     developer's checkout or working files).
   - Tests always run from tool-owned exports pinned at the snapshot commit
     (`git archive` into `~/.local/share/odoo-ci/src/<repo>@<sha12>`), so local edits or
     other branches checked out in the developer's Odoo folder never affect results.
     (Exports instead of `git worktree`: same isolation, nothing written inside the
     developer's `.git`, and client submodules export the same way.)
   - Change detection is by commit hash of the tracked branch, not by "a pull happened".
   - It also watches each active project's base branch (e.g. `origin/staging`), fetched
     with the same daily job and on every run.
3. **Scope builder** — manifest AST parse of the closure, cached per snapshot.
4. **Static index** (per version + snapshot, cached) — AST scan of all addons: model
   ownership (`_name`/`_inherit`), test classes per module with tags (`@tagged`,
   `tests/__init__.py` imports), view inheritance (`inherit_id`), tours (`start_tour`
   calls per test).
5. **Selector** (hybrid)
   - Diff = working tree (incl. uncommitted) vs merge-base with the base branch.
   - Changed lines → enclosing functions / class bodies (AST of old+new file); XML/CSV →
     touched models/views; manifest changes → scope change.
   - *Static rules:* all tests of changed modules + client modules depending on them;
     post_install tests of scope modules that define/inherit the touched models;
     widening rules for high-blast-radius changes (create/write/unlink/compute override,
     new required field, ACL/record-rule, manifest deps) → model-wide; an added/changed
     view → `base`'s all-view tests; a changed JS/SCSS/asset file → the `web` JS suites
     (the last two from the Step 0 replay: they took the hit rate from 3/5 to 5/5).
   - As built (Phase 3): rule (b) selects the test classes that mention the model, within modules defining/extending it, not whole modules (Step 0: whole modules explode on common models such as res.company).
   - As built (2026-10): a changed statement of a model class counts for rule (b) only when another module, a mixin or the ORM declares the same name, or when the ORM runs it (`@api.constrains/onchange/ondelete`, computes, computed defaults); create/write/unlink, stored computes and required fields are high-impact (c). Own methods no other client code calls (Python or QWeb `t-*` expressions) and own fields (new ones, or changed ones no client code reads) are *additive*: listed in `explain`, no class selected. A class whose `_name`/`_inherit` changes counts as changed in full, for its old and new models. A compute counts as high-impact only for a stored field (or a redefined field whose declaration does not say `store`). Rule (f): any model change selects `base`'s every-model checks (`TestModelDeprecations`, `TestEveryModel`), and any `res.config.settings` change `base`'s `TestResConfigExecute`. Measured in `docs/measurements/selection-classify.md`.
   - *Traced map (when available):* tests whose recorded trace hit a changed function,
     touched model or rendered view; new code with no history falls back to static rules.
     Union of both.
   - Tours: see *Tours* section.
   - If the selection exceeds a threshold (default >60% of scope, configurable) →
     recommend `full`.
   - Every selection stores an **explanation** (test ← reason) for humans and AI.
6. **DB manager** — template DB per key (source snapshot, scope, base commit of
   repo+submodules): installs the scope at base revision without tests, saved as
   `odooci_tpl_<data-dir tag>_<hash>` + filestore. Run = clone template (`CREATE DATABASE … TEMPLATE`,
   filestore `cp --reflink=auto`) → *prepare* (`-u` changed modules, `-i` the client
   modules' dependencies the template lacks, leaving auto_install to Odoo as runbot does,
   running their at_install tests) → clone prepared DB once per
   worker. Workers run post_install tests only (`-at_install`), like runbot's post_install
   build. A full run adds an *at_install part*: a fresh DB with `-i <client modules>
   --test-tags -post_install`, like runbot's at_install build, in parallel with the
   workers. LRU GC of `odooci_*`
   DBs/filestores/worktrees with a disk cap.
7. **Worker pool** — N workers (default `min(cores/2, 5)`; since 2026-12-11 `min(cores/4, 3)`, at
   least 1: the machine is a workstation, and 5 workers plus the at_install part kept a 12-core laptop
   at load 13; Chrome for tours costs
   ~300–500 MB each), each with its own DB clone and unique `--http-port` (the clone's
   `web.base.url` is moved from the template's `http://localhost:8069` to that port: runbot
   installs and tests on one port, 8069 in its container). Shards by
   module using historical durations (longest-first); a module heavier than its share is
   split by class, and a class heavier than its share by method. Each runs
   `venv/python bootstrap.py <odoo args> --test-tags <spec> --stop-after-init`.
   Interactive runs preempt background ones. *(Replaced 2026-12-07: two lanes, a foreground and a
   background one, run at the same time and nothing preempts; see `2026-11-11-two-lanes-design.md`.)*
8. **bootstrap.py** — runs in the project venv's python; patches Odoo's test result class
   to stream NDJSON events (start/pass/fail/error/skip, duration, traceback, captured log
   tail, tour screenshot paths) and, when tracing is on, records per test: executed code
   objects via `sys.monitoring` (PY_START, disabled per code object after first hit →
   near-zero cost), models accessed via an `Environment.__getitem__` hook, and views
   rendered. HttpCase servers run in the test process, so tours' server-side code is
   traced too. No log parsing.
9. **Scheduler & invalidation** — priority queue (interactive > background). *(Since 2026-12-07 one queue
   per lane, see `2026-11-11-two-lanes-design.md`.)*
   - A project's baseline is valid for exactly one (odoo, enterprise, themes, client
     base-branch) commit tuple.
   - When the source snapshot moves, the source manager diffs old..new: if any changed
     path is in the framework (`odoo/` incl. `base`, `web`) or in a module in a project's
     scope → that project is invalidated (template rebuild + background full run of its
     base branch, traced). Otherwise its baseline is carried over to the new snapshot
     unchanged. Same for a new commit on the project's base branch.
   - Only **active projects** (used in the last 14 days, configurable) get background
     runs; others are rebuilt lazily on next use.
   - Coalescing: if several updates arrive while a job is queued, only the latest
     snapshot is built.
   - No blocking: until the new template + baseline are ready, fast runs keep using the
     previous consistent snapshot; the switch is atomic. Status shows e.g.
     `18.0 @ 840e84e (update → abc123 building, 40%)`.
   - Background runs can be limited to idle time / configured hours. *(Since 2026-12-07 these gates only
     decide when a background run starts; idle time counts from the foreground lane, and a memory gate is
     added: `2026-11-11-two-lanes-design.md`.)*
   - Each full run also refreshes the impact map and duration history.
10. **Classifier** — every failure is labelled:
    - `new` — yours.
    - `baseline` — also fails in the project's baseline for the same snapshot → "not
      yours". If it also fails in the run that followed a source update with no client
      change, it is reported as **"base branch red on current Odoo"** (a standard change
      broke existing client code, or a standard bug — exception #1 candidate).
    - `flaky` — retried once on a fresh clone and passed.
    - While no baseline exists for the run's (snapshot, base commit): a quick `basecheck` run reruns only the failing tests on the base-branch export, and labels them.
11. **Store** (SQLite): projects, snapshots, runs (mode, commit tuple, selection
    explanation, status), test_results (module, class, method, status, duration,
    traceback, log excerpt, screenshots, classification), templates, impact_map
    (test → functions/models/views), baselines. Full logs per worker on disk.

## Tours

Tours (HttpCase + headless Chrome) are among the slowest, flakiest and most
customization-sensitive tests (~770 `start_tour` calls in community 18.0 alone).
- Run normally; one Chrome per worker. Chrome missing → loud warning on every run and
  tour tests reported `skipped (no chrome)`, never silently green.
- Selection: Python/XML changes map to tours through the trace (server code and views a
  tour hit). JS/SCSS changes cannot be traced (global asset bundles): any client JS/SCSS
  change selects all client tours + standard tours of the modules whose UI it patches.
- Flakiness: failed tours are retried once on a fresh clone; pass on retry → `flaky`.
- Debugging: Odoo's failure screenshots (and screencasts when enabled) plus the failing
  step and browser console errors are attached to the failure, so agents can look at
  the image.

## Interfaces

- **CLI** (every command supports `--json` with a stable, documented schema — this is the
  AI interface):
  `odoo-ci run [--fast(default)|--full|--failed|--module M|--tags T] [--wait]`,
  `status`, `results <run>`, `failures <run> [--label new|baseline|flaky]`,
  `failure <test>` (traceback, log excerpt, test source location, screenshots, the
  changed code it hit, baseline status), `explain <run>`, `rerun-failed <run>`,
  `cancel <run>`, `sources [status|fetch]`, `baseline [status|run]`,
  `daemon start|stop|status`, `hook install [--block]`, `gc`.
  `run` returns a run id immediately; `--wait` blocks with a timeout, so agents can poll.
- **psae-ai skill `odoo-ci`** — teaches agents the loop: run → failures → failure → fix
  → rerun-failed → full run before requesting review.
- **Dashboard** (FastAPI + Jinja + htmx, no JS build): projects → runs per branch → run
  page (live progress, filterable tests, tracebacks, screenshots, labels, selection
  explanation, rerun buttons), snapshot/baseline/template status.
- **pre-push hook**: runs `--fast --wait`, prints summary; warns by default, blocks with
  `--block`.

## Error handling

Install/upgrade failure in prepare → run fails with the install traceback as the single
"failure" (that is what runbot shows too). Worker crash/timeout → its unfinished classes
are marked `error` and requeued once. `git fetch` failure (offline, auth) → keep current
snapshot, show warning with last successful fetch time. Daemon restart → interrupted runs
marked `aborted`, interrupted background jobs requeued.

## Step 0 — measure before building (1–2 days, plain odoo-bin, no tool code)

On `psae-aimshee` (18.0), at the exact sources of a real runbot build, so local and runbot
results compare directly (changed from al-gheena-pharma once the user supplied that build's log):
1. Time installing its scope from scratch (= template rebuild cost).
2. Time the full suite with 1 worker vs 4–5 parallel workers on cloned DBs
   (= background full run cost), plus time per module / class / test (top 10).
3. Replay past PRs that went red on runbot (aimshee#28, sharjah-government#115/#116,
   alan-technology-llc#44): would the static rules have selected the tests that failed?
4. With a real psxrunbot build log, confirm: module list (closure + auto_install), demo
   data on/off, test tags, at_install vs post_install handling, which Odoo commit runbot
   builds against. Verify per version (16–19) that post_install tests run on an existing
   DB with `--test-tags` and no `-u`.

Already known from runbot logs (psae-aimshee builds 789451/789454, sharjah-government
790471/790477, alan-technology 788595; 2026-10-01/02):
- Runbot splits a client branch into separate builds, each with its own DB. An **at_install**
  build: fresh DB with demo data, `-i <client modules> --test-tags "-post_install,<exclusions>"`;
  the at_install tests of the whole closure run in install order (aimshee: 2280 tests, 8 min).
  A **post_install** build: installed DB, `--test-tags "-at_install,<exclusions>"`, no `-i`/`-u`.
  Without `-at_install`, Odoo 16–19 also run at_install tests on an existing DB.
- Client code can break a *standard* module's at_install test when it loads before that module
  (aimshee: `sale_purchase_stock`), so a full run must reproduce the at_install build.
- Runbot does not mount client-repo submodules: `--addons-path` is repo root + odoo + enterprise,
  and `-i` lists repo-root modules. alan's `alan_account_reports` depends on `pdc_management`,
  which is only in its `psae-internal` submodule, so every build of that repo fails at install.
  This contradicts §1/§4 (addons path includes submodules); to be decided at the Step 0 gate.
- An install failure leaves later builds testing a half-installed DB (alan: 157 errors in `base`).
- A stray ERROR log line during a passing test is not counted in Odoo's failed/error totals
  but still reported by runbot (aimshee#28's only own problem is one).
- Runbot excludes known-broken tests per version with `-` tags (three for 18.0, none for 19.0).
- Sources are mounted by git tree hash; odoo/enterprise were the branch heads of the build day.
  Staging is also built against Odoo master, where 18.0 client modules are not installable
  (only standard modules get tested); out of scope here.
- post_install is slow and lopsided: aimshee 3320 tests in 82 min (`web` 1492 s), sharjah
  ~3300 tests in ~2 h (`website` 1961 s, `web` 1613 s). Whole-module shards cannot beat the
  heaviest module; shards must go down to class/method (§7), floor ≈ `web:WebSuite.test_unit_desktop`
  (924–997 s).
- Failures caused by a PR often come from generic tests outside its modules: `base` view and
  neutralize checks, the `web` JS suites, tours of the module whose views it changes. Most
  other failures are baseline (61 of 64/92 sharjah failures appear on two different branches).

Outcome decides: if (3) catches most real failures, build selection as designed; if not,
ship phases 1–2 and treat selection as optional.

## Delivery phases (each usable on its own)

Order revised after Step 0 (2026-10-05): baseline classification moved up next to the static
selector, because ~99% of red in sampled runbot builds was already red on the base branch.
Status as of 2026-10-21; deferred small items live in `docs/backlog.md`, the order of what is
left in `docs/roadmap.md`.

1. **Done.** Resolver, source manager (exports, daily fetch), scope, template/clone, single
   worker, bootstrap NDJSON, SQLite, daemon + queue, CLI with `--full/--module/--tags/
   --failed` and `--json`.
2. **Done.** Parallel sharding (module, class and method units) + the `odoo-ci` skill
   (`skill/odoo-ci/`; adding it to psae-ai is a separate PR). Also done, outside the
   original phases: runbot fidelity (at_install part, per-version exclusions, submodules
   off by default, venv test-package warning).
3. **Done.** Static selector (rules (a)–(e), rule (b) per test class) + `explain` (fast mode is
   the default), background full runs of the base branch (`baseline`, preempted by interactive
   runs), a quick `basecheck` fallback, and labels new / baseline. Traced map, flaky and
   invalidation stay in phases 5–6. Measurements: `docs/measurements/phase3.md` (replay 5/5;
   aimshee#28 loop: 1 new, 80 baseline).
4. Dashboard + pre-push hook.
5. Invalidation when the source snapshot moves, flaky retry.
6. Tracing in bootstrap → impact map → hybrid selection.
7. **Done (plans 7a, 7b, 2026-10-08; remaining items in the roadmap and backlog).** CLI experience. Make
   the CLI usable without reading the code: `-h` everywhere (today only `--help` works), help text
   with examples per command, a user guide (install, first run, the fast/full/baseline loop,
   reading `explain`), and better human output: progress while a run is queued or running, readable
   times and durations, failures grouped by label with the next command to run, errors that say
   what to do. `--json` stays the stable contract (`docs/cli-json.md`); human output may change
   freely. Inputs: the backlog's "CLI polish" section.
8. **Done (2026-10-26, outside the original phases).** Slower tests: per-test SQL query counts from
   bootstrap, compared with the labelling baseline; a run lists tests with at least ×1.1 and +20
   queries (`slower`), never a failure. Measurement: `docs/measurements/query-counts.md`; plan
   `docs/superpowers/plans/2026-10-26-slower-tests.md`.

## Assumptions (not yet confirmed)

- "Done" = fast run green ⇒ runbot very likely green; the full run is the guarantee.
- psxrunbot builds against the latest commit of the version branch (confirmed in Step 0:
  build-day heads, folders named by tree hash).
- Local Postgres; supported Odoo versions 16.0–19.0 (15.0's venv is Python 3.14).
- Runbot parity is checked by comparing one full local run with one real runbot build on
  the same commit. (Confirmed 2026-10-23 on aimshee, psxrunbot build 807573: the same tests in
  the same parts; `docs/measurements/parity-aimshee-2026-10-23.md`.)

## Verification

- Unit: scope closure, version detection, diff→function mapping, selection rules,
  sharding, invalidation decision (changed paths × scope).
- Integration: fixture client repo (based on `~/Dev/custom/estate`) against real Odoo 18:
  template build, clone, `-u`, parallel run, NDJSON results, failure classification,
  snapshot switch.
- End-to-end on `psae-al-gheena-pharma` (18.0): full run vs runbot result on the same
  commit (same failures); an intentional breaking change → fast run selects and catches it
  in minutes; an agent drives the loop through the CLI (`run` → `failures` → fix →
  `rerun-failed`); advancing the Odoo snapshot to a commit touching `stock` invalidates
  the project, one touching only `l10n_mx` does not.
