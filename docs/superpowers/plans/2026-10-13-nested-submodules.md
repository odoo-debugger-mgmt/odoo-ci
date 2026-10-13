# Nested Submodules Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** odoo-ci finds module folders that sit deeper than the repo root (e.g. a submodule at `odoo-ps/psae-internal`), so that the "runbot will fail to install" check, `submodules = true` and the changed-file → module mapping all work for them.

**Architecture:** `manifest.module_containers` walks down to `CONTAINER_DEPTH` levels instead of one. It skips module folders, hidden folders and `node_modules` / `__pycache__`. `scope.submodule_only_deps` reports each container by its path relative to the repo (`odoo-ps/psae-internal`), not only its last name. `testspec.module_for_path` and `changed_modules` match a module at any depth up to that same limit. Callers are unchanged: `odoo_cmd.build_odoo_env` and `runner` pick the fix up through these functions.

**Tech Stack:** Python 3.12, pytest, `uv`.

**Spec:** No separate design doc. The bug and its evidence are the first item of the "Submodules" section in `docs/backlog.md`. Background: the design spec's Step 0 notes (`docs/superpowers/specs/2026-10-02-odoo-ci-design.md`) say runbot does not mount client submodules, which is why `submodules = false` is the default.

## Global Constraints

- TDD: write the test, watch it fail for the right reason, then write the code.
- Commit after each task. Messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files explicitly; never `git add -A` (`.mcp.json` and `.claude/` are local).
- Never modify developer checkouts (odoo, enterprise, client repos under `~/Dev/custom`). Reading them is fine.
- Tests: `uv run pytest -q` (unit + PostgreSQL). The real-Odoo suite is not needed for this change.
- Work on branch `fix-nested-submodules` (already created).

## Review Focus

1. **A plain folder (not a submodule) holding modules two levels down** is a container, the same as a root-level plain folder today. Test in Task 1 (`test_module_containers_finds_nested_dirs_holding_modules`).
2. **An uninitialized nested submodule** (empty `odoo-ps/psae-internal`) is not a container and does not crash. Test in Task 1 (same test: `odoo-ps/empty`).
3. **Folders inside a module** (e.g. `a/tests/fixture/__manifest__.py`) are never searched, and neither are hidden folders or `node_modules`. Test in Task 1 (`test_module_containers_skips_modules_hidden_dirs_and_node_modules`).
4. **A module name that exists both at the root and in a nested container**: a file in the nested copy maps to no module (only the first copy is on the addons path), and a file in the root copy maps to it. Test in Task 2 (`test_module_for_path_finds_nested_modules`).
5. **An empty path or `.`** must not map to every root module through the "submodule pointer moved" rule. Test in Task 2 (`test_changed_modules_maps_a_moved_nested_submodule_pointer`).

---

### Task 1: Find module containers at any depth up to 3

**Files:**
- Modify: `src/odoo_ci/manifest.py:59-65` (`module_containers`; add `CONTAINER_DEPTH`, `SKIP_CONTAINER_DIRS`)
- Modify: `src/odoo_ci/scope.py:85-110` (`submodule_only_deps`: report the relative path)
- Test: `tests/test_manifest_scope.py`
- Test: `tests/test_odoo_cmd.py`

**Interfaces:**
- Produces: `manifest.CONTAINER_DEPTH: int = 3`, which Task 2 imports. `module_containers(tree: Path, depth: int = CONTAINER_DEPTH) -> list[Path]` returns containers in sorted pre-order (a folder before the folders inside it). `submodule_only_deps(...)` still returns `list[tuple[str, str, str]]`, and the third item is now the container's path relative to `tree`, as a POSIX string (`"odoo-ps/psae-internal"`).

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_manifest_scope.py`, after `test_module_containers_finds_dirs_holding_modules`:

```python
def test_module_containers_finds_nested_dirs_holding_modules(tmp_path):
    client = tmp_path / "client"
    mod(client, "a")
    mod(client / "psae-internal", "inner")
    mod(client / "odoo-ps" / "psae-internal", "deep")
    mod(client / "vendor" / "x" / "y", "deepest")          # depth 3: still found
    mod(client / "too" / "deep" / "for" / "us", "lost")    # depth 4: not searched
    (client / "odoo-ps" / "empty").mkdir()                 # uninitialized nested submodule
    assert module_containers(client) == [
        client / "odoo-ps" / "psae-internal",
        client / "psae-internal",
        client / "vendor" / "x" / "y",
    ]


def test_module_containers_skips_modules_hidden_dirs_and_node_modules(tmp_path):
    client = tmp_path / "client"
    mod(client, "a")
    mod(client / "a" / "tests", "fixture")      # inside a module: not a container
    mod(client / ".cache" / "sub", "hidden")
    mod(client / "node_modules" / "pkg", "js")
    assert module_containers(client) == []
```

Note: `mod(client, "a")` must come first. `mod` calls `mkdir(parents=True)` without `exist_ok`, so creating `a/tests/fixture` first would make the later `mkdir` of `a` fail.

Add after `test_submodule_only_deps_names_the_missing_module_and_its_submodule`:

```python
def test_submodule_only_deps_names_a_nested_submodule_by_its_path(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "a", depends=["deep", "product"])
    mod(client / "odoo-ps" / "psae-internal", "deep", depends=["base"])
    without = scan_addons([client, std])
    assert submodule_only_deps(["a"], client, without) == [("deep", "a", "odoo-ps/psae-internal")]
```

In `tests/test_odoo_cmd.py`, in `test_build_odoo_env_orders_addons_like_odoo_dev`, add a nested container to the setup, right after the line `(client / "psae-internal" / "inner" / "__manifest__.py").write_text("{}")`:

```python
    (client / "odoo-ps" / "psae-internal" / "deep").mkdir(parents=True)
    (client / "odoo-ps" / "psae-internal" / "deep" / "__manifest__.py").write_text("{}")
```

and change the `with_subs` assertion to:

```python
    assert build_odoo_env(cfg, with_subs, snapshot, client).addons_path == [
        client, client / "odoo-ps" / "psae-internal", client / "psae-internal",
        odoo_dir / "addons", ent_dir]
```

Keep the `e.addons_path == [client, odoo_dir / "addons", ent_dir]` assertion: with `submodules = false` nothing is added.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest -q tests/test_manifest_scope.py tests/test_odoo_cmd.py`
Expected: FAIL.
- `test_module_containers_finds_nested_dirs_holding_modules`: the result is `[client / "psae-internal"]`, missing the nested folders.
- `test_submodule_only_deps_names_a_nested_submodule_by_its_path`: returns `[]`.
- The `test_odoo_cmd.py` test: the addons path lacks `client / "odoo-ps" / "psae-internal"`.
- `test_module_containers_skips_modules_hidden_dirs_and_node_modules` already passes today (one-level search). Keep it as a guard for the new walk.

- [ ] **Step 3: Write the implementation**

In `src/odoo_ci/manifest.py`, replace `module_containers` with:

```python
CONTAINER_DEPTH = 3  # a submodule may sit below the root: odoo-ps/psae-internal is 2 deep
SKIP_CONTAINER_DIRS = frozenset({"node_modules", "__pycache__"})


def module_containers(tree: Path, depth: int = CONTAINER_DEPTH) -> list[Path]:
    """Directories under a client repo that hold modules (typically git submodules).

    Searched down to `depth` levels below `tree`; module directories, hidden directories
    and SKIP_CONTAINER_DIRS are not searched. Sorted, a directory before those inside it.
    """
    found: list[Path] = []

    def walk(d: Path, level: int) -> None:
        children = sorted(c for c in d.iterdir()
                          if c.is_dir() and not c.name.startswith(".")
                          and c.name not in SKIP_CONTAINER_DIRS)
        if level > 0 and any(is_module(c) for c in children):
            found.append(d)
        if level < depth:
            for c in children:
                if not is_module(c):
                    walk(c, level + 1)

    walk(tree, 0)
    return found
```

In `src/odoo_ci/scope.py`, in `submodule_only_deps`, change the line that fills `provided` from

```python
                provided[child.name] = (container.name, module_info(child))
```

to

```python
                provided[child.name] = (container.relative_to(tree).as_posix(), module_info(child))
```

and change the docstring's return description from `submodule dir name` to `submodule path relative to tree`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest -q tests/test_manifest_scope.py tests/test_odoo_cmd.py`
Expected: PASS. Then run the whole quick suite: `uv run pytest -q`. Expected: PASS (in `test_runner_odoo.py`, the real-Odoo tests skip without `ODOOCI_TEST_ODOO`).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/manifest.py src/odoo_ci/scope.py tests/test_manifest_scope.py tests/test_odoo_cmd.py
git commit -m "Find module containers below the repo root (odoo-ps/psae-internal)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Map changed files to modules in nested containers

**Files:**
- Modify: `src/odoo_ci/testspec.py:44-68` (`module_for_path`, `changed_modules`)
- Test: `tests/test_testspec.py`

**Interfaces:**
- Consumes: `manifest.CONTAINER_DEPTH` (Task 1).
- Produces: unchanged signatures. `module_for_path(path: str, tree: Path, index: dict[str, ModuleInfo]) -> str | None` and `changed_modules(paths: list[str], tree: Path, index: dict[str, ModuleInfo]) -> list[str]`. `changes.analyse_changes` calls both and needs no change.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_testspec.py` (it already imports `scan_addons` and `changed_modules`; add `module_for_path` to the `odoo_ci.testspec` import):

```python
def _tree_with_nested_container(tmp_path):
    tree = tmp_path / "client"
    for module in ("a", "dup", "psae-internal/inner", "odoo-ps/psae-internal/deep",
                   "odoo-ps/psae-internal/dup"):
        (tree / module).mkdir(parents=True)
        (tree / module / "__manifest__.py").write_text("{}")
    index = scan_addons([tree, tree / "psae-internal", tree / "odoo-ps" / "psae-internal"])
    return tree, index


def test_module_for_path_finds_nested_modules(tmp_path):
    tree, index = _tree_with_nested_container(tmp_path)
    assert module_for_path("odoo-ps/psae-internal/deep/models/x.py", tree, index) == "deep"
    assert module_for_path("psae-internal/inner/x.py", tree, index) == "inner"
    assert module_for_path("a/x.py", tree, index) == "a"
    # the root `dup` wins on the addons path; the nested copy is not the indexed module
    assert module_for_path("dup/x.py", tree, index) == "dup"
    assert module_for_path("odoo-ps/psae-internal/dup/x.py", tree, index) is None
    assert module_for_path("odoo-ps/README.md", tree, index) is None


def test_changed_modules_maps_a_moved_nested_submodule_pointer(tmp_path):
    tree, index = _tree_with_nested_container(tmp_path)
    assert changed_modules(["odoo-ps/psae-internal"], tree, index) == ["deep"]
    assert changed_modules(["odoo-ps/psae-internal/deep/x.py"], tree, index) == ["deep"]
    assert changed_modules(["", "."], tree, index) == []  # never "every root module"
```

In the pointer-move assertion, `odoo-ps/psae-internal/dup` is not in the result because `index["dup"]` is the root copy, whose parent is `tree`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest -q tests/test_testspec.py`
Expected: FAIL.
- `module_for_path("odoo-ps/psae-internal/deep/models/x.py", ...)` returns `None`: today's code only checks `parts[0]` and `parts[1]`.
- `changed_modules(["odoo-ps/psae-internal"], ...)` returns `[]`: today's pointer rule requires a one-part path.

- [ ] **Step 3: Write the implementation**

In `src/odoo_ci/testspec.py`, change the import to:

```python
from .manifest import CONTAINER_DEPTH, ModuleInfo
```

Replace `module_for_path` and `changed_modules` with:

```python
def module_for_path(path: str, tree: Path, index: dict[str, ModuleInfo]) -> str | None:
    """The module a repo-relative path belongs to: at the repo root or in a container
    up to CONTAINER_DEPTH deep (`psae-internal/x/...`, `odoo-ps/psae-internal/x/...`)."""
    parts = Path(path).parts
    for i, name in enumerate(parts[:CONTAINER_DEPTH + 1]):
        info = index.get(name)
        if info is not None and info.path == tree.joinpath(*parts[:i + 1]):
            return name
    return None


def changed_modules(paths: list[str], tree: Path, index: dict[str, ModuleInfo]) -> list[str]:
    """Modules of the client tree touched by `paths` (relative to the repo root)."""
    found: set[str] = set()
    for path in paths:
        module = module_for_path(path, tree, index)
        if module is not None:
            found.add(module)
            continue
        if Path(path).parts and (tree / path).is_dir():  # a submodule pointer moved
            found |= {name for name, info in index.items() if info.path.parent == tree / path}
    return sorted(found)
```

`Path("").parts` and `Path(".").parts` are both `()`, so the guard skips them. Without it, `tree / "."` is `tree`, and every root module would count as changed.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest -q tests/test_testspec.py tests/test_changes.py tests/test_selector.py`
Expected: PASS, including the existing `test_changed_modules_maps_paths_to_modules` and `test_module_for_path_and_changed_modules_agree`. Then `uv run pytest -q`. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/testspec.py tests/test_testspec.py
git commit -m "Map changed files to modules in nested submodules

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Check on real client repos, update docs and backlog

**Files:**
- Modify: `docs/guide.md` (the `submodules` explanation near lines 11–12 and 91)
- Modify: `docs/backlog.md` (first item of the "Submodules" section)

**Interfaces:**
- Consumes: `module_containers`, `submodule_only_deps`, `scan_addons`, `client_modules` (Task 1).

- [ ] **Step 1: Run the fixed code on real repos (read-only)**

These repos are developer checkouts: only read them.

```bash
for r in psae-woods psae-bazzaar psae-ebel-group psae-al-umnia; do
  uv run python -c "
from pathlib import Path
from odoo_ci.manifest import module_containers, scan_addons
from odoo_ci.scope import client_modules, submodule_only_deps
t = Path.home() / 'Dev/custom/$r'
print('$r', [str(c.relative_to(t)) for c in module_containers(t)],
      submodule_only_deps(client_modules(t), t, scan_addons([t])))"
done
```

Expected, as of 2026-10-13 (the checkouts may have moved on since):
- `psae-woods`: containers include `'odoo-ps/psae-internal'`; deps include `('base_record_rules', 'psae_access_rights', 'odoo-ps/psae-internal')`. There may be more tuples: dependencies are followed through submodule modules, so a module that `base_record_rules` needs from the same submodule is listed too.
- `psae-bazzaar`, `psae-ebel-group`: containers include `'odoo-ps/psae-internal'`; deps `[]` (no root module depends on a submodule module).
- `psae-al-umnia`: containers include `'psae-internal'`; deps include a `base_record_rules` tuple ending in `'psae-internal'`. This repo already worked before the fix; it guards against regressions.

If a repo lists a container you would not expect (a docs or scripts folder holding modules), note it in the backlog's "Submodules" section rather than changing the rule.

- [ ] **Step 2: Update the guide**

In `docs/guide.md`, wherever the guide explains that client submodules (e.g. `psae-internal`) are not on the addons path, and in the `.odoo-ci.toml` reference line for `submodules`, add that submodules are found up to three levels below the repo root (e.g. `odoo-ps/psae-internal`). Keep the existing wording otherwise. Example for the `.odoo-ci.toml` reference line:

```toml
submodules = false              # runbot does not mount client submodules; true if yours does (found up to 3 levels deep, e.g. odoo-ps/psae-internal)
```

Then run `uv run pytest -q tests/test_docs.py`. Expected: PASS (it checks the docs against the CLI).

- [ ] **Step 3: Mark the backlog item done**

In `docs/backlog.md`, remove the first "Submodules" item (**Nested submodules are invisible.**): it is fixed. The other "Submodules" items stay.

- [ ] **Step 4: Run the full quick suite**

Run: `uv run pytest -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add docs/guide.md docs/backlog.md
git commit -m "Guide: submodules are found below the repo root; backlog: nested submodules fixed

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
