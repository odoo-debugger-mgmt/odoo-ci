# Handoff — 2026-10-21: what runbot will not see (untracked files, unpushed commits, `--committed`)

## State
- **Branch `uncommitted-files`** (from `main`, not pushed). Plan
  `docs/superpowers/plans/2026-10-21-what-runbot-will-not-see.md`, executed in full (inline), plus one
  final-review fix commit. Roadmap row 1 is ticked; `runbot-coverage.md` gap 1 is covered (Covered 30).
- **New `uncommitted.py`.** It lists untracked and ignored files under the client's root module
  folders (`git ls-files -z --others [--ignored] --exclude-standard`) and drops noise (`__pycache__`,
  `node_modules`, hidden parts, `.pyc`/`.swp`/`~`/`.orig`/`.rej`). Each file gets an effect:
  - `install`, "breaks runbot's install":
    - a file in the manifest's `data`/`demo`;
    - a `.py` file imported by its package's `__init__.py` (relative imports, read with `ast`);
    - an uncommitted module that a committed module depends on;
  - `tests`, "runbot's tests differ":
    - an imported test file, or `tests/__init__.py`;
    - a file matching an `assets` glob;
    - an uncommitted module nothing depends on;
  - `other`, "not seen": everything else.

  A module whose manifest is not committed is one entry, `<module>/`.
- **Runs:**
  - one warning, grouped by effect, at most 10 paths per group;
  - run fields `uncommitted_files` (capped at 100, most important first), `upstream` and
    `committed` (from `args`). Store migration: two TEXT columns;
  - none of this for base-branch runs or `--committed` runs.
- **`upstream`:**
  - the ref is `origin/<branch>` if it exists, else `@{u}` when it has the branch's name, else
    "branch not pushed";
  - ahead/behind come from local refs (no fetch);
  - the summary line shows `2 commits not pushed (origin/x)`, `1 behind origin/x` or `branch not pushed`.
- **`odoo-ci run --committed`:**
  - exports `HEAD` into `runs/<id>/committed` and runs on that export;
  - `analyse_changes(..., tree=, head=)` reads the export and diffs base..HEAD;
  - `execute`'s `finally` deletes the export;
  - `--failed` and `rerun-failed` keep the flag;
  - the daemon refuses it for baseline/basecheck;
  - the summary says "committed files only (uncommitted changes not tested)".
- **Containers:** in a checkout, `manifest.module_containers` keeps only folders git tracks
  something in, and submodules (backlog "Submodules" item closed). It falls back to the plain
  walk when git cannot read the repo.
- **Doctor:** a new `client files` check:
  - WARN with a `git add` command when files break the install or change tests;
  - `-f` only for ignored files, never for a folder. For an ignored folder it says to un-ignore it first.
- **Docs:** `cli-json.md` (three run fields, `args.committed`), `guide.md` (daily loop, "What runbot
  will not see"), `SKILL.md` (step 5), backlog (`export-ignore`, XML/Python-only references), roadmap.
  The coverage table row 25 no longer names the removed `missing_test_deps` (a venv minor from the
  last handoff).
- **Calls made while planning, confirmed by the user before execution:**
  - asset matches are `tests`, not `install`;
  - `upstream.ref = null` means "never pushed";
  - each entry has a `why`;
  - doctor has no INFO level;
  - the export lives in the run directory;
  - `--failed` inherits `--committed`.
- **Calls made during execution** (ledger rulings):
  - `module_containers` falls back to the unfiltered walk on `GitError` (an existing test fakes `.git`);
  - `uncommitted` has its own tolerant dependency closure, because `scope.dependency_closure`
    raises on modules missing from the index;
  - **after the final review, the upstream order changed** from "`@{u}` first" (agreed) to
    "`origin/<branch>` first, `@{u}` only with the same name". `git checkout -b feat origin/18.0`
    tracks the base branch, so a pushed `feat` read "1 commit not pushed (origin/18.0)".
- **Tests:**
  - unit: 427 passed, 28 skipped;
  - real-Odoo suite (18.0): 450 passed in 13 min before the fix pass; 455 passed in 15 min after it;
  - new real-Odoo tests: `test_a_run_names_the_files_runbot_will_not_see`,
    `test_committed_run_tests_head_not_the_working_tree`,
    `test_committed_export_is_removed_even_when_the_run_errors`.
- **Final review** (fresh reviewer, Opus 5.5): 0 Critical, 2 Important, 6 Minor.
  - Fixed:
    - `uncommitted_files` had no size limit (an ignored `node_modules` gave megabytes per run);
    - `@{u}` = the base branch;
    - doctor suggested `git add -f -- <folder>`, which adds the folder's bytecode (raised from Minor).
  - Deferred minors:
    - `changed_paths` parses `--name-only` without `-z`: a quoted or non-ASCII file name is
      C-quoted and its module's change is missed by fast/changed (an old bug, now also `--committed`);
    - the run warning's "git add them" line also appears when only `other` files are found;
    - `startup_cleanup` leaves `runs/<id>/committed` after a daemon kill;
    - an untracked `m/__init__.py` with a tracked manifest is `other` (should be `install`);
    - `doctor._plural` duplicates `uncommitted._plural`.

## After the merge
- `main` merged (fast-forward) and pushed to GitHub (`dd11e19`); the user reinstalled the tool with
  `uv tool install --reinstall --managed-python --python 3.12 /home/odoo/Dev/.other/odoo-ci` and
  stopped the old daemon.
- New backlog item (CLI polish): `odoo-ci daemon stop` prints the stale-daemon warning about itself.

## Next (ranked)
The timeline is `docs/roadmap.md`. Next three:
1. **Refresh the excluded-tests list + venv minors** (roadmap #2, gap 4): brief below.
2. **"Baseline, different error"** (roadmap #3, gap 5).
3. **Template builds: stray tracebacks/warnings; "no network on runbot"** (roadmap #4, gap 9).

## Handover: next step — excluded tests + venv minors (roadmap #2)

**Why.** Runbot excludes known-broken tests with `-` tags computed live from its known errors
(`_disabling_tags`; backlog "From the runbot source", "Excluded tests drift").
`config.DEFAULT_EXCLUDE_TESTS` is a snapshot of three 18.0 tags from 2026-10-01. Nothing is listed
for 16.0/17.0 (unknown) or 19.0 (none on 2026-10-01). A stale list either runs a test runbot skips
(red here, green there) or skips one runbot now runs (green here, red there).

**Needs the user:** a recent psxrunbot build per version (16.0, 17.0, 18.0, 19.0). The build page
or its log shows the full `--test-tags` command line. Build pages are public, but GitHub and the
web are blocked in the sandbox: read them with the sandbox off or ask the user to paste them.

**Also in this session (venv minors, handoff 2026-10-20/21):**
- a UTF-8 BOM hides a requirement file's first line: read with `utf-8-sig`, and strip it in
  `gitutil.show_file`;
- pip-compile lines are skipped: a tab before `#`, `--hash=…`, backslash continuations;
- a Python 3.7 venv (16.0) cannot run the probe (`importlib.metadata`): fall back to `pkg_resources`
  or say so;
- the real-Odoo "no venv warning" assertion depends on `venv-18.0` staying in sync.

**Optional (deferred minor above, ~5 lines):** `changed_paths` with `-z`.

**Done when:** `DEFAULT_EXCLUDE_TESTS` matches the latest build of each version, with the date and
build URL in a comment and in `docs/measurements/`. The venv minors have failing-first unit tests.
The real-Odoo suite passes.

## Lessons (new this session)
- In the sandbox, `git status` shows `.bashrc`, `.gitconfig`, `.gitmodules`, `.idea`… as untracked:
  they are `/dev/null` bind mounts (char device 1,3), not files. Never stage them; stage explicitly.
- `git checkout -b feat origin/x` sets `@{u}` to `origin/x` (`branch.autoSetupMerge`): `@{u}` is not
  "where this branch is pushed".
- `git ls-files --others --ignored` lists every file of an ignored folder (`node_modules`): cap or filter
  anything stored per run.
- A test that passes before the code exists (the export cleanup) can still be shown RED: add the
  feature without the cleanup first, watch it fail on the cleanup assertion, then add the cleanup.
- Still true:
  - `uv run --extra dev python -m pytest`;
  - real-Odoo tests as harness background tasks;
  - ruff's I001 on hanging-indent imports is the repo's own style, not a finding;
  - never write in `~/Dev/custom` or `~/odoo-dev`.

## Prompt for the next agent

```text
Continue odoo-ci in /home/odoo/Dev/.other/odoo-ci. Read CLAUDE.md and
docs/handoff/2026-10-21-uncommitted-files-done.md. Next: "Next" item 1 (excluded tests + venv
minors; brief under "Handover: next step"). docs/roadmap.md has the timeline. It needs recent
psxrunbot builds from me: ask for them first. Propose a short design and wait for my answer
before writing a plan with superpowers:writing-plans.
```
