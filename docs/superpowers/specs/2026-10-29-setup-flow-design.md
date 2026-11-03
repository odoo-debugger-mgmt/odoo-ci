# Setup flow: fetch, discovery, doctor, submodules — design

Status: approved by the user 2026-10-29 (calls included); A built 2026-10-29 (branch `fetch-job`), D built 2026-10-29 (branch `missing-deps`), C built 2026-11-02 (branch `doctor-checks`), B built 2026-11-03 (branch `config-discovery`), E built 2026-11-03 (branch `first-run`): the setup flow is complete · Author: salm@odoo.com (design by the agent)

## Why

A new user's first hour went wrong in three places (feedback, 2026-10-29):

1. `odoo-ci sources fetch` failed with "cannot reach the daemon: timed out". Minutes later the daemon still had
   not fetched anything.
2. `config init` and `doctor` said "all good" with no enterprise configured. Neither found sources laid out as
   `~/odoo/<version>/{odoo,enterprise,design-themes}`.
3. A repo whose modules depend on `psae-internal` (a git submodule) needs `submodules = true`. Nothing said so; the
   user traced the missing dependency by hand.

The user's view: the setup flow "is kinda wack right now". The goal is a first run that either works or says exactly
what to do next, without reading the code.

## What the code does today (confirmed 2026-10-29)

- **Fetch.**
  - `POST /sources/fetch` (`daemon/app.py`) is a synchronous endpoint. It runs `SourceManager.fetch_all()`: a
    plain `git fetch --quiet <remote> <branch>` for every configured source, one after another (`gitutil.fetch`,
    no timeout).
  - The CLI's HTTP client has a 30 s timeout for every call (`client.py`). It gives up and prints "cannot reach the
    daemon" although the daemon is fine and still fetching.
  - Results (`last_fetch`, `last_fetch_results`) are written only when every source is done, so a running fetch
    is invisible to `sources status`.
  - The daily fetcher thread (`daemon/fetcher.py`) calls the same `fetch_all()` with no lock, so two fetches of
    one repo can overlap ("cannot lock ref").
  - The daemon inherits the environment of whichever CLI call started it. If that shell had no `SSH_AUTH_SOCK`
    (an IDE, a hook, an agent), `git fetch` over SSH can wait forever: on an ssh-askpass dialog when `DISPLAY` is
    set, or on a credential prompt for an HTTPS remote. Nothing makes git fail fast.
  - Likely cause of "never fetched": a hung or very long first fetch (a full odoo clone's fetch can take minutes
    per repo). Not reproduced; both readings lead to the same fixes.
- **Discovery.**
  - `layout.detect` only knows `<root>/odoo-<v>`, `enterprise-<v>`, `design-themes-<v>`, `venv-<v>` under
    `~/odoo-dev`, `~/Dev` and `~/src`, or an odools.toml.
  - It always writes `branch = "origin/<v>"`, even when the checkout's remote is named `odoo` or the branch is
    missing.
  - A version without a venv is skipped, with a yellow line.
- **Doctor.**
  - `check_version` checks only the sources that are configured. A version with no enterprise passes.
  - A configured design-themes passes too, although psxrunbot does not mount it (runbot-coverage gap 7: odoo-ci
    then has modules on the addons path that runbot lacks).
  - Remotes are never checked.
- **Submodules.**
  - Initialized submodule, `submodules = false`: `runner.py` raises a clear error ("runbot will fail to install:
    X (needed by Y) is only in submodule Z … set submodules = true …").
  - Not initialized (the user's case): the export only warns "submodule Z is not initialized". `dependency_closure`
    then fails with "module 'X' (required by …) is not available or not installable", with no link between the
    two messages.
  - `doctor --repo` reports an uninitialized submodule as "not needed: runbot does not mount client submodules"
    even when a module needs it.

## Goals

1. `sources fetch` never reports a working daemon as unreachable. It shows progress per repo, finishes, and fails
   fast with the reason when git cannot authenticate.
2. `config init` finds the common layouts, including `~/odoo/<v>/{odoo,enterprise,design-themes}`. It writes each
   checkout's real remote/branch and says what is missing (enterprise, a venv) in words that lead to the fix.
3. `doctor` fails a version without enterprise, warns about design-themes, and checks that each source's remote
   is reachable without a prompt.
4. A missing dependency that a submodule provides, or may provide, says so in `run`, in `doctor --repo`, and in
   the error's hint. The hint includes the runbot consequence: psxrunbot does not mount submodules, so its install
   fails (build 801228).
5. One obvious first-run path: `odoo-ci config init` → `odoo-ci doctor --repo .` → `odoo-ci run`. Each step ends
   with "next: …".

## Non-goals

- No interactive wizard with prompts. Agents and hooks drive odoo-ci too: every step stays non-interactive and
  scriptable, `--json` included.
- No cloning of odoo or enterprise for the user. odoo-ci never writes into developer checkouts (CLAUDE.md rule);
  a missing checkout gets the `git clone` command in the hint.
- No change to what runbot parity means: `submodules` stays off by default, and enterprise stays required because
  psxrunbot always has it.

## Anti-goals (a failure even if it works)

- A fetch that can block the daemon's run queue or the API.
- Discovery that silently picks the wrong checkout (another version, a fork without the branch) and writes it
  into the config.
- A doctor that cries wolf: no FAIL for things runbot does not need either.

## Design

### A. Sources fetch as a background job

- **Daemon.**
  - `POST /sources/fetch` starts a fetch job (or joins the running one) and returns at once:
    `{"fetch": {"id", "state": "running", "started_at", "sources": {"18.0/odoo": "pending", …}}}`.
  - `GET /sources/fetch` returns the current or last job.
  - One fetch at a time per daemon: a lock shared by the API job and the daily `Fetcher.tick`. A tick that finds a
    job running skips that round.
- **Concurrency.** Sources fetch in parallel, bounded (default 3 at once, `[general] fetch_parallel`). They are
  different repos, so there is no lock contention.
- **Per-source state.** `pending` → `fetching` → `ok` | `failed: <git's last stderr line>` | `timed out`. It is
  stored as the job progresses (in `meta` or a small table), so `sources status` shows a running fetch.
- **git fails fast.**
  - Every daemon git call that talks to a remote (fetch; also the project base-branch fetch) runs with
    `GIT_TERMINAL_PROMPT=0`, `GIT_ASKPASS=` empty, `SSH_ASKPASS=` empty, and
    `GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=20"`. When the user already sets `GIT_SSH_COMMAND`,
    keep it and add the `-o` options to it.
  - Per-source timeout, default 15 min (`[general] fetch_timeout_minutes`).
  - An authentication failure reads e.g. "failed: Permission denied (publickey) — the daemon has no SSH agent;
    restart it from a shell where `ssh -T git@github.com` works (`odoo-ci daemon stop`)".
- **CLI.**
  - `odoo-ci sources fetch` starts or joins the job and polls `GET /sources/fetch` every second. It prints each
    source as it finishes and returns when the job ends.
  - Exit codes: 0 when all ok, 1 when some failed, 2 when odoo-ci itself errors.
  - `--no-wait` returns after starting. `--json` prints the final job object (or the started one with
    `--no-wait`).
  - Ctrl-C stops waiting, not the fetch.
- **HTTP timeout.** The 30 s client timeout stays for ordinary calls. On a timeout, the client probes `/health`
  with a 3 s timeout:
  - it answers → "the daemon is busy: <method> <path> took over 30 s";
  - it does not → "the daemon (pid N from daemon.json) is not responding; its log: …; stop it with `kill N`
    (the next odoo-ci command starts a new one)" (`pkill -f odoo_ci.daemon` when the pid is unknown; `daemon stop`
    cannot stop a hung daemon: its health check times out).
  - Connection refused stays "cannot reach the daemon".
  - FastAPI runs sync endpoints in a thread pool, so `/health` answers while a long sync endpoint runs. After
    this change no endpoint should do network or git work inline: review `app.py` for others (e.g. a baseline or
    run creation that resolves a project) and note any left in the plan.
- **Job state and lifecycle.**
  - One job is kept (the last), as a JSON row in `meta` (`fetch_job`). Its `id` is an integer that increases.
  - Each source holds `{"state": "pending|fetching|ok|failed|timed out", "error": str|null, "seconds": float|null}`.
  - On daemon startup, a job still `running` becomes `interrupted` (with its sources' states kept), so a restart
    never shows a fetch running forever.
  - `results` (kept for old callers) maps each source to `"ok"` or the error text. A timeout reads
    `"timed out after 15 min"`, an error text like any other.
- **Locks.**
  - A daemon-wide fetch lock covers the sources job and the daily tick's source fetch. A tick that finds a job
    running skips the sources and fetches only the projects.
  - Project base-branch fetches (client repos, in the tick) are other repos and need no lock beyond today's.
  - They get the fail-fast environment and the timeout.

### B. Discovery in `config init`

- **Find checkouts by content, not by folder name.**
  - Walk each root to depth 3: defaults `~/odoo-dev`, `~/odoo`, `~/Dev`, `~/src`, `~/work`. `--root` replaces the
    defaults, as today.
    Prune hidden folders, `node_modules`, venvs and client repos (a folder with `__manifest__.py` children).
  - A git checkout is:
    - **odoo** when it has `odoo/release.py`, with the version read from `version_info` (e.g. 18.0; `saas~`
      versions ignored);
    - **enterprise** when it has `web_enterprise/__manifest__.py`;
    - **design-themes** when it has `theme_common/__manifest__.py`.
  - Enterprise and design-themes manifests say `'version': '1.0'`, so their version comes from the first of:
    1. a supported version in the folder path (`18.0`, or `18` as a whole path component or a `-18`/`18-`
       suffix: `enterprise-18.0`, `~/odoo/18.0/enterprise`, `enterprise18`);
    2. the checked-out branch, when it starts with a supported version (`18.0`, `18.0-fix-x`, `saas-18.x`
       ignored);
    3. the version of an odoo checkout in the same parent folder.
  - If 1 and 2 give different versions, skip the checkout and print why ("on branch 17.0 but in a folder named
    18.0"). If none applies, skip it with "version unknown".
  - This covers `~/odoo/18.0/odoo`, `~/odoo-dev/odoo-18.0`, `~/src/odoo18/enterprise` and the like.
- **Venv.** For each version, look in the odoo checkout's folder and its parent: `venv-<v>`, `venv`, `.venv`. Then
  look in each root: `venv-<v>`, `<v>/venv`, `<v>/.venv`. Then the odools.toml profile, if any. Accept a venv only
  if `bin/python -c 'import sys'` runs.
- **Remote and branch.**
  - Per checkout, pick the remote whose URL ends in `odoo/odoo(.git)`, `odoo/enterprise(.git)` or
    `odoo/design-themes(.git)`. Otherwise `origin`, or the only remote.
  - Write `branch = "<remote>/<v>"` whatever is checked out (a feature branch is normal: odoo-ci tests the
    version branch). If that ref does not exist locally, write it anyway and print the `git fetch <remote> <v>`
    command.
- **design-themes is found but not written.** psxrunbot does not mount it (runbot-coverage gap 7), so a fresh
  config matches runbot and the "doctor all green" path stays reachable. Print "design-themes <v> found at <path>:
  not added (psxrunbot does not mount it)". Existing configs keep theirs and get doctor's WARN. No new config key:
  a user whose runbot has it keeps the source and reads one yellow line.
- **Conflicts.** Two or more candidates for one version and kind (e.g. `~/odoo/18.0/odoo` and
  `~/odoo-dev/odoo-18.0`). Score each candidate:
  - +2 when it has a remote pointing at the official repo;
  - +1 when `<remote>/<v>` exists locally.

  | situation | written | printed |
  |---|---|---|
  | one candidate has the highest score | that one | "also found: <others> (not used)" |
  | several share the highest score | the first in root order | "several <kind> <v> checkouts, using <path>; the others: …; edit the config to choose" (yellow) |
  | the score is 0 for all | the first in root order | the same yellow line, plus "no official remote: check `branch`" |

  The pick is always printed, never silent.
- **Output.**
  - One line per version: `18.0  odoo ~/odoo/18.0/odoo (odoo/18.0) · enterprise … · venv …`.
  - Missing pieces in yellow with the fix: "no enterprise: psxrunbot always tests with enterprise; clone
    odoo/enterprise next to odoo, then `odoo-ci config init` again".
  - A version without a venv is not written (`Config` requires `venv`; keep that). Instead of today's terse
    "skipped", print the command that creates one next to the odoo checkout (`uv venv --python 3.12 <path>` and
    `uv pip install --python <path>/bin/python -r <odoo>/requirements.txt`), then "run `odoo-ci config init`
    again".
  - It ends by running the doctor checks of each written version (section C, remotes included), not only
    "config parses". Then it prints "next: odoo-ci doctor --repo <a client repo>". `config init` exits 0 when it
    wrote the config, even if a check fails: the checks are the to-do list. Doctor's own exit code (1 on any FAIL,
    as today) is unchanged.
- `--json` prints what was found and written, for agents.

### C. Doctor

- **Enterprise missing → FAIL.**
  - Message: "`<v>`: no enterprise source: psxrunbot always has enterprise on the addons path; modules that depend
    on enterprise fail here, and the results differ from runbot's".
  - Fix: the clone command and the config lines to add.
  - With `--repo`, add whether the repo's dependency closure needs an enterprise module, which is the concrete
    damage.
- **design-themes configured → WARN.** "psxrunbot does not mount design-themes: a module depending on a theme
  installs here but fails on runbot". Fix: remove the source, unless the user's runbot has it.
- **Remote reachable → OK/FAIL.**
  - Runs `git -C <checkout> ls-remote --heads <remote> <branch>` per source, with the fail-fast environment of A,
    a 20 s timeout, and up to 4 at a time.
  - `<remote>` and `<branch>` come from the configured `branch` split at the first `/`, as `gitutil.fetch` does.
    No such remote in the checkout → FAIL "no remote `<remote>` in <checkout>", with `git remote -v` in the fix.
  - It writes nothing.
  - FAIL with git's reason and the SSH-agent hint.
  - It runs in doctor's own process (the user's shell). When it passes there but the daemon's fetch fails,
    `sources fetch` points at the daemon's environment.
- **Daemon environment.** When the daemon runs, doctor compares its `SSH_AUTH_SOCK` presence with the shell's.
  The new `/health` field is `"ssh_agent": true|false`, and nothing else of the daemon's environment is exposed. WARN when the shell has an agent and the daemon does not: "restart the daemon from
  this shell: `odoo-ci daemon stop`".

### D. Submodules, explained where they bite

- **One helper.** `scope.missing_dependencies(roots, tree, index, repo_root, sha)` returns, per missing module:
  needed-by chain, and source. The source is one of:
  - `submodule <path>` (initialized, provides it);
  - `submodule <path> (not initialized)` when `.gitmodules` lists submodules that are not checked out and the
    module is found in no initialized place;
  - `unknown`.
  - For an uninitialized submodule, we cannot list its modules. It is named as a possible provider, with the
    command to check: `git submodule update --init <path>`.
  - Submodules come from the tested commit (`gitutil.submodules(repo_root, sha)`, as `export_tree` uses).
    "Not initialized" means not checked out in the working tree, the same test `export_tree` already warns on.
  - Precedence:
    - an initialized submodule that provides the module wins;
    - otherwise every uninitialized submodule is listed as a possible provider;
    - otherwise `unknown` (the message then says only that it is not on the addons path, with the addons path).
  - Only modules missing from the dependency closure of the repo's roots are reported.
  - The helper runs before `compute_scope` and raises `ScopeError` with every missing module at once.
    `dependency_closure` keeps its own error for anything else (an uninstallable module). No new error class.
- **`run`.** Replaces today's two separate messages with one error per missing module, e.g.:

  > `base_record_rules` (needed by psae_product_visibility) is not on the addons path. The repo's submodule
  > `psae-internal` is not initialized and may provide it: `git submodule update --init psae-internal`, then
  > `submodules = true` in `.odoo-ci.toml` to test with it. psxrunbot does not mount submodules: its install of
  > this repo fails the same way (build 801228); the lasting fix is copying the module into the repo or a
  > psxrunbot trigger dependency (docs/backlog.md "Submodules").

  It is raised before the template build, as now.
- **`doctor --repo`.** Runs the same helper. FAIL with the same text when a dependency is missing, instead of
  today's "not needed" OK. When nothing needs the submodule, keep the OK line.
- **`config init`.** Unchanged (it is per version, not per repo). Discovery of client repos is out of scope.

### E. First-run path and docs

- `docs/guide.md` gets a "First run" section with the three commands and what each one checks. README points to it.
- Every setup command ends with one "next:" line:
  - `config init` → doctor;
  - doctor all green → `odoo-ci run` in the repo;
  - doctor with FAILs → the fix of the first FAIL, in doctor's order (config, postgres, versions, data dir,
    daemon, repo).
- `odoo-ci doctor` with no config says "no config: `odoo-ci config init`" (check it does today).

## Constraints

- CLAUDE.md rules hold:
  - TDD;
  - never modify developer checkouts: discovery and doctor run read-only git, and `ls-remote` writes nothing;
  - every database starts with `odooci_`;
  - `bootstrap.py` stdlib-only;
  - the JSON contract only grows.
- `sources fetch --json`'s output changes shape. Today it is `{"results": {...}}`; it becomes the job object.
  Keep a `results` key with the same meaning (source → "ok" or the error) so existing callers keep working.
- New config keys (`fetch_parallel`, `fetch_timeout_minutes`) are optional, with defaults; old configs load
  unchanged.
- The sandbox cannot reach GitHub. Tests use local bare repos as remotes. A remote that never answers is
  simulated with a `GIT_SSH_COMMAND` script that sleeps; a prompt with one that reads stdin.

## Left to the builder

- Where fetch job state lives: `meta` JSON or a table. Either works if `sources status` and `GET /sources/fetch`
  read the same thing.
- Exact walk depth and prune list for discovery, within "depth 3, no client repos, no venvs".
- Whether `config init --json` lands in the first task or later.
- Split into plans. Suggested order:
  1. A (it blocks first use);
  2. D (small, and it is the confusing error);
  3. C;
  4. B (largest);
  5. E.

## Verification

- Unit: a fetch job with three local remotes (one slow, one failing auth via a fake `GIT_SSH_COMMAND`) shows
  per-source progress, ends `ok`/`failed`/`timed out`, and never overlaps a daily tick. CLI polling exits 1 on a
  failed source. Discovery on fake trees for each layout, conflicts and missing venv. Doctor FAIL/WARN cases.
  Missing-dependency messages for initialized, uninitialized and unknown sources.
- Manual, outside the sandbox: `sources fetch` on the user's real config (5 sources) finishes and prints each repo.
  A daemon started without `SSH_AUTH_SOCK` fails fast with the agent hint.
- Real Odoo: an uninitialized-submodule fixture repo gets the new error before any template build.

## Calls made by the agent (check these)

The user asked for the plan; these were not discussed with them.

- **design-themes.** `config init` no longer writes it. Existing configs, including the author's own, get a
  doctor WARN, with no setting to silence it. Reason: psxrunbot does not mount it.
- **Missing enterprise.** A doctor FAIL, not a WARN.
- **Missing venv.** A version without one is still not written; the command to create one is printed instead.
- **Fetch.**
  - The fetch becomes a background job.
  - `sources fetch` waits for it by default (`--no-wait` to return at once).
  - It exits 1 when a source fails.
- **git in the daemon never prompts.** It runs with SSH BatchMode, and a fetch times out after 15 min per source
  (configurable).
- **No interactive wizard.** The three-command path stays non-interactive.
- **Builder questions answered here** (2026-10-29 builder check):
  - enterprise version detection;
  - the conflict table;
  - job state and lifecycle;
  - locks;
  - the busy/unresponsive message;
  - submodule precedence;
  - the `ls-remote` split;
  - `--root` still replaces the defaults.
