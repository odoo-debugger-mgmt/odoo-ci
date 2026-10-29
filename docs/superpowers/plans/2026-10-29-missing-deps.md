# Missing Dependencies Explained Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A client module's dependency that is not on the addons path gives one error per missing module. The
error names the submodule that provides it (initialized) or may provide it (not initialized), with the command and
the psxrunbot consequence, in `run` and in `doctor --repo`.

**Architecture:** One helper in `scope.py` finds the missing modules (walking the roots' dependencies) and their
source. A second helper turns each one into a message and a fix. The runner raises one `ScopeError` with every
message before `compute_scope`, replacing `submodule_only_deps`. Doctor builds the same index from the configured
checkouts and adds a `dependencies` check with the same text.

**Tech Stack:** Python 3.12, pytest, git (local repos with `git submodule add` in tests).

**Spec:** `docs/superpowers/specs/2026-10-29-setup-flow-design.md`, section "D. Submodules, explained where they
bite" (and Goals 4, Verification).

Work on a branch `missing-deps` from `main`.

## Global Constraints

- CLAUDE.md rules: TDD (failing test first); commit after each task, message ending
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; stage files explicitly (never `git add -A`).
- Never modify developer checkouts: doctor reads the odoo/enterprise checkouts' files and runs read-only git only.
- The JSON contract only grows: doctor gains a check named `dependencies`; nothing else changes shape.
- No new error class: the run raises `ScopeError`. `dependency_closure` keeps its own error for anything else (a
  module that is present but not installable).
- Submodules come from the tested commit (`gitutil.submodules(repo_root, sha)`). "Not initialized" means
  `not (repo_root / path / ".git").exists()`, the test `export_tree` already uses.
- Precedence: an initialized submodule that provides the module wins; otherwise every uninitialized submodule is
  listed as a possible provider; otherwise the source is unknown.
- Paths in shell commands go through `shlex.quote`.
- Tests: `uv run --extra dev python -m pytest -q`. Real Odoo tests (Task 2) need
  `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0
  ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata`.

## Decisions made in this plan (check these)

1. Commands name the repo: `git -C <repo> submodule update --init <path>`, not the spec example's bare form. The
   run's error is read in a CLI that may run elsewhere.
2. One error per missing module, with the shortest needed-by chain (breadth-first from the sorted roots). Other
   modules that need it too are not listed.
3. The export warning "submodule X is not initialized … its modules are not available" stays. The new error now
   names the submodule, which links the two messages.
4. Doctor indexes the configured checkouts' working trees (no export): module presence is all it needs. It skips
   the check when the version is not configured or its odoo checkout has no `odoo/addons/base`. The version
   checks already report those, and a missing `base` would make every dependency look missing.
5. Doctor prints a `dependencies` OK line when nothing is missing.

## Review Focus

1. Doctor with an odoo source path that is missing or not an Odoo tree: no `dependencies` FAIL flood (anti-goal "a
   doctor that cries wolf"). Task 3 test `test_dependency_check_is_skipped_without_an_odoo_checkout`.
2. Two client modules need the same missing module: one error, not two. Task 1 test
   `test_a_module_two_roots_need_is_reported_once`.
3. A repo path with a space: the printed `git -C` command still works when pasted. Task 1 test
   `test_commands_quote_the_repo_path`.
4. A module that is present but not installable: not reported as missing, and `dependency_closure` still raises
   its own error. Task 1 test `test_a_present_uninstallable_module_is_left_to_dependency_closure`.
5. An uninitialized submodule that nothing needs: the run goes on, and doctor keeps its "not needed" OK line.
   Task 3 test `test_an_unneeded_uninitialized_submodule_keeps_the_ok_line`. The run side is covered by the
   existing real-Odoo runs, whose fixture has no submodule; Task 1's helper returns `[]` for it.

---

### Task 1: The helper and its messages (`scope.py`)

**Files:**
- Modify: `src/odoo_ci/scope.py` (add after `submodule_only_deps`, which Task 2 removes)
- Modify: `tests/helpers.py` (`uninit_clone`, shared with Task 3)
- Test: `tests/test_manifest_scope.py` (new tests; the old `submodule_only_deps` tests go in Task 2)

**Interfaces:**
- Produces:
  ```python
  @dataclass(frozen=True)
  class MissingDependency:
      module: str
      needed_by: tuple[str, ...]          # from a root to the module that lists it in depends
      submodule: str | None = None        # initialized submodule (path relative to the tree) that provides it
      uninitialized: tuple[str, ...] = () # submodules not checked out, which may provide it

  def missing_dependencies(roots: Iterable[str], tree: Path, index: dict[str, ModuleInfo],
                           repo_root: Path, sha: str) -> list[MissingDependency]
  def explain_missing(dep: MissingDependency, *, repo_root: Path, submodules_on: bool,
                      addons_path: Sequence[Path]) -> tuple[str, str]   # (message, fix)
  SUBMODULE_RUNBOT_NOTE: str
  ```
- Leaves `submodule_only_deps` in place: its only caller, `runner.py`, switches in Task 2, which removes it.

`missing_dependencies` walks breadth-first from `roots` in their order. A module is reachable through `index`, or
through a module an initialized submodule provides (`module_containers(tree)`, as `submodule_only_deps` does now).
For every `depends` entry of a reached module:
- in `index`: walk on;
- else provided by an initialized submodule: record it with `submodule=<container path>`, and walk on through its
  manifest;
- else: record it with `uninitialized=` the submodules at `sha` that are not checked out (empty tuple: unknown).

The first record of a module wins. A root that is in neither `index` nor a submodule is skipped:
`dependency_closure` reports it.

- [ ] **Step 1: Write the failing tests**

Fixtures: the file's existing `mod()` and `std`. Add to `tests/helpers.py` a helper `uninit_clone(tmp_path,
files, sub_files, sub_path="psae-internal", branch="main") -> Path`. It builds a repo `sub` from `sub_files`
and a repo `parent` (on `branch`) from `files`, runs
`git -c protocol.file.allow=always submodule add -q <sub> <sub_path>` in `parent`, commits, and returns
`git clone -q parent clone` without `--recurse-submodules` (pattern: `test_gitutil.py:77`). `manifest()` and
`make_repo` come from `tests.helpers`.

```python
def test_missing_dependency_from_an_initialized_submodule(tmp_path, std):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest(depends=["inner", "product"]),
                                      "psae-internal/inner/__manifest__.py": manifest()})
    without = scan_addons([repo, std])
    assert missing_dependencies(["a"], repo, without, repo, "HEAD") == [
        MissingDependency("inner", ("a",), submodule="psae-internal")]
    assert missing_dependencies(["a"], repo, scan_addons([repo, repo / "psae-internal", std]), repo, "HEAD") == []

def test_missing_dependency_names_a_nested_submodule_by_its_path(tmp_path, std):
    # as above with "odoo-ps/psae-internal/deep/__manifest__.py" -> submodule="odoo-ps/psae-internal"

def test_missing_dependency_from_an_uninitialized_submodule(tmp_path, std):
    clone = uninit_clone(tmp_path, {"a/__manifest__.py": manifest(depends=["inner"])},
                         {"inner/__manifest__.py": manifest()})
    assert missing_dependencies(["a"], clone, scan_addons([clone, std]), clone, "HEAD") == [
        MissingDependency("inner", ("a",), uninitialized=("psae-internal",))]

def test_an_initialized_provider_wins_over_uninitialized_submodules(tmp_path, std):
    clone = uninit_clone(tmp_path, {"a/__manifest__.py": manifest(depends=["inner"]),
                                    "vendor/inner/__manifest__.py": manifest()},
                         {"other/__manifest__.py": manifest()})
    assert missing_dependencies(["a"], clone, scan_addons([clone, std]), clone, "HEAD") == [
        MissingDependency("inner", ("a",), submodule="vendor")]

def test_a_missing_module_with_no_submodule_is_unknown(tmp_path, std):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest(depends=["b"]),
                                      "b/__manifest__.py": manifest(depends=["ghost"])})
    assert missing_dependencies(["a"], repo, scan_addons([repo, std]), repo, "HEAD") == [
        MissingDependency("ghost", ("a", "b"))]

def test_a_module_two_roots_need_is_reported_once(tmp_path, std):
    # roots ["a", "b"], both depend on "ghost" -> [MissingDependency("ghost", ("a",))]

def test_a_present_uninstallable_module_is_left_to_dependency_closure(tmp_path, std):
    # "a" depends on "old"; "old" has installable=False
    # missing_dependencies(...) == [] and dependency_closure(["a"], index) raises ScopeError "not installable"

def test_an_untracked_folder_is_no_provider(tmp_path):   # successor of test_untracked_folder_does_not_trigger_…
    repo = make_repo(tmp_path / "r", {"a/__init__.py": "", "a/__manifest__.py": manifest(depends=["y"])})
    write_files(repo, {"backup/old/y/__manifest__.py": manifest()})
    assert missing_dependencies(["a"], repo, scan_addons([repo]), repo, "HEAD") == [MissingDependency("y", ("a",))]
```

The message tests use `root = Path("/w/psae-x")` and `NOTE = SUBMODULE_RUNBOT_NOTE`. Exact copy:

```python
NOTE_TEXT = ('psxrunbot does not mount submodules: its install of this repo fails the same way (build 801228); '
             'the lasting fix is copying the module into the repo or a psxrunbot trigger dependency '
             '(docs/backlog.md "Submodules").')

def test_explain_an_uninitialized_submodule():
    dep = MissingDependency("base_record_rules", ("psae_product_visibility",), uninitialized=("psae-internal",))
    assert SUBMODULE_RUNBOT_NOTE == NOTE_TEXT
    assert explain_missing(dep, repo_root=root, submodules_on=False, addons_path=[]) == (
        "`base_record_rules` (needed by psae_product_visibility) is not on the addons path. The repo's submodule "
        "`psae-internal` is not initialized and may provide it: `git -C /w/psae-x submodule update --init "
        "psae-internal`, then `submodules = true` in `.odoo-ci.toml` to test with it. " + NOTE_TEXT,
        "git -C /w/psae-x submodule update --init psae-internal, then submodules = true in .odoo-ci.toml")
    message, fix = explain_missing(dep, repo_root=root, submodules_on=True, addons_path=[])
    assert "update --init psae-internal`. psxrunbot" in message and "submodules = true" not in message
    assert fix == "git -C /w/psae-x submodule update --init psae-internal"

def test_explain_several_uninitialized_submodules():
    dep = MissingDependency("x", ("a",), uninitialized=("one", "two"))
    message, fix = explain_missing(dep, repo_root=root, submodules_on=False, addons_path=[])
    assert ("The repo's submodules `one`, `two` are not initialized and one of them may provide it: "
            "`git -C /w/psae-x submodule update --init one two`") in message

def test_explain_an_initialized_submodule():
    dep = MissingDependency("inner", ("a",), submodule="psae-internal")
    assert explain_missing(dep, repo_root=root, submodules_on=False, addons_path=[]) == (
        "`inner` (needed by a) is not on the addons path: it is only in the repo's submodule `psae-internal`, "
        "which odoo-ci leaves out by default, as psxrunbot does. Set `submodules = true` in `.odoo-ci.toml` to "
        "test with it. " + NOTE_TEXT,
        "submodules = true in .odoo-ci.toml (psxrunbot still fails: copy the module into the repo)")

def test_explain_an_unknown_module():
    dep = MissingDependency("ghost", ("a", "b"))
    assert explain_missing(dep, repo_root=root, submodules_on=False,
                           addons_path=[root, Path("/src/odoo/addons")]) == (
        "`ghost` (needed by a -> b) is not on the addons path: /w/psae-x, /src/odoo/addons.",
        "check the depends of b in its __manifest__.py, or add `ghost` to the repo")

def test_commands_quote_the_repo_path():
    dep = MissingDependency("x", ("a",), uninitialized=("psae-internal",))
    message, fix = explain_missing(dep, repo_root=Path("/w/my repo"), submodules_on=True, addons_path=[])
    assert "git -C '/w/my repo' submodule update --init psae-internal" in message
    assert fix == "git -C '/w/my repo' submodule update --init psae-internal"
```

- [ ] **Step 2: Run the tests to see them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_manifest_scope.py`
Expected: ImportError on `MissingDependency` / `missing_dependencies` / `explain_missing`.

- [ ] **Step 3: Implement `MissingDependency`, `missing_dependencies`, `explain_missing` and
  `SUBMODULE_RUNBOT_NOTE` in `src/odoo_ci/scope.py`** (`scope.py` imports `submodules` from `.gitutil`)

- [ ] **Step 4: Run the tests to see them pass**

Run: `uv run --extra dev python -m pytest -q tests/test_manifest_scope.py` → all pass. Then the full suite:
`uv run --extra dev python -m pytest -q` → no failures.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/scope.py tests/helpers.py tests/test_manifest_scope.py
git commit -m "Scope: missing_dependencies names the submodule that provides or may provide a missing module"
```

### Task 2: The run raises one error per missing module (`runner.py`)

**Files:**
- Modify: `src/odoo_ci/runner.py:487-493` (the `if not settings.submodules:` block in `_execute_run`)
- Modify: `src/odoo_ci/scope.py` (remove `submodule_only_deps`, now unused)
- Test: `tests/test_runner_odoo.py` (update `test_module_needed_only_from_a_submodule_fails_like_runbot`, add one);
  `tests/test_manifest_scope.py` (remove the three `submodule_only_deps` tests and its import; Task 1's tests
  cover the same cases)

**Interfaces:**
- Consumes: `missing_dependencies`, `explain_missing` from Task 1.

The check now runs whatever `settings.submodules` is, right where the old block was (after `_precommit`, before
`compute_scope`):

```python
missing = missing_dependencies(roots, tree, index, root, base if on_base else head)
if missing:
    raise ScopeError("\n".join(explain_missing(m, repo_root=root, submodules_on=settings.submodules,
                                               addons_path=env.addons_path)[0] for m in missing))
```

- [ ] **Step 1: Write the failing tests** (real Odoo; they never reach a template build)

Update `test_module_needed_only_from_a_submodule_fails_like_runbot`: keep its setup, and assert
`"is only in the repo's submodule `psae-internal`" in run["error"]` and `"build 801228" in run["error"]`.

Add `test_a_module_from_an_uninitialized_submodule_gets_one_error_before_any_template`:
- build `sub` (`inner_tool/__init__.py`, `inner_tool/__manifest__.py` with `license="LGPL-3"`);
- build a parent repo on branch `f"{stack.version}-uninit"` with `psae_needs_inner` depending on `inner_tool`;
- `submodule add` it as `psae-internal`, commit, then `git clone` without submodules;
- `add_origin` the clone with `["staging"]`;
- run mode `module` on `psae_needs_inner`, as the test above does.

Assert:
- `run["status"] == "error"`;
- `"submodule `psae-internal` is not initialized and may provide it" in run["error"]`;
- `"not available or not installable" not in run["error"]`;
- no template row has the run's project id: `[t for t in stack.store.list_templates() if t["project_id"] == pid] == []`.

- [ ] **Step 2: Run them to see them fail**

Run (in the background, about 2 min):
`ODOOCI_TEST_ODOO=… ODOOCI_TEST_VENV=… ODOOCI_TEST_DATA=… uv run --extra dev python -m pytest -q tests/test_runner_odoo.py -k submodule`
Expected: both fail on the message assertions. The new test's error today is "module 'inner_tool' … is not
available or not installable".

- [ ] **Step 3: Put the check in place** (the code block above). Remove `submodule_only_deps` from `scope.py`,
  its import in `runner.py`, and its tests.

- [ ] **Step 4: Run them to see them pass**: the same command → 2 passed. Then `uv run --extra dev python -m pytest -q`
  → no failures.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/runner.py src/odoo_ci/scope.py tests/test_runner_odoo.py tests/test_manifest_scope.py
git commit -m "Run: one error per missing dependency, naming the submodule and the psxrunbot consequence"
```

### Task 3: `doctor --repo` fails the same way; docs

**Files:**
- Modify: `src/odoo_ci/doctor.py` (`_repo_checks`, lines 187-209; new `_dependency_checks`)
- Modify: `docs/guide.md` (Troubleshooting: a `**dependencies**` entry; the `**submodules**` entry),
  `docs/cli-json.md:237-239` (checks list gains `dependencies`), `tests/test_docs.py:81` (add `"dependencies"`)
- Modify: `docs/superpowers/specs/2026-10-29-setup-flow-design.md` status line: "A, D built 2026-10-29", B, C, E not built
- Test: `tests/test_doctor.py`

**Interfaces:**
- Consumes: Task 1's three names; `build_odoo_env` (`odoo_cmd.py`); `Snapshot`, `SourceRev` (`sources.py`);
  `scan_addons`.
- Produces: `_dependency_checks(project: Project, roots: list[str], cfg: Config) -> tuple[list[Check], list[MissingDependency]]`.

`_dependency_checks`:
- returns `([], [])` when `cfg.versions.get(project.version)` is None, or when its `odoo` source has no
  `odoo/addons/base/__manifest__.py`;
- otherwise builds
  `Snapshot(project.version, {name: SourceRev(name, "", src.path) for name, src in vc.sources.items()})` and
  `env = build_odoo_env(cfg, project, snapshot, project.root)`, so the addons path is the run's with the
  checkouts in place of exports;
- calls `missing_dependencies(roots, project.root, scan_addons(env.scan_dirs()), project.root, "HEAD")`;
- returns one `Check("dependencies", FAIL, message, fix)` per missing module (from `explain_missing`, with
  `submodules_on=settings.submodules`, `addons_path=env.addons_path`), or
  `[Check("dependencies", OK, "every dependency of the client modules is on the addons path")]`.

In `_repo_checks`, the `submodules` lines:
- the FAIL when `settings.submodules` is true is unchanged;
- the "not needed" OK line is added only when no missing dependency lists an uninitialized submodule;
- the dependency checks come right after the `submodules` line.

- [ ] **Step 1: Write the failing tests**

Fixture `odoo_checkout(tmp_path) -> Path`: a plain directory holding
`odoo/addons/base/__manifest__.py` (`manifest(depends=[])`) and `addons/product/__manifest__.py`. Config:
`make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {"odoo": SourceRepo("odoo",
odoo, "origin/18.0")})})`. Client repos: branch `18.0-x`, `add_origin(..., ["staging"])`, as
`test_repo_check_resolves_the_project`.

```python
def test_a_missing_dependency_fails_the_repo_check_with_the_run_text(tmp_path):
    # repo psae_x depends on ["product", "ghost"]
    deps = [c for c in doctor.check_repo(repo, cfg) if c.name == "dependencies"]
    assert [c.status for c in deps] == [doctor.FAIL]
    assert deps[0].detail.startswith("`ghost` (needed by psae_x) is not on the addons path: ")
    assert deps[0].fix == "check the depends of psae_x in its __manifest__.py, or add `ghost` to the repo"

def test_a_module_an_uninitialized_submodule_may_provide_fails_instead_of_not_needed(tmp_path):
    # uninit_clone (tests/helpers.py, Task 1) on branch 18.0-x, psae_x depends on ["inner"]
    checks = doctor.check_repo(clone, cfg)
    deps = [c for c in checks if c.name == "dependencies"]
    assert deps[0].status == doctor.FAIL and "`psae-internal` is not initialized and may provide it" in deps[0].detail
    assert deps[0].fix.startswith(f"git -C {clone} submodule update --init psae-internal")
    assert not any("not needed" in c.detail for c in checks)

def test_an_unneeded_uninitialized_submodule_keeps_the_ok_line(tmp_path):
    # same layout, psae_x depends on ["product"] only
    checks = {c.name: c for c in doctor.check_repo(clone, cfg)}
    assert checks["submodules"].status == doctor.OK and "not needed" in checks["submodules"].detail
    assert checks["dependencies"].status == doctor.OK

def test_dependency_check_is_skipped_without_an_odoo_checkout(tmp_path):
    # psae_x depends on ["product"]; the odoo source path does not exist
    assert [c for c in doctor.check_repo(repo, cfg) if c.name == "dependencies"] == []
```

In `tests/test_docs.py:81`, add `"dependencies"` to the troubleshooting names.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --extra dev python -m pytest -q tests/test_doctor.py tests/test_docs.py`
Expected: the four doctor tests fail (no `dependencies` check), and the docs test fails on `**dependencies**`.

- [ ] **Step 3: Implement `_dependency_checks` and the `submodules` rule in `src/odoo_ci/doctor.py`; update the docs**

The guide's Troubleshooting gets:
- `**dependencies**`: a module the client modules depend on is not on the addons path. The message names the
  submodule that provides it, or may provide it, with the command. psxrunbot fails the same way: copy the module
  into the repo, or ask for a trigger dependency.
- `**submodules**`: keep the `submodules = true` line. Add that an uninitialized submodule a module needs shows
  under `dependencies`.

In `cli-json.md`, the checks list reads ``… `repo`, `base branch`, `submodules`, `dependencies` (when the
version's odoo checkout is configured), and `requirements` …``.

- [ ] **Step 4: Run them to see them pass**

Run: `uv run --extra dev python -m pytest -q` → no failures.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/doctor.py tests/test_doctor.py tests/test_docs.py docs/guide.md docs/cli-json.md \
  docs/superpowers/specs/2026-10-29-setup-flow-design.md
git commit -m "Doctor: a missing dependency fails the repo check with the run's text, not 'not needed'"
```
