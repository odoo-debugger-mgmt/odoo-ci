# What Runbot Will Not See — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A run on the working checkout says which files in client module folders are not committed (so runbot, which tests the pushed commit, will not see them) and whether they break runbot's install. The summary says how far the branch is from its upstream. A new `--committed` flag tests exactly the `HEAD` commit.

**Architecture:**
- A new module `uncommitted.py` lists untracked and ignored files under the client's root module folders with read-only `git ls-files`. It classifies each file by its effect on runbot (`install`, `tests`, `other`) through static reads of manifests and `__init__.py` files, and renders one run warning.
- `gitutil` gains the upstream status, a commit-to-commit `changed_paths` and the tracked folders of the index. `manifest.module_containers` uses the tracked folders, so an untracked folder in a checkout is never a container.
- `--committed` exports `HEAD` into the run's own directory, runs on that export, and deletes it when the run ends. Change analysis reads the export and diffs base..HEAD.

**Tech Stack:** Python 3.12, git CLI, Typer, FastAPI, pytest, `uv`.

**Spec:** the design agreed in chat on 2026-10-21, recorded below. Background: `docs/handoff/2026-10-21-venv-check-done.md` ("Handover: next step"), `docs/measurements/runbot-coverage.md` gap 1, `docs/backlog.md` "Runbot parity" (first item) and "Submodules" ("Containers come from the working checkout's folders, tracked or not"). Runbot: `~/Dev/.other/runbot/runbot/models/commit.py:69-136` (`git ls-files --with-tree`, `git archive`).

## Design decisions (agreed with the user on 2026-10-21)

- **Warn, never fail.** One run warning when files in client module folders are not committed. Status, labels and exit codes do not change.
- **Which files:**
  - untracked files (`git ls-files --others --exclude-standard`) and ignored files (`--others --ignored --exclude-standard`), under the root module folders (`scope.client_modules` of the checkout);
  - minus noise: any path part `__pycache__` or starting with `.`, and names ending in `.pyc`, `.pyo`, `.swp`, `.swo`, `~`, `.orig`, `.rej`.
  - A module whose `__manifest__.py` is not tracked is one entry, `<module>/`; its files are not listed one by one.
  - Tracked files with uncommitted edits stay the existing "with uncommitted changes" marker.
- **Effects** (order of the groups in the warning):
  - `install`, "breaks runbot's install":
    - a file named in a manifest's `data` or `demo`;
    - a `.py` file (or a package's `__init__.py`) imported by its package's `__init__.py`, outside `tests/`;
    - an uncommitted module that a committed root module depends on, directly or not.
  - `tests`, "runbot's tests differ":
    - a `.py` file under `tests/` that `tests/__init__.py` imports, or `tests/__init__.py` itself;
    - a file matching an `assets` glob;
    - an uncommitted module nothing committed depends on (runbot neither installs nor tests it).
  - `other`, "not seen": everything else.
  - Ignored files say "ignored by .gitignore".
- **Unpushed commits go in the summary line, not in a warning.** The upstream is `@{u}`, else `origin/<branch>` if that ref exists, else "branch not pushed". It is computed from local refs only, with no fetch. Detached HEAD and base-branch runs say nothing.
- **`--committed`** works with any mode except the base-branch modes. It tests the `HEAD` export. `--full` does not change now; roadmap #5–6 revisits it.
- **Doctor:** a `client files` check in the repo section.
- **Containers come from tracked paths only** (backlog "Submodules"). In a checkout, a folder counts only if git tracks something in it or it is at or under a submodule. An export is unchanged.
- **JSON (additions only):** `uncommitted_files`, `upstream`, `committed`, and `args.committed`.

### Calls made while planning (the user should check these)

1. **`assets` matches are `tests`, not `install`.** The chat design put them under "breaks runbot's install". A missing asset file does not stop Odoo installing: it breaks the bundle, so JS tests and tours fail on runbot. The warning says so.
2. **`upstream` is `{"ref": null, "ahead": null, "behind": null}` for a branch that was never pushed,** and `null` only on a detached HEAD or a base-branch run. Without that difference the summary could not say "branch not pushed".
3. **Each `uncommitted_files` entry also has `why`** (e.g. "imported by psae_x/models/__init__.py"). The warning prints it, and it costs nothing in the contract.
4. **Doctor has no INFO status** (only ok/warn/fail). When only `other` files are uncommitted, the check is OK and says how many there are.
5. **The `HEAD` export goes into the run's directory (`runs/<id>/committed`) and is deleted when the run ends.** Exports under `trees/` are deleted by `TemplateManager.gc` whenever a template is built, which could happen while a run uses one. Client repos are small: 10–250 KB in `~/Dev/custom`.
6. **`odoo-ci run --failed` and `rerun-failed` keep the source run's `committed`.**

## Global Constraints

- TDD: write the test, watch it fail for the right reason, then the code. Bugs get a failing test first.
- Commit after each task. Messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files explicitly; never `git add -A` (`.mcp.json`, `.claude/` are local).
- Read-only git on client repos: `git ls-files`, `git status`, `git rev-list`, `git rev-parse`, `git diff`, `git show`, `git archive`. Never `git worktree`, `git stash` or anything else that writes into the repo or its `.git`.
- The JSON contract `docs/cli-json.md` is stable: add fields and values, never change what an existing one means.
- Static analysis never imports Odoo. Manifests are read with `manifest.read_manifest` (`ast.literal_eval`), `__init__.py` files with `ast.parse`.
- Every database odoo-ci creates or drops starts with `odooci_` (no new databases here).
- Unit tests: `uv run --extra dev python -m pytest -q`.
- Real-Odoo tests: prefix with `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata`.
  - Run them as a harness background task (`run_in_background`).
  - The user's daemon shares PostgreSQL.
- Work on a branch `uncommitted-files` cut from `main`. Do not push.

## Review Focus

1. **Paths with spaces, quotes or non-ASCII names** are listed verbatim, never C-quoted by git (`-z` everywhere). Test in Task 1 (`test_untracked_files_lists_odd_names_verbatim`).
2. **A file that does not parse mid-edit** (a manifest or `__init__.py` with a syntax error) never crashes a run or doctor; its files fall back to `other`. Test in Task 3 (`test_unparseable_manifest_or_init_is_not_a_crash`).
3. **A module folder full of ignored files** (an ignored `static/lib/` with thousands of files) gives one warning capped at 10 paths per group, with "and N more". Test in Task 3 (`test_warning_caps_each_group`).
4. **An upstream whose remote branch was deleted** (`@{u}` configured, ref gone) falls back to `origin/<branch>` or "branch not pushed", and never raises. Test in Task 1 (`test_upstream_whose_remote_branch_is_gone_falls_back`).
5. **A `--committed` run that errors or is cancelled** still deletes its `HEAD` export. Test in Task 5 (`test_committed_export_is_removed_even_when_the_run_errors`).

---

### Task 1: Read-only git helpers

**Files:**
- Modify: `src/odoo_ci/gitutil.py`
- Test: `tests/test_gitutil.py`

**Interfaces:**
- Produces:
  - `changed_paths(repo: Path, base_sha: str, head: str | None = None) -> list[str]`: with `head`, the paths `git diff --name-only --no-renames base_sha head` lists, without untracked files, bytecode filtered as today. Without `head`, unchanged.
  - `untracked_files(repo: Path, pathspecs: list[str]) -> tuple[list[str], list[str]]`: `(untracked, ignored)` files under `pathspecs`, repo-relative, sorted. From `git ls-files -z --others --exclude-standard -- *pathspecs` and `git ls-files -z --others --ignored --exclude-standard -- *pathspecs`. Empty `pathspecs` gives `([], [])` without calling git (an empty pathspec means the whole repo).
  - `upstream_status(repo: Path) -> dict | None`: `None` on a detached HEAD (`current_branch` is None). Otherwise:
    - `ref` = `git rev-parse --abbrev-ref --symbolic-full-name @{u}` when it succeeds and `rev_parse(repo, ref)` resolves; else `origin/<branch>` when `refs/remotes/origin/<branch>` exists; else `None`;
    - with a ref, `behind, ahead` from `git rev-list --left-right --count <ref>...HEAD`;
    - return `{"ref": ref, "ahead": int, "behind": int}`, or `{"ref": None, "ahead": None, "behind": None}` with no ref;
    - every git call `check=False`.
  - `tracked_dirs(repo: Path) -> tuple[frozenset[str], frozenset[str]]`: `(dirs, gitlinks)` of the index, from `git ls-files -z --stage`. `gitlinks` are the paths with mode `160000`. `dirs` holds every proper ancestor directory of every entry (POSIX, never `""`).

- [ ] **Step 1: Write the failing tests** in `tests/test_gitutil.py` (use `make_repo`, `write_files`, `commit_all`, `add_origin`, `git` from `tests/helpers.py`):
  - `test_changed_paths_between_commits_ignore_the_working_tree`: base commit; head commit changes `m/a.py`; then the working tree changes `m/b.py` and adds untracked `m/c.py`. `changed_paths(repo, base, head=head) == ["m/a.py"]`.
  - `test_untracked_files_splits_untracked_and_ignored`: `.gitignore` `*.csv`. Untracked `m/x.txt`, `n/y.txt`, `docs/z.md`; ignored `m/d.csv`. `untracked_files(repo, ["m/", "n/"]) == (["m/x.txt", "n/y.txt"], ["m/d.csv"])`, and `untracked_files(repo, []) == ([], [])`.
  - `test_untracked_files_lists_odd_names_verbatim`: untracked `m/a b.xml`, `m/é.txt`, `m/q"uote.txt`; all three appear exactly as written.
  - `test_upstream_counts_commits_ahead_and_behind`:
    - `add_origin(repo, bare, ["main"])` then `git branch --set-upstream-to=origin/main`;
    - two local commits: `{"ref": "origin/main", "ahead": 2, "behind": 0}`;
    - push one commit to the bare repo from a clone, `git fetch`, then `behind == 1`.
  - `test_upstream_falls_back_to_origin_branch_without_tracking_config`: pushed with `add_origin`, no `--set-upstream-to`. `ref == "origin/main"`, `ahead == 0`.
  - `test_upstream_of_a_branch_never_pushed`: `{"ref": None, "ahead": None, "behind": None}`.
  - `test_upstream_whose_remote_branch_is_gone_falls_back`: on branch `feature`, pushed and set as upstream `origin/feature`, then `git update-ref -d refs/remotes/origin/feature`. No exception, and the result is `{"ref": None, "ahead": None, "behind": None}` (the fallback `origin/feature` is gone too).
  - `test_upstream_is_none_on_a_detached_head`: `git checkout -q --detach`, then `None`.
  - `test_tracked_dirs_lists_folders_and_submodules`:
    - tracked `a/b/c.py`, and a submodule added at `vendor/internal` (pattern of `test_export_tree_includes_initialized_submodules`), untracked `junk/x.py`;
    - `dirs == {"a", "a/b", "vendor"}`, `gitlinks == {"vendor/internal"}`; `.gitmodules` adds nothing to `dirs`.

- [ ] **Step 2: Run them and watch them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_gitutil.py`
Expected: FAIL. `untracked_files`, `upstream_status` and `tracked_dirs` cannot be imported, and `changed_paths` does not accept `head`.

- [ ] **Step 3: Implement the four functions in `src/odoo_ci/gitutil.py`.** Split `-z` output on `"\0"` and drop empty items. The shared `git()` helper strips the output, which is harmless with `-z`.

- [ ] **Step 4: Run the tests and make sure they pass**

Run: `uv run --extra dev python -m pytest -q tests/test_gitutil.py`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/gitutil.py tests/test_gitutil.py
git commit -m "gitutil: untracked and ignored files, upstream status, commit diffs, tracked folders"
```

### Task 2: Containers come from tracked paths in a checkout

**Files:**
- Modify: `src/odoo_ci/manifest.py:63-95` (`module_containers`)
- Test: `tests/test_manifest_scope.py`

**Interfaces:**
- Consumes: `gitutil.tracked_dirs(repo) -> (dirs, gitlinks)` (Task 1).
- Produces: `module_containers(tree, depth)` keeps its signature. When `(tree / ".git").exists()` (a checkout or a git worktree), `walk` keeps a child folder only if its path relative to `tree` is in `dirs`, equals a gitlink, or is under one. An untracked folder is neither a container nor searched. Without `.git` (an export), nothing changes. Add one docstring line saying this.

- [ ] **Step 1: Write the failing tests**
  - `test_module_containers_of_a_checkout_skip_untracked_and_ignored_folders`:
    - a repo with committed `vendor/x/__manifest__.py`, untracked `backup/old/y/__manifest__.py`, and `.gitignore` `ignored/` with `ignored/z/__manifest__.py`;
    - `module_containers(repo) == [repo / "vendor"]`.
  - `test_module_containers_of_a_checkout_include_submodules`: a submodule at `odoo-ps/psae-internal` holding module `m`. The result contains `repo / "odoo-ps" / "psae-internal"`.
  - `test_untracked_folder_does_not_trigger_the_submodule_only_check`: a committed root module `a` depending on `y`; `y` exists only in untracked `backup/old/y`. `submodule_only_deps(["a"], repo, scan_addons([repo])) == []`.
  - The existing `test_module_containers_*` tests (plain folders without `.git`) must still pass unchanged.

- [ ] **Step 2: Run them and watch them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_manifest_scope.py`
Expected: the first and third new tests FAIL (the untracked folders are returned or found). The submodule test may already pass.

- [ ] **Step 3: Implement the filter in `module_containers`** (`manifest.py` imports `tracked_dirs` from `.gitutil`).

- [ ] **Step 4: Run the tests and make sure they pass**

Run: `uv run --extra dev python -m pytest -q tests/test_manifest_scope.py tests/test_odoo_cmd.py`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/manifest.py tests/test_manifest_scope.py
git commit -m "Containers of a checkout are folders git tracks or submodules, never untracked folders"
```

### Task 3: `uncommitted.py`: find, classify, warn

**Files:**
- Create: `src/odoo_ci/uncommitted.py`
- Test: `tests/test_uncommitted.py`

**Interfaces:**
- Consumes: `gitutil.untracked_files` (Task 1), `manifest.read_manifest`, `manifest.ModuleInfo`, `scope.dependency_closure`. No import of `ui` (it pulls in `rich`): a local `_plural(n, word)` like `ui.plural`.
- Produces:

```python
EFFECTS = ("install", "tests", "other")
GROUP_TITLES = {"install": "breaks runbot's install", "tests": "runbot's tests differ", "other": "not seen"}
SHOWN = 10  # paths per group in the warning

@dataclass(frozen=True)
class Uncommitted:
    path: str      # repo-relative; an uncommitted module is "<module>/"
    ignored: bool
    effect: str    # one of EFFECTS
    why: str       # "" for "other"
    def to_json(self) -> dict: ...  # {"path", "ignored", "effect", "why"}

def is_noise(path: str) -> bool
def asset_matches(pattern: str, path: str) -> bool
def find_uncommitted(repo: Path, roots: list[str], index: dict[str, ModuleInfo]) -> list[Uncommitted]
def uncommitted_warning(found: list[Uncommitted]) -> str | None
```

Rules:
- `find_uncommitted` lists `untracked_files(repo, [f"{m}/" for m in roots if (repo / m).is_dir()])` and drops noise.
- **Uncommitted module:** `m/__manifest__.py` is among the found files. It gives one entry `m/`, with `ignored` true only if the manifest is ignored.
  - `install` if `m` is in `dependency_closure(committed_roots, index)`, where `committed_roots` excludes the uncommitted modules. `why`: `"module m is not committed; <first committed root whose closure has m> depends on it"`.
  - Otherwise `tests`, `why`: `"module m is not committed: runbot neither installs nor tests it"`.
- **Other files, first rule that matches** (manifest read from the working tree; a `ScopeError` means "no manifest refs"):
  1. `data` or `demo` entry: `f"{m}/{entry.lstrip('./')}" == path`. Effect `install`, `why` `"in m's manifest `data`"` (or `` `demo` ``).
  2. Python import:
     - for `p.py` the target is `p`, imported by `__init__.py` in the same folder;
     - for `pkg/__init__.py` the target is `pkg`, imported by the parent folder's `__init__.py`;
     - "imported": the importer `ast.parse`s (`SyntaxError`/`ValueError` means not imported) and has an `ImportFrom` with `level == 1` and either `module is None` and the target among the alias names, or `module.split(".")[0] == target`;
     - effect `tests` when the path's first part inside the module is `tests`, else `install`; `why` `"imported by <importer repo-relative path>"`;
     - special case: `m/tests/__init__.py` itself is `tests`, `why` `"Odoo loads m's tests from it"`.
  3. Assets: for each bundle in `assets` (a dict), each entry that is a string, or a list/tuple whose first item is not `"include"`/`"remove"` (pattern = its last item). If `asset_matches(pattern.lstrip("/"), path)`: effect `tests`, `why` `"in m's manifest `assets` (<bundle>)"`.
  4. Else `other`, `why` `""`.
- Result sorted by `(EFFECTS.index(effect), path)`.
- `asset_matches`: translate the glob to a regex that matches the whole path:
  - `**/` → `(?:.*/)?`;
  - a remaining `**` → `.*`;
  - `*` → `[^/]*`;
  - `?` → `[^/]`;
  - everything else `re.escape`d.
- `uncommitted_warning` returns `None` for `[]`, else this exact text (lines joined with `"\n  "`):

```
runbot will not see {_plural(n, 'path')} that {'is' if n == 1 else 'are'} not committed (it tests the pushed commit):
breaks runbot's install: psae_x/models/foo.py (imported by psae_x/models/__init__.py), psae_x/data/a.csv (in psae_x's manifest `data`, ignored by .gitignore)
runbot's tests differ: …
not seen: psae_x/static/img/a.png, … and 3 more
fix: `git add` them (ignored files need `git add -f`), or test what runbot sees with `odoo-ci run --committed`
```

  - Groups with no entries are left out.
  - Each item is `path`, followed by ` (<why>[, ]ignored by .gitignore)` when either part exists.
  - At most `SHOWN` items per group, then `, … and K more`.

- [ ] **Step 1: Write the failing tests** in `tests/test_uncommitted.py`. Repos come from `make_repo`/`write_files`; `index = scan_addons([repo])`; `roots = client_modules(repo)`.
  - `test_untracked_and_ignored_files_in_module_folders_are_found`:
    - `.gitignore` `*.csv`; untracked `m/x.txt`, ignored `m/d.csv`, untracked `docs/notes.md`;
    - paths `["m/d.csv", "m/x.txt"]` (both `other`), `ignored` True for `m/d.csv` only.
  - `test_bytecode_and_editor_noise_are_dropped`: `m/__pycache__/a.cpython-312.pyc`, `m/a.pyc`, `m/.idea/w.xml`, `m/a.py.swp`, `m/a.py~`, `m/a.py.orig` give `[]`.
  - `test_files_in_the_manifest_data_or_demo_break_the_install`: manifest `data=["views/v.xml"]`, `demo=["demo/d.xml"]`; both untracked, effect `install`, `why` `"in m's manifest `data`"` and `` "in m's manifest `demo`" ``.
  - `test_an_imported_python_file_breaks_the_install`:
    - `m/models/__init__.py` (committed `from . import a`, now edited to `from . import a, b\nfrom .c import X`);
    - untracked `m/models/b.py` and `m/models/c/__init__.py`;
    - both `install`, `why` `"imported by m/models/__init__.py"`.
  - `test_a_python_file_nobody_imports_is_other`.
  - `test_an_imported_test_file_changes_runbots_tests`:
    - committed `m/tests/__init__.py` edited to import `test_new`, untracked `m/tests/test_new.py`: effect `tests`;
    - in another module `n`, an untracked whole `n/tests/` package gives `n/tests/__init__.py` `tests`.
  - `test_an_uncommitted_module_is_one_entry`:
    - committed `m` depends on `n`; `n` (manifest and files) and `o` are untracked;
    - result is exactly `[Uncommitted("n/", False, "install", "module n is not committed; m depends on it"), Uncommitted("o/", False, "tests", "module o is not committed: runbot neither installs nor tests it")]`.
  - `test_files_matching_an_assets_glob_change_runbots_tests`: `assets={"web.assets_backend": ["m/static/src/**/*", ("include", "web._assets_helpers")]}`; untracked `m/static/src/js/a.js` is `tests`, `why` `"in m's manifest `assets` (web.assets_backend)"`.
  - `test_asset_matches` (parametrized): `("m/static/src/**/*", "m/static/src/js/a.js", True)`, `("m/static/src/*.js", "m/static/src/js/a.js", False)`, `("m/static/src/**/*.scss", "m/static/src/a.scss", True)`, `("m/static/src/a?.js", "m/static/src/ab.js", True)`, `("m/static/src/a.js", "m/static/src/a_js", False)`.
  - `test_unparseable_manifest_or_init_is_not_a_crash`: a manifest edited to `{"data": [`, and a `models/__init__.py` with `from . import (`. Untracked files under them are `other`, with no exception.
  - `test_warning_text_groups_paths_by_effect`: one `install` (ignored) and one `other` entry. Assert the exact string, per the template above.
  - `test_warning_caps_each_group`: 13 `other` entries; the `not seen` line holds 10 paths and ends `, … and 3 more`.
  - `test_no_warning_when_everything_is_committed`: `uncommitted_warning([]) is None`.

- [ ] **Step 2: Run them and watch them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_uncommitted.py`
Expected: FAIL. `odoo_ci.uncommitted` does not exist.

- [ ] **Step 3: Implement `src/odoo_ci/uncommitted.py`** per the rules above. Add a module docstring that cites runbot's `git ls-files --with-tree` / `git archive` (`commit.py:69-136`).

- [ ] **Step 4: Run the tests and make sure they pass**

Run: `uv run --extra dev python -m pytest -q tests/test_uncommitted.py`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/uncommitted.py tests/test_uncommitted.py
git commit -m "uncommitted: files in module folders runbot will not see, and what they break there"
```

### Task 4: Runs report uncommitted files and the upstream

**Files:**
- Modify: `src/odoo_ci/store.py` (`MIGRATIONS`, `JSON_COLUMNS`, `RUN_FIELDS`, `_with_counts`; `SCHEMA` unchanged)
- Modify: `src/odoo_ci/runner.py:219-245` (`_execute`, resolve and scope steps)
- Test: `tests/test_store.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: `upstream_status` (Task 1), `find_uncommitted`, `uncommitted_warning`, `Uncommitted.to_json` (Task 3).
- Produces:
  - Run fields `uncommitted_files: list[dict]` (`[]` for old runs and for runs that do not check), `upstream: dict | None`, `committed: bool` (`bool(args.get("committed"))`, derived in `_with_counts`, never stored).
  - New columns via `MIGRATIONS`: `("runs", "uncommitted_json", "TEXT")`, `("runs", "upstream_json", "TEXT")`; `JSON_COLUMNS` maps them to `uncommitted_files` and `upstream`; `RUN_FIELDS` gains both.
  - Runner:
    - the first `update_run` also stores `upstream=None if on_base else upstream_status(root)`;
    - right after `roots = client_modules(...)` and before the submodule check, when the run is neither on base nor committed (`committed` is `False` until Task 5): `found = find_uncommitted(root, roots, index)`, store `uncommitted_files=[f.to_json() for f in found]`, and add `uncommitted_warning(found)` when it is not `None`;
    - an `OdooCiError` there becomes the warning `f"could not list the files runbot will not see: {e}"` and the run goes on.

- [ ] **Step 1: Write the failing tests**
  - `tests/test_store.py::test_runs_carry_uncommitted_files_upstream_and_committed`:
    - a new run has `uncommitted_files == []`, `upstream is None`, `committed is False`;
    - after `update_run(id, uncommitted_files=[{"path": "m/a.py", "ignored": False, "effect": "install", "why": "x"}], upstream={"ref": "origin/x", "ahead": 2, "behind": 0})`, `get_run` and `list_runs` return them;
    - a run created with `args={"committed": True, ...}` has `committed is True`.
  - `tests/test_runner_odoo.py::test_a_run_names_the_files_runbot_will_not_see`:
    - append `"from . import wizard\n"` to `odooci_fixture_two/__init__.py` and write untracked `odooci_fixture_two/wizard.py` (`X = 1\n`);
    - `start(stack, "module", modules=["odooci_fixture_two"])`; in `finally`, restore `__init__.py` and unlink `wizard.py`;
    - assert `run["status"] == "passed"`;
    - `run["uncommitted_files"] == [{"path": "odooci_fixture_two/wizard.py", "ignored": False, "effect": "install", "why": "imported by odooci_fixture_two/__init__.py"}]`;
    - one warning starting `"runbot will not see 1 path that is not committed"`;
    - `run["upstream"] == {"ref": None, "ahead": None, "behind": None}` (the fixture branch is never pushed; only `staging` is).
  - Extend `test_baseline_runs_the_base_branch_not_the_working_tree`: `run["upstream"] is None and run["uncommitted_files"] == []`.

- [ ] **Step 2: Run them and watch them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_store.py`, then the real-Odoo prefix with `tests/test_runner_odoo.py -k "will_not_see or baseline_runs"` as a background task.
Expected: FAIL. The store has no `uncommitted_files` key (KeyError); the runner stores nothing.

- [ ] **Step 3: Implement the store fields and the runner wiring.**

- [ ] **Step 4: Run the tests and make sure they pass**

Run: `uv run --extra dev python -m pytest -q`, then the same real-Odoo selection in the background.
Expected: PASS (unit: every test; real Odoo: 2 passed).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/store.py src/odoo_ci/runner.py tests/test_store.py tests/test_runner_odoo.py
git commit -m "Runs warn about files runbot will not see and record the branch's upstream"
```

### Task 5: `--committed`: test the HEAD export

**Files:**
- Modify: `src/odoo_ci/changes.py:53-110` (`analyse_changes`, `_changed_lines`, `_python`, `_client_references` call)
- Modify: `src/odoo_ci/runner.py` (`execute`, `_execute`, `_select`)
- Modify: `src/odoo_ci/daemon/app.py` (`RunCreate`, `create_run`, `rerun_failed`)
- Modify: `src/odoo_ci/cli.py:196-232` (`run`)
- Test: `tests/test_changes.py`, `tests/test_daemon.py`, `tests/test_cli.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: `changed_paths(repo, base, head=...)` (Task 1), `gitutil.export_tree(repo, sha, dest) -> list[str]`.
- Produces:
  - `analyse_changes(repo, base_sha, paths, index, known_models, members=None, *, tree: Path | None = None, head: str | None = None)`:
    - `tree` (default `repo`) is where the head files and the indexed modules live: `module_for_path`, `changed_modules`, the `relative_to`, reading `new`, and `_client_references(tree, index)`;
    - `repo` is still used for `git show base:path`;
    - `head`, when set, makes `_changed_lines` diff `base_sha head -- path` instead of `base_sha -- path`, threaded through `_python`.
  - `runner.COMMITTED_TREE = "committed"`.
  - In `_execute`:
    - `committed = bool(args.get("committed")) and not on_base`;
    - `head = rev_parse(root, "HEAD")`;
    - when committed, `tree = rdir / COMMITTED_TREE`: `shutil.rmtree` it first, then `export_tree(root, head, tree)`, with each returned string added as a warning;
    - changed paths use `changed_paths(root, base, head=head if committed else None)`, with `changed_modules(..., tree, index)`;
    - the uncommitted check (Task 4) is skipped when committed.
  - `_select(..., repo: Path, tree: Path, head: str | None, base, ...)` passes them to `analyse_changes` and keeps `cacheable=lambda info: not info.path.is_relative_to(tree)`.
  - In `execute`'s `finally`: `shutil.rmtree(self.cfg.data_dir / "runs" / str(run_id) / COMMITTED_TREE, ignore_errors=True)`.
  - Daemon:
    - `RunCreate.committed: bool = False`;
    - `create_run` returns 400 `"--committed does not apply to base-branch runs"` for `committed` with mode `baseline` or `basecheck`;
    - `rerun_failed` sets `args["committed"] = bool(run["args"].get("committed"))`.
  - CLI: `--committed` (`help="Test the last commit (HEAD) as runbot will, ignoring uncommitted and untracked files."`). The body gets `"committed": committed`. With `--failed`, it is `committed or finished[0]["args"].get("committed", False)`.

- [ ] **Step 1: Write the failing tests**
  - `tests/test_changes.py::test_analyse_changes_of_a_commit_read_the_export_not_the_working_tree`:
    - a module `m` with `models/a.py` defining class `A` with methods `f` and `g`;
    - the head commit changes `f`; the working tree then changes `g`, uncommitted;
    - `export_tree(repo, head, tmp_path / "exp")`, `index = scan_addons([tmp_path / "exp"])`;
    - `analyse_changes(repo, base, changed_paths(repo, base, head=head), index, known, members=..., tree=tmp_path / "exp", head=head)` (build `known`/`members` as the neighbouring `test_changes.py` tests do);
    - the reasons for the model name `f`, never `g`; `changes.modules == ["m"]`.
  - `tests/test_daemon.py`:
    - `test_committed_flag_is_kept_and_inherited_by_rerun_failed`: create with `committed=True`, then `args["committed"] is True`; after `rerun-failed`, the new run's `args["committed"] is True`;
    - add `({"mode": "baseline", "committed": True}, "--committed does not apply")` to the `test_bad_requests_are_400_with_a_reason` parameters.
  - `tests/test_cli.py`:
    - `test_run_committed_sends_the_flag`: posted body `committed is True`, and `False` without the flag;
    - `test_run_failed_keeps_the_source_runs_committed_flag`.
  - `tests/test_runner_odoo.py::test_committed_run_tests_head_not_the_working_tree`:
    - patch `odooci_fixture/tests/test_fixture.py` in the working tree (replace the deliberate failure with `pass`, as `test_baseline_runs_the_base_branch_not_the_working_tree` does);
    - also write untracked `odooci_fixture/extra.txt`;
    - `start(stack, "module", modules=["odooci_fixture"], committed=True)`;
    - `outcomes(...)[("TestFixtureOutcomes", "test_fail")] == "fail"`, `run["committed"] is True`, `run["uncommitted_files"] == []`;
    - `not (stack.runner.cfg.data_dir / "runs" / str(run["id"]) / "committed").exists()`.
  - `tests/test_runner_odoo.py::test_committed_export_is_removed_even_when_the_run_errors`: `start(stack, "module", modules=["not_a_module"], committed=True)` gives `status == "error"`, and the `committed` folder is gone.

- [ ] **Step 2: Run them and watch them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_changes.py tests/test_daemon.py tests/test_cli.py`, then the real-Odoo prefix with `tests/test_runner_odoo.py -k committed` in the background.
Expected: FAIL. `analyse_changes` and `changed_paths` reject the new keywords; `RunCreate` drops `committed`; the CLI has no `--committed`; the runner tests the working tree, so `test_fail` passes.

- [ ] **Step 3: Implement `analyse_changes` `tree`/`head`, the runner's committed tree and cleanup, the daemon fields and the CLI flag.**

- [ ] **Step 4: Run the tests and make sure they pass**

Run: `uv run --extra dev python -m pytest -q`, then the real-Odoo `-k "committed or fast_run or will_not_see"` selection in the background.
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/changes.py src/odoo_ci/runner.py src/odoo_ci/daemon/app.py src/odoo_ci/cli.py \
        tests/test_changes.py tests/test_daemon.py tests/test_cli.py tests/test_runner_odoo.py
git commit -m "run --committed tests the HEAD export, as runbot does"
```

### Task 6: Summary line and doctor

**Files:**
- Modify: `src/odoo_ci/ui.py:170-180` (`base_text`), `:325-328` (`render_run`)
- Modify: `src/odoo_ci/doctor.py:172-194` (`_repo_checks`)
- Test: `tests/test_ui.py`, `tests/test_doctor.py`

**Interfaces:**
- Consumes: run fields `committed`, `dirty`, `upstream` (Task 4); `find_uncommitted` (Task 3).
- Produces:
  - `ui.push_text(upstream: dict | None) -> str`:
    - `None` → `""`;
    - `ref` None → `"branch not pushed"`;
    - ahead `a` > 0 and behind `b` > 0 → `f"{plural(a, 'commit')} not pushed, {b} behind ({ref})"`;
    - only ahead → `f"{plural(a, 'commit')} not pushed ({ref})"`;
    - only behind → `f"{b} behind {ref}"`;
    - both 0 → `""`.
  - `ui.tree_text(run: dict) -> str` gives the parts after `base @ sha`, joined with `f" {DOT} "`:
    - `"committed files only (uncommitted changes not tested)"` when committed and dirty;
    - `"committed files only"` when committed and clean;
    - `"with uncommitted changes"` when dirty;
    - then `push_text`.
    - Both `base_text` and `render_run`'s base line use it (`render_run` still prints nothing extra for base-branch modes).
  - `doctor._uncommitted_check(project, roots) -> Check`, named `"client files"`, appended in `_repo_checks` before the requirements check. With `found = find_uncommitted(project.root, roots, scan_addons([project.root]))`:
    - none → OK `"every file in the module folders is committed"`;
    - only `other` → OK `f"{plural(n, 'uncommitted path')} runbot will not see, none needed (e.g. {found[0].path})"`;
    - any `install`/`tests` → WARN `f"runbot will not see {plural(k, 'uncommitted path')} that {'break its install' if any install else 'change its tests'}: {first 5 paths joined ', '}{', …' if k > 5}"`, with fix `f"git -C {project.root} add{' -f' if any needed is ignored} -- {' '.join(shlex.quote(p) for p in needed paths)}"`.

- [ ] **Step 1: Write the failing tests**
  - `tests/test_ui.py::test_run_header_says_how_far_the_branch_is_from_its_upstream` (parametrized over `upstream`, `dirty`, `committed`):
    - `{"ref": "origin/x", "ahead": 2, "behind": 0}`, dirty → `"run 42 · fast · psae-acme 18.0 · base @ 1a2b3c4 · with uncommitted changes · 2 commits not pushed (origin/x)"`;
    - `{"ref": None, "ahead": None, "behind": None}`, clean → `"… · base @ 1a2b3c4 · branch not pushed"`;
    - `{"ref": "origin/x", "ahead": 1, "behind": 3}` → `"… · 1 commit not pushed, 3 behind (origin/x)"`;
    - `{"ref": "origin/x", "ahead": 0, "behind": 0}` → no push part;
    - committed and dirty → `"… · committed files only (uncommitted changes not tested)"`.
    - The existing assertions at `tests/test_ui.py:98` and `:165` keep passing.
  - `tests/test_ui.py::test_summary_base_line_uses_the_same_text`: `render_run` output contains `"base @ 1a2b3c4 · committed files only · 2 commits not pushed (origin/x)"`.
  - `tests/test_doctor.py::test_client_files_check_names_what_runbot_needs`:
    - a client repo (as in `test_repo_check_resolves_the_project`) with an untracked `m/models/b.py` imported by an edited `m/models/__init__.py`;
    - the `client files` check is WARN, its detail contains `"m/models/b.py"`, its fix starts `f"git -C {repo} add -- "`;
    - with that file committed it is OK `"every file in the module folders is committed"`.

- [ ] **Step 2: Run them and watch them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_ui.py tests/test_doctor.py`
Expected: FAIL. No push text or committed text; no `client files` check.

- [ ] **Step 3: Implement `push_text`, `tree_text` and the doctor check.**

- [ ] **Step 4: Run the tests and make sure they pass**

Run: `uv run --extra dev python -m pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/ui.py src/odoo_ci/doctor.py tests/test_ui.py tests/test_doctor.py
git commit -m "Summary says committed-only and unpushed commits; doctor checks uncommitted client files"
```

### Task 7: Docs, full suite, handoff

**Files:**
- Modify: `docs/cli-json.md`, `docs/guide.md`, `skill/odoo-ci/SKILL.md`, `docs/backlog.md`, `docs/roadmap.md`, `docs/measurements/runbot-coverage.md`
- Create: `docs/handoff/2026-10-22-uncommitted-files-done.md`
- Test: `tests/test_docs.py`

- [ ] **Step 1: Write the failing test** `tests/test_docs.py::test_contract_and_guide_cover_what_runbot_will_not_see`: `docs/cli-json.md` contains `'"uncommitted_files"'`, `'"upstream"'`, `'"committed"'`; `docs/guide.md` and `skill/odoo-ci/SKILL.md` contain `"--committed"`.

- [ ] **Step 2: Run it and watch it fail**

Run: `uv run --extra dev python -m pytest -q tests/test_docs.py`
Expected: FAIL

- [ ] **Step 3: Update the docs:**
  - **`cli-json.md`:** the run example and bullets gain:
    - `uncommitted_files` (entries `{path, ignored, effect, why}`; effects `install` | `tests` | `other`; `[]` when the run did not check: base-branch and `--committed` runs);
    - `upstream` (`null` on a detached HEAD and base-branch runs; `ref: null` = branch not pushed; local refs, as of the last fetch);
    - `committed`, and `args.committed`.
  - **`guide.md`:** the daily loop gets `odoo-ci run --committed` with a one-line comment. Add a short paragraph under "Reading results": the "runbot will not see" warning, its three groups, and the summary's push status.
  - **`SKILL.md`:** before asking for review, act on a "breaks runbot's install" warning (`git add`), or run `--committed`.
  - **`backlog.md`:**
    - remove the "Runbot tests the pushed commit" item and the "Containers come from the working checkout's folders" item;
    - add under "Runbot parity": "`git archive` drops `export-ignore` files (`.gitattributes`); `--committed` matches it, the uncommitted warning does not check it";
    - add under "Runbot parity": "files referenced only from XML/Python (`t-call`, `file_open`, images) are `other`".
  - **`roadmap.md`:** tick row 1.
  - **`runbot-coverage.md`:** mark gap 1 covered and name `uncommitted.py`, `--committed`.

- [ ] **Step 4: Run the unit suite, then the full real-Odoo suite in the background**

Run: `uv run --extra dev python -m pytest -q`
Expected: PASS (376 passed today, plus the new tests)

Run (background): the real-Odoo prefix, then `uv run --extra dev python -m pytest -q`
Expected: PASS, 400 runner-level tests plus the new unit tests: 397 on 2026-10-21, plus 3 new real-Odoo tests (Task 4: `test_a_run_names_the_files_runbot_will_not_see`; Task 5: the two `committed` tests). Report the exact counts in the handoff.

- [ ] **Step 5: Write the handoff** `docs/handoff/2026-10-22-uncommitted-files-done.md`, in the format of `2026-10-21-venv-check-done.md`:
  - State, with the calls made while planning;
  - test counts;
  - the final review's findings;
  - "Next" from `docs/roadmap.md` row 2, with its brief;
  - Lessons;
  - the prompt for the next agent.

- [ ] **Step 6: Commit**

```bash
git add docs/cli-json.md docs/guide.md skill/odoo-ci/SKILL.md docs/backlog.md docs/roadmap.md \
        docs/measurements/runbot-coverage.md docs/handoff/2026-10-22-uncommitted-files-done.md tests/test_docs.py
git commit -m "Docs and handoff: what runbot will not see, --committed"
```
