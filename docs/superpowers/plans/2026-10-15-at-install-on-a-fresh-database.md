# at_install Tests on a Fresh Database Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** odoo-ci never runs at_install tests on an installed database. They run while their modules are installed into a fresh database, as in runbot's at_install build, in every mode.

**Architecture:**
- `runner._prepare` installs new modules and updates changed ones without any test.
- Workers always get `-at_install`, in every mode.
- A new pure function `runner.at_install_plan` decides, per run, which modules a fresh-database part installs and which at_install tests it runs, or that none is needed. `_at_install_part`, today used only by full runs, runs that plan beside the workers.
- The static test index (`index.load_index`) says which test classes are at_install. A run whose selection has none skips the fresh install.

**Tech Stack:** Python 3.12, pytest, `uv`. The real-Odoo tests need Odoo 18 sources (`ODOOCI_TEST_*` variables).

**Spec:** the bug report on `psae-thg-ingredients` (runs 37–41, analysed 2026-10-14), recorded in `docs/backlog.md`, section "From the runbot source (2026-10-13)", first item: **at_install tests run on an installed database**. The user approved the approach: prepare runs no tests; a fresh `-i <modules>` part runs the selected at_install tests beside the workers; tags mode splits the same way. Project rule (`CLAUDE.md`, "Runbot behaviour"): at_install = fresh DB, `-i <modules> --test-tags -post_install`; post_install = installed DB, `--test-tags -at_install`.

Evidence (read-only): `~/.local/share/odoo-ci/runs/40/prepare.log` lines 11 and 75–200: `-u` of four client modules, then `stock_reserve`'s at_install tests fail on `sale_stock`'s NOT NULL `res_config_settings.default_picking_policy`, because `sale_stock` is not loaded yet. `runs/41/worker-0.log`: the same failure in a basecheck without `-u`, because tags mode leaves out `-at_install`. `runs/42/at_install.log`: the same tests pass on a fresh install.

## Design decisions (made while planning; the user reviews them with the plan)

- **Which at_install tests run does not change. Only where they run changes.**
  - full/baseline: every at_install test of every module, installing every client module. Unchanged.
  - module/changed/fast: the at_install tests of the modules the run installs or updates. These are the same ones `_prepare` ran before: `to_install ∪ may_install ∪ to_update`, minus auto_install modules Odoo did not install.
  - tags/failed/basecheck: the at_install tests the specs name.

  Running the at_install tests of every module named by `-m` would be a separate behaviour change. It is not in this plan.
- **What the fresh part installs:**
  - full/baseline: the client modules (`roots`), as today.
  - module/changed/fast: `to_install ∪ to_update`. auto_install modules come in on their own, as on runbot. Naming them with `-i` would force-install ones Odoo would skip.
  - tags/failed/basecheck: the modules the specs name.
- **Parity limit, documented.** The fresh part installs the closure of the selected modules, not every client module. A module that runbot installs earlier for an unrelated reason, and that breaks the tested module's at_install tests (say a NOT NULL column it adds), is caught by `--full` only. Before this change the error went the other way: everything was installed, and tests broke that pass on runbot.
- **A raw tag in `--tags`** (`odooci_stray`, `post_install`, anything without `/module`) can select tests in any module. Its fresh part installs every client module, as in full mode, with the user's spec. The index records only the `post_install` and `standard` tags, so it cannot evaluate custom tags. Teaching it all tags would mean an index version bump and a re-implementation of Odoo's tag matching, for a rarely used path.
- **The index prunes, and errs on the safe side.** A spec is dropped from the fresh part only when the index knows its module or class and finds only post_install classes there. An unknown module or class (dynamic classes, a base class in another module) keeps the spec. The index resolves tags through bases within one module. A class whose base is tagged post_install in another module looks at_install to it. The fresh part then runs for nothing, which costs time but loses no test. When no spec survives, no fresh database is created. Many client modules tag every class `post_install`, so most module runs pay nothing.
- **Cost.** A module/changed/fast run whose changed modules have at_install tests now installs their closure once more, into a fresh database, in parallel with the workers: about a minute for small closures, several for `account`-sized ones. The `-u` in prepare gets faster, since it runs no tests.
- **Results and messages.** Fresh-part results keep `worker = len(shards)`, as the full-mode part does today. Its failed install keeps the full-mode wording ("installing the client modules on a fresh database failed") when it installs the client modules. Otherwise it names the modules.
- **Not in scope:** stray tracebacks during template builds; the deferred minors of the last branch.

## Global Constraints

- TDD: write the test, watch it fail for the right reason, then the code. Bugs get a failing test first.
- Commit after each task. Messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files explicitly; never `git add -A` (`.mcp.json`, `.claude/` and the sandbox's dotfile placeholders are local).
- Never modify developer checkouts (odoo, enterprise, client repos under `~/Dev/custom`, anything under `~/odoo-dev`). The user's data under `~/.local/share/odoo-ci` is read-only evidence.
- The JSON contract `docs/cli-json.md` is stable: add fields and values, never change what an existing one means.
- `bootstrap.py` imports only the stdlib at module level. Static analysis never imports Odoo.
- Every database odoo-ci creates or drops starts with `odooci_`. The fresh part's database stays `odooci_run_<id>_ati`.
- Unit tests: `uv run --extra dev python -m pytest -q`. Plain `uv run` drops the dev extra, and the `.venv` script shebangs point at the repo's old path, so call pytest through `python -m`.
- Real-Odoo tests: prefix with `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata`.
  - Run them as a harness background task (`run_in_background`), never with `nohup … &` inside a sandboxed call: that process dies with the call.
  - The full suite takes 15–25 minutes; wait for its notification and read its output.
  - The user's daemon shares PostgreSQL. Its run ids differ from the suite's (1–23).
- Check every `-k` filter against the real test names before relying on it.
- Work on a branch `at-install-fresh-db` cut from `main`. Do not push.

## Review Focus

1. **A raw tag in `--tags`** (no `/module`) gets a fresh part that installs every client module and runs the user's spec, and the workers add `-at_install`. Test in Task 1 (`test_a_raw_tag_needs_every_client_module`) and Task 2 (`test_at_install_plan_per_mode`).
2. **A spec naming a class the index does not know** (dynamic or inherited from another module) is kept for the fresh part, not dropped. Test in Task 1 (`test_at_install_specs_keep_what_the_index_cannot_rule_out`).
3. **A changed module whose test classes are all post_install** causes no fresh database at all: no extra install. Test in Task 2 (`test_at_install_plan_per_mode`, the `post_only` case).
4. **An auto_install module Odoo did not install** (another country's `l10n_*`) is not in the fresh part's specs, and is never passed to `-i`. Test in Task 2 (`test_at_install_plan_per_mode`, the `skipped` case).
5. **Exclusion items in a tags spec** (`-/m:Class`) are kept in the fresh part's tags, but do not count as selecting anything. A spec with only exclusions runs no fresh part. Test in Task 1 (`test_at_install_specs_keep_what_the_index_cannot_rule_out`).

---

### Task 1: Spec helpers for the fresh-database part

**Files:**
- Modify: `src/odoo_ci/testspec.py` (new `SPEC`, `spec_modules`, `at_install_specs`; `at_install_tags` takes specs)
- Modify: `src/odoo_ci/runner.py` (the two `at_install_tags` callers, no behaviour change)
- Test: `tests/test_testspec.py`

**Interfaces:**
- Consumes: `index.ModuleIndex`, `index.TestClass` (fields `module`, `klass`, `post_install`, `standard`, `browser`, `models`).
- Produces:
  - `spec_modules(specs: list[str]) -> set[str]`: modules named by inclusion items (`[tag]/module[:Class[.method]]`). Comma-joined specs are split.
  - `at_install_specs(specs: list[str], tests: Mapping[str, ModuleIndex]) -> list[str] | None`: the items that can select at_install tests, exclusions kept. `[]` when none can. `None` when an inclusion item names no module.
  - `at_install_tags(specs: list[str] | None, exclude: tuple[str, ...]) -> str`: `<specs>,-post_install,<exclude>`; with `specs=None`, every at_install test.

- [ ] **Step 1: Write the failing tests**

In `tests/test_testspec.py`, change the import to:

```python
from odoo_ci.index import ModuleIndex, TestClass
from odoo_ci.manifest import scan_addons
from odoo_ci.testspec import (at_install_specs, at_install_tags, changed_modules, module_for_path,
                              spec_modules, specs_for_failures, specs_for_modules,
                              specs_without_modules, worker_tags)
```

In `test_worker_and_at_install_tags`, replace the two `at_install_tags` lines with:

```python
    assert at_install_tags(["/a", "/b:C"], ("-/x",)) == "/a,/b:C,-post_install,-/x"
    assert at_install_tags(None, ()) == "-post_install"
```

Append:

```python
def tests_index(**classes):
    """`m=[("C", post_install), …]` → the index of module m with those test classes."""
    return {m: ModuleIndex(m, (), tuple(TestClass(m, k, post, True, False, ()) for k, post in cs))
            for m, cs in classes.items()}


def test_spec_modules_reads_the_module_of_each_inclusion_item():
    assert spec_modules(["/a", "/b:C.test_x,-/c", "post_install/d:D", "odooci_stray", "-/e"]) == \
        {"a", "b", "d"}


def test_at_install_specs_drop_what_the_index_says_is_post_install_only():
    tests = tests_index(a=[("AtInstall", False), ("Post", True)], b=[("Post", True)])

    assert at_install_specs(["/a", "/b"], tests) == ["/a"]
    assert at_install_specs(["/a:AtInstall.test_x", "/a:Post.test_y"], tests) == ["/a:AtInstall.test_x"]
    assert at_install_specs(["/b", "/b:Post"], tests) == []


def test_at_install_specs_keep_what_the_index_cannot_rule_out():
    tests = tests_index(a=[("Post", True)])

    assert at_install_specs(["/a:Dynamic.test_x"], tests) == ["/a:Dynamic.test_x"]  # class not indexed
    assert at_install_specs(["/unknown"], tests) == ["/unknown"]  # module not indexed
    assert at_install_specs(["/unknown,-/a:Post"], tests) == ["/unknown", "-/a:Post"]
    assert at_install_specs(["-/a:Post"], tests) == []  # exclusions alone select nothing


def test_a_raw_tag_needs_every_client_module():
    assert at_install_specs(["odooci_stray"], {}) is None
    assert at_install_specs(["/a,post_install"], tests_index(a=[("C", False)])) is None
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_testspec.py`
Expected: the module fails at import with `ImportError: cannot import name 'at_install_specs'`.

- [ ] **Step 3: Implement**

In `src/odoo_ci/testspec.py`, add `import re` and `from collections.abc import Mapping` to the imports, and `from .index import ModuleIndex` after the `.manifest` import. Replace `at_install_tags` with:

```python
def at_install_tags(specs: list[str] | None, exclude: tuple[str, ...]) -> str:
    """--test-tags for at_install tests while installing on a fresh database: `specs`, or every
    at_install test when None."""
    return ",".join([*(specs or ()), "-post_install", *exclude])
```

and add after it:

```python
# one --test-tags item that names a module: [tag]/module[:Class[.method]]
SPEC = re.compile(r"^\w*/(?P<module>\w+)(?::(?P<klass>\w+))?(?:\.\w+)?$")


def _items(specs: list[str]) -> list[str]:
    return [item for spec in specs for item in spec.split(",") if item]


def spec_modules(specs: list[str]) -> set[str]:
    """The modules the inclusion items of `specs` name."""
    return {m["module"] for item in _items(specs) if not item.startswith("-")
            if (m := SPEC.match(item))}


def at_install_specs(specs: list[str], tests: Mapping[str, ModuleIndex]) -> list[str] | None:
    """The items of `specs` that can select at_install tests, for a fresh-database part.

    An item is dropped when the static index knows its module (and class) and finds only
    post_install test classes there; what the index cannot rule out is kept. Exclusions (`-…`)
    are kept but select nothing: `[]` when no inclusion item is left. None when an inclusion
    item names no module (a raw tag): any client module may hold its tests."""
    kept: list[str] = []
    for item in _items(specs):
        if item.startswith("-"):
            kept.append(item)
            continue
        match = SPEC.match(item)
        if match is None:
            return None
        entry = tests.get(match["module"])
        if entry is None:
            kept.append(item)
            continue
        classes = [t for t in entry.tests if match["klass"] in (None, t.klass)]
        if (match["klass"] and not classes) or any(not t.post_install for t in classes):
            kept.append(item)
    return kept if any(not item.startswith("-") for item in kept) else []
```

In `src/odoo_ci/runner.py` `_prepare`, replace `tags = at_install_tags(tested, exclude) if at_install_tests else None` with `tags = at_install_tags(specs_for_modules(tested), exclude) if at_install_tests else None`. `_at_install_part` already passes `None`. These are the only two callers: check with `grep -n "at_install_tags(" src/odoo_ci/*.py`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass. `index.py` must not import `testspec` (no import cycle): `grep -n "testspec" src/odoo_ci/index.py` prints nothing.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/testspec.py src/odoo_ci/runner.py tests/test_testspec.py
git commit -m "Spec helpers: which test specs can select at_install tests, by the static index

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: at_install tests run on a fresh database in every mode

**Files:**
- Modify: `src/odoo_ci/runner.py` (`AtInstall`, `at_install_plan`, `_test_index`, `_execute`, `_prepare`, `_run_tests`, `_at_install_part`)
- Modify: `src/odoo_ci/testspec.py` (`worker_tags` always adds `-at_install`)
- Modify: `tests/fixtures/addons/odooci_fixture/__init__.py`, `__manifest__.py`; create `models.py`, `security/ir.model.access.csv`
- Modify: `tests/fixtures/addons/odooci_fixture/tests/test_fixture.py` (`TestFixtureAtInstall`)
- Modify: `tests/fixtures/addons/odooci_fixture_two/__init__.py`; create `models.py`
- Create: `tests/test_at_install_plan.py`
- Test: `tests/test_testspec.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: `spec_modules`, `at_install_specs`, `at_install_tags` (Task 1); `load_index`, `index_cache_dir` (`index.py`).
- Produces: `AtInstall(install: list[str], specs: list[str] | None)` (frozen dataclass) and `at_install_plan(mode, specs, *, roots, to_install, to_update, may_install, skipped, tests) -> AtInstall | None` in `runner.py`. `worker_tags(specs, exclude) -> str` loses its `at_install` keyword. `_run_tests(..., exclude=..., at_install: AtInstall | None = None)` replaces `tags_mode` and `at_install_roots`.

- [ ] **Step 1: Reproduce the bug in the fixture (real-Odoo RED)**

Give `odooci_fixture` a model, and make `odooci_fixture_two` (which depends on it) add a required column to it, as `sale_stock` does to `res.config.settings`.

`tests/fixtures/addons/odooci_fixture/__init__.py`:

```python
from . import models
```

`tests/fixtures/addons/odooci_fixture/models.py`:

```python
from odoo import fields, models


class OdoociThing(models.Model):
    _name = "odooci.thing"
    _description = "odoo-ci fixture record"

    name = fields.Char()
```

`tests/fixtures/addons/odooci_fixture/security/ir.model.access.csv`:

```
id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink
access_odooci_thing,odooci.thing,model_odooci_thing,base.group_user,1,1,1,1
```

In `tests/fixtures/addons/odooci_fixture/__manifest__.py` add `"data": ["security/ir.model.access.csv"],` after `"depends"`.

`tests/fixtures/addons/odooci_fixture_two/__init__.py`:

```python
from . import models
```

`tests/fixtures/addons/odooci_fixture_two/models.py`:

```python
from odoo import fields, models


class OdoociThing(models.Model):
    """A NOT NULL column from a module loaded after odooci_fixture: on a database where both are
    installed, odooci_fixture's at_install tests insert without it while odooci_fixture_two is not
    loaded yet (like sale_stock's res.config.settings.default_picking_policy)."""
    _inherit = "odooci.thing"

    late = fields.Char(required=True, default="late")
```

In `tests/fixtures/addons/odooci_fixture/tests/test_fixture.py`, `TestFixtureAtInstall.test_at_install`:

```python
    def test_at_install(self):
        self.assertTrue(self.env["res.partner"].search([], limit=1))
        self.assertTrue(self.env["odooci.thing"].create({"name": "at install"}))
```

In `tests/test_runner_odoo.py`, rename `test_prepare_runs_at_install_tests_of_changed_modules` to `test_changed_modules_run_their_at_install_tests_on_a_fresh_database`. Make it assert where the test ran and that it passed:

```python
def test_changed_modules_run_their_at_install_tests_on_a_fresh_database(stack):
    test_file = stack.repo / "odooci_fixture" / "tests" / "test_fixture.py"
    original = test_file.read_text()
    test_file.write_text(original + "\n# touched\n")
    try:
        run = start(stack, "changed")
    finally:
        test_file.write_text(original)

    got = at_install_results(stack, run["id"])
    assert len(got) == 1, got
    assert got[0]["status"] == "pass", stack.store.result(got[0]["id"])["traceback"]
    assert got[0]["worker"] == run["workers"]  # the fresh-database part, not prepare
    assert run_databases(stack, run["id"]) == []
```

In `test_rerun_failed_reruns_at_install_failures_too`, add after the existing assertion:

```python
    assert got[0]["worker"] == run["workers"]  # on a fresh database, not in a worker
```

Check the filter: `grep -n "def test.*at_install" tests/test_runner_odoo.py` lists these four tests:
- `test_full_run_adds_an_at_install_part_and_workers_skip_at_install_tests`
- `test_changed_modules_run_their_at_install_tests_on_a_fresh_database`
- `test_rerun_failed_reruns_at_install_failures_too`
- `test_full_run_with_a_change_reports_each_at_install_test_once`

Run (background): `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q tests/test_runner_odoo.py -k at_install`
Expected: the two full-run tests PASS (fresh database). `test_changed_modules_run_…` and `test_rerun_failed_…` FAIL. Their traceback names `NotNullViolation` on column `late` of `odooci_thing`: the bug, reproduced. If they fail for any other reason, stop and debug the fixture first (superpowers:systematic-debugging).

- [ ] **Step 2: Write the failing unit tests**

`tests/test_at_install_plan.py`:

```python
from odoo_ci.index import ModuleIndex, TestClass
from odoo_ci.runner import AtInstall, at_install_plan


def tests_index(**classes):
    return {m: ModuleIndex(m, (), tuple(TestClass(m, k, post, True, False, ()) for k, post in cs))
            for m, cs in classes.items()}


TESTS = tests_index(new=[("A", False)], changed=[("A", False), ("P", True)], post_only=[("P", True)],
                    auto=[("A", False)])
ROOTS = ["changed", "new", "post_only"]


def plan(mode, specs, **kw):
    args = dict(roots=ROOTS, to_install=[], to_update=[], may_install=[], skipped=set(), tests=TESTS)
    args.update(kw)
    return at_install_plan(mode, specs, **args)


def test_at_install_plan_per_mode():
    # full/baseline: every client module, every at_install test (runbot's at_install build)
    assert plan("full", ["/changed"]) == AtInstall(ROOTS, None)
    assert plan("baseline", []) == AtInstall(ROOTS, None)
    # module/changed/fast: the at_install tests of what the run installs or updates
    assert plan("module", ["/x"], to_update=["changed"]) == AtInstall(["changed"], ["/changed"])
    assert plan("fast", ["/x"], to_install=["new"], to_update=["changed", "post_only"]) == \
        AtInstall(["changed", "new", "post_only"], ["/changed", "/new"])
    assert plan("changed", ["/post_only"], to_update=["post_only"]) is None  # nothing at_install
    assert plan("changed", ["/x"], to_install=["new"], may_install=["auto"], skipped={"auto"}) == \
        AtInstall(["new"], ["/new"])  # Odoo skipped auto: neither tested nor passed to -i
    assert plan("changed", ["/x"], to_install=["new"], may_install=["auto"]) == \
        AtInstall(["new"], ["/auto", "/new"])
    assert plan("module", ["/changed"]) is None  # nothing installed or updated
    # tags/failed/basecheck: the specs' at_install tests, on the modules they name
    assert plan("failed", ["/changed:A.test_x", "/post_only:P.test_y"]) == \
        AtInstall(["changed"], ["/changed:A.test_x"])
    assert plan("basecheck", ["/post_only:P.test_y"]) is None
    assert plan("tags", ["odooci_stray"]) == AtInstall(ROOTS, ["odooci_stray"])
```

In `tests/test_testspec.py`, `test_worker_and_at_install_tags`, replace

```python
    assert worker_tags(["t"], (), at_install=True) == "t"
```

with

```python
    assert worker_tags(["t"], ()) == "-at_install,t"  # tags mode too: at_install tests run fresh
```

Run: `uv run --extra dev python -m pytest -q tests/test_at_install_plan.py tests/test_testspec.py`
Expected: `test_at_install_plan.py` errors at import (`cannot import name 'AtInstall'`). `test_worker_and_at_install_tags` FAILS (`'t' == '-at_install,t'`).

- [ ] **Step 3: Implement**

`src/odoo_ci/testspec.py` `worker_tags`:

```python
def worker_tags(specs: list[str], exclude: tuple[str, ...]) -> str:
    """--test-tags for a post_install worker, like runbot's post_install build. In every mode:
    at_install tests only run on a fresh database (runner.at_install_plan)."""
    return ",".join(["-at_install", *specs, *exclude])
```

`src/odoo_ci/runner.py`:

1. Imports: add `from dataclasses import dataclass`. Make the index import `from .index import ModuleIndex, index_cache_dir, load_index, model_members, orm_members`. Add `at_install_specs, spec_modules` to the `.testspec` import.

2. After `EXACT_MODES`, add:

```python
@dataclass(frozen=True)
class AtInstall:
    """A fresh database for at_install tests, like runbot's at_install build: Odoo runs them
    while installing `install`; `specs` say which (None: every at_install test)."""
    install: list[str]
    specs: list[str] | None


def at_install_plan(mode: str, specs: list[str], *, roots: list[str], to_install: list[str],
                    to_update: list[str], may_install: list[str], skipped: set[str],
                    tests: dict[str, ModuleIndex]) -> AtInstall | None:
    """Where this run's at_install tests run: never on the prepared database, where modules
    loaded after the tested one already have their columns (a NOT NULL one breaks its INSERTs).

    - full/baseline: every client module, every at_install test;
    - tags/failed/basecheck: the modules the specs name, those specs (a raw tag: every client
      module);
    - module/changed/fast: the modules the run installs or updates, their at_install tests.
    None when the static index says nothing selected is at_install."""
    if mode in FULL_MODES:
        return AtInstall(roots, None)
    if mode in EXACT_MODES:
        kept = at_install_specs(specs, tests)
        if kept is None:
            return AtInstall(roots, specs)
        return AtInstall(sorted(spec_modules(kept)), kept) if kept else None
    install = sorted(set(to_install) | set(to_update))
    tested = sorted((set(to_install) | set(may_install) | set(to_update)) - skipped)
    kept = at_install_specs(specs_for_modules(tested), tests)
    return AtInstall(install, kept) if kept and install else None
```

3. In `Runner`, add after `_shards`:

```python
    def _test_index(self, modules: set[str], index: dict[str, ModuleInfo], project: Project,
                    snapshot: Snapshot, tree: Path) -> dict[str, ModuleIndex]:
        """The static test index of `modules`: which of their test classes are at_install."""
        known = {m: index[m] for m in sorted(modules) if m in index}
        return load_index(known, index_cache_dir(self.cfg.data_dir, project.version, snapshot.shas()),
                          cacheable=lambda info: not info.path.is_relative_to(tree))
```

4. `_execute`:
   - The `_prepare` call becomes `self._prepare(run_id, env, prepared, to_install, to_update, rdir, cancel)`. Drop the comment line above it ("a full/baseline run's at_install part …").
   - After the `skipped` block and before `self.store.update_run(run_id, phase="tests")`, add:

```python
        tests = {} if mode in FULL_MODES else self._test_index(
            spec_modules(specs) | set(to_install) | set(may_install) | set(to_update), index, project,
            snapshot, tree)
        at_install = at_install_plan(mode, specs, roots=roots, to_install=to_install,
                                     to_update=to_update, may_install=may_install, skipped=skipped,
                                     tests=tests)
```

   - The `_run_tests` call becomes:

```python
        return self._run_tests(run_id, env, prepared, self._shards(run, specs, index), rdir, cancel, dbs,
                               exclude=exclude, at_install=at_install)
```

5. `_prepare` becomes:

```python
    def _prepare(self, run_id: int, env: OdooEnv, db: str, to_install: list[str],
                 to_update: list[str], rdir: Path, cancel: threading.Event) -> bool:
        """Install the new modules and update the changed ones, running no test: at_install
        tests run on a fresh database (at_install_plan), post_install ones in the workers."""
        log = rdir / "prepare.log"
        errors: list[dict] = []

        def on_event(event: dict) -> None:
            if event["event"] == "log_error":
                errors.append(event)

        result = run_odoo(env, odoo_args(env, db=db, logfile=log, install=to_install, update=to_update,
                                         http_port=self.cfg.http_port_base,
                                         screenshots=rdir / "screenshots"),
                          rdir / "prepare.events", on_event=on_event,
                          cancel=cancel, timeout=self.cfg.run_timeout, stdout=rdir / "prepare.out")
```

   Leave everything after it in `_prepare` (cancelled check, log errors, stray tracebacks, the install result) as it is.

6. `_run_tests`: replace the parameters `tags_mode: bool = False, at_install_roots: list[str] | None = None` with `at_install: AtInstall | None = None`. Make the worker tags `tags = worker_tags(specs, exclude)`, and the job:

```python
        if at_install is not None:
            jobs.append((self._at_install_part,
                         (run_id, env, at_install, exclude, len(shards), rdir, cancel, dbs, problems),
                         "odoo-ci-at-install"))
```

7. `_at_install_part`: replace the parameter `roots: list[str]` with `plan: AtInstall`, and make the docstring:

```python
        """Mirror runbot's at_install build: install `plan.install` on a fresh DB, running the
        planned at_install tests in install order."""
```

   - In `odoo_args`: `install=plan.install, test_tags=at_install_tags(plan.specs, exclude)`.
   - Before the failure branch, add `what = "the client modules" if plan.specs is None else ", ".join(plan.install)`.
   - The `install` result's message becomes `f"installing {what} on a fresh database failed (exit {result.returncode}); runbot's at_install build fails the same way"`.
   - The problem becomes `f"at_install part: installing {what} on a fresh database failed; see the 'install' result"`.

8. `grep -n "tags_mode\|at_install_roots\|at_install=" src/odoo_ci/*.py` must print nothing.

- [ ] **Step 4: Run the unit tests to verify they pass**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Run the real-Odoo at_install tests (GREEN)**

Run (background): `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q tests/test_runner_odoo.py -k at_install`
Expected: `4 passed`.

- [ ] **Step 6: Commit**

```bash
git add src/odoo_ci/runner.py src/odoo_ci/testspec.py tests/test_at_install_plan.py tests/test_testspec.py \
  tests/test_runner_odoo.py tests/fixtures/addons/odooci_fixture/__init__.py \
  tests/fixtures/addons/odooci_fixture/__manifest__.py tests/fixtures/addons/odooci_fixture/models.py \
  tests/fixtures/addons/odooci_fixture/security/ir.model.access.csv \
  tests/fixtures/addons/odooci_fixture/tests/test_fixture.py \
  tests/fixtures/addons/odooci_fixture_two/__init__.py tests/fixtures/addons/odooci_fixture_two/models.py
git commit -m "at_install tests run on a fresh database in every mode, never on the prepared one

Outside full mode, prepare ran at_install tests during -u/-i on a clone of the installed template,
and tags mode ran them while loading it: columns of modules loaded later already exist there, so a
NOT NULL one broke their INSERTs (psae-thg-ingredients, stock_reserve vs sale_stock). Prepare now
runs no test; a fresh-database part installs the modules whose at_install tests a run selects,
beside the workers, which always skip at_install tests. The static index skips it when nothing
selected is at_install.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Docs, full verification, backlog and handoff

**Files:**
- Modify: `docs/guide.md`, `CLAUDE.md`, `docs/backlog.md`
- Create: `docs/handoff/2026-10-15-at-install-fresh-db-done.md`

- [ ] **Step 1: Docs**

`docs/guide.md`, in the paragraph starting "It behaves like runbot where it matters", replace "full runs add an at_install part on a fresh database, like runbot's at_install build;" with:

```markdown
at_install tests always run while their modules are installed into a fresh database, like
runbot's at_install build (a full run installs every client module there; other runs install
only the modules whose at_install tests they run, so `--full` is the exact check);
```

`CLAUDE.md`, section "Runbot behaviour the code relies on", after the line "Without `-at_install`, Odoo 16–19 also run at_install tests on an existing DB.", add:

```markdown
  odoo-ci never does that: prepare installs/updates without tests, workers always pass
  `-at_install`, and at_install tests run in a fresh-database part (`runner.at_install_plan`).
  On an installed DB, columns of modules loaded later break their INSERTs (NOT NULL).
```

`docs/backlog.md`: remove the item **at_install tests run on an installed database (bug, next plan).** Then add to "Selection and labels": "**at_install tests of every module `-m` names.** Module runs run the at_install tests of new/changed modules only (as before the fresh-database change); running those of every named module would add a fresh install to every module run. (2026-10-15)"

Run: `uv run --extra dev python -m pytest -q tests/test_docs.py`
Expected: pass.

- [ ] **Step 2: Unit suite and lint**

Run: `uv run --extra dev python -m pytest -q` and `uv run --extra dev ruff check --output-format concise $(git diff main --name-only -- '*.py')`
Expected: all tests pass. Ruff finds nothing in the lines this branch added. Compare each file's count with `git show main:<file> | uv run --extra dev ruff check --output-format concise --stdin-filename <file> -`.

- [ ] **Step 3: Real-Odoo suite (18.0)**

Run as a harness background task:
`ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata uv run --extra dev python -m pytest -q -p no:cacheprovider > .superpowers/sdd/2026-10-15-at-install-on-a-fresh-database/full-real.log 2>&1`
Wait for the notification and read the summary.
Expected: all pass. The raw-tag runs (`odooci_stray`, `odooci_logged_tb`, `odooci_slow`) now add a fresh install of the fixture modules: a few seconds each. On any failure, use superpowers:systematic-debugging before changing code.

- [ ] **Step 4: Handoff**

Write `docs/handoff/2026-10-15-at-install-fresh-db-done.md` in the style of `docs/handoff/2026-10-14-parity-follow-ups-done.md`, with the sections State, Next (ranked), Lessons and Prompt for the next agent:
- what changed;
- the test counts from Steps 2–3;
- the parity limit (closure only; `--full` is exact);
- Next: carry over the 2026-10-14 list without its item 1.

- [ ] **Step 5: Commit**

```bash
git add docs/guide.md CLAUDE.md docs/backlog.md docs/handoff/2026-10-15-at-install-fresh-db-done.md
git commit -m "Docs, backlog and handoff: at_install tests run on a fresh database

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
