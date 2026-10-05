# odoo-ci Phase 3: Fast Selection + Baseline Labels Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `odoo-ci run` default to a *fast* run that selects only the tests a change can affect (with an explanation per test), and label every failure `new` or `baseline` ("not yours") from a background full run of the base branch.

**Architecture:** A static index (AST, no Odoo import, cached per source snapshot) lists, per module, the models it defines or extends and its test classes with their tags and the model names they mention. A change analysis turns the git diff into Odoo terms: changed modules, touched models, high-impact changes, views, assets, new dependencies. A selector applies the spec's rules (a)–(e) to these two and records why each test was chosen. Baselines are ordinary runs in a new `baseline` mode that test the base-branch export instead of the working tree. After every run, a daemon scheduler labels failures against the matching baseline, or queues a quick `basecheck` run of just the failures on the base branch plus a background baseline.

**Tech Stack:** Python ≥3.12 (stdlib `ast`, `xml.etree`, `csv`), the existing odoo-ci stack (FastAPI daemon, Typer CLI, SQLite store, pytest), git CLI, Odoo 16.0–19.0.

**Spec:** `docs/superpowers/specs/2026-10-02-odoo-ci-design.md` (rev 2 + Step 0 notes; phase order revised 2026-10-05). Read §4 Static index, §5 Selector, §9 Scheduler, §10 Classifier, *Interfaces*. Also read `docs/measurements/step0.md` (`## Replay`) for the selection rules' evidence.

## Global Constraints

- Python ≥3.12 for odoo-ci itself. Odoo code always runs with the project's configured venv python, never odoo-ci's.
- Supported Odoo versions: 16.0–19.0.
- The tool never modifies developer checkouts: only read-only git commands, `git fetch`, and `git archive`.
- Every database odoo-ci creates or drops starts with `odooci_`.
- Data lives in `data_dir` (default `~/.local/share/odoo-ci`); config in `~/.config/odoo-ci/config.toml` (override with `ODOOCI_CONFIG`).
- The daemon binds 127.0.0.1 only. No MCP server. Every CLI command supports `--json`; `docs/cli-json.md` is a stable contract: fields may be added, existing fields keep their meaning.
- `bootstrap.py` imports only the standard library at module level.
- The static index never imports Odoo or client code: AST and text only.
- Commit after every task. Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Real-Odoo tests need `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0` (and `ODOOCI_TEST_DATA=<writable dir>` when `~/.cache` is not writable). They are skipped without them.

### Deliberate deviations from the spec (record them in Task 8's spec update)
- **Rule (b) is class-level, not module-level.** The spec says "post_install tests of scope modules that define/inherit the touched models". Here that becomes: the test classes *that mention the model by name*, inside modules that define or extend it. Step 0 showed that whole modules explode on common models (`res.company`, `res.config.settings` are extended by most modules), while all five PR-caused failures in the replay were in classes that name the model. Task 9 measures the selection size and hit rate on the Step 0 PRs.
- **The traced map (§5), "base branch red on current Odoo" and `flaky` labels are not in this plan:** they belong to Phase 6 (tracing) and the new Phase 5 (invalidation, flaky retry).
- **The fallback for a missing baseline is a `basecheck` run.** It reruns only the failing tests on the base-branch export (spec §10: "reruns only the failing tests on a worktree of the base branch"). It uses the base export instead of a worktree.

## Review Focus

1. **A developer mid-edit: a Python or XML file that does not parse in the working tree.** The fast run must still run, select the file's module, and warn; it must not crash or select nothing. Pinned in Task 3 (`test_unparsable_working_file_is_noted_and_its_module_still_counts`) and Task 5 (warning on the run).
2. **Deleted and untracked files** (a module file removed, a brand-new model file never committed). Both must count as changes: the deleted file's classes from the old tree, the untracked file in full. Pinned in Task 3.
3. **A baseline for a different source snapshot or base commit.** It must never label results; labels only come from the exact (snapshot, base) key. Pinned in Task 1 (`find_baseline`) and Task 7 (`test_a_baseline_for_other_sources_never_labels`).
4. **A background baseline running when the developer starts a run.** The baseline must be preempted and requeued, and the interactive run must start right away instead of waiting ~30 minutes. Pinned in Task 7 (`test_interactive_run_preempts_a_background_baseline`).
5. **A database created before this plan** (the SQLite store has no `selection_json` column). The daemon must upgrade it in place, not crash. Pinned in Task 1 (`test_old_databases_gain_the_selection_column`).

## File Structure

```
src/odoo_ci/
  store.py          # + selection column (migration), baseline lookups, labels, interactive-first queue (Task 1)
  index.py          # NEW static index: models per module, test classes, cache per snapshot (Task 2)
  changes.py        # NEW diff → ChangeSet (models, high-impact changes, views, assets, deps) (Task 3)
  testspec.py       # + module_for_path (Task 3)
  selector.py       # NEW rules (a)–(e) → Selection with reasons and coverage (Task 4)
  config.py         # + fast_threshold, background_baselines (Tasks 5, 7)
  runner.py         # + modes fast / baseline / basecheck (Tasks 5, 6)
  cli.py            # + default fast, explain, baseline status|run, failures --label (Tasks 5, 6, 8)
  daemon/app.py     # + GET /baseline, results ?label= (Tasks 6, 8)
  daemon/executor.py# + on_finished hook, preemption of background runs (Task 7)
  daemon/scheduler.py # NEW labels + queueing of basecheck/baseline runs (Task 7)
  daemon/fetcher.py # + ensure a baseline after the daily fetch (Task 7)
  daemon/__main__.py# wiring (Task 7)
docs/cli-json.md, skill/odoo-ci/SKILL.md, README.md, docs/backlog.md, spec   (Task 8)
scripts/replay_selection.py   # measurement script for Task 9
docs/measurements/phase3.md   # Task 9 results
tests/test_index.py, tests/test_changes.py, tests/test_selector.py, tests/test_scheduler.py (new)
```

---

### Task 1: Store — selection column, baselines, labels, interactive-first queue

**Files:**
- Modify: `src/odoo_ci/store.py`
- Test: `tests/test_store.py`

**Interfaces:**
- Consumes: the existing `Store` (Phase 1).
- Produces:
  - `store.BACKGROUND_MODES = ("baseline",)`, `store.HISTORY_MODES = ("full", "changed", "module", "fast", "baseline")`.
  - `Store.update_run(..., selection=<dict>)`; `get_run()` returns `selection` (dict or `None`) and `labels` (`{"new": n, "baseline": n, "unlabelled": n}` over fail/error results, keys only when n > 0).
  - `Store.next_queued()` returns interactive runs before background ones. `Store.has_queued_interactive() -> bool`.
  - `Store.find_baseline(project_id, snapshot: dict, base_sha) -> dict | None` (latest `baseline` run with status passed/failed and exactly this key), `Store.pending_baseline(project_id) -> dict | None` (queued or running baseline).
  - `Store.failing_keys(run_id) -> set[tuple[str, str | None, str | None]]` (`(test_id, klass, method)` of fail/error results), `Store.set_labels({result_id: label})`, `Store.results(run_id, statuses=None, label=None)` (`label="unlabelled"` means NULL), `Store.runs_awaiting_labels(project_id, snapshot, base_sha) -> list[int]`.
  - JSON columns are written with `sort_keys=True`, so snapshot comparisons do not depend on key order.

- [ ] **Step 1: Write the failing tests.** Append to `tests/test_store.py`:

```python
import sqlite3

OLD_SCHEMA = """
CREATE TABLE projects (id INTEGER PRIMARY KEY, root TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
                       version TEXT NOT NULL, last_used_at REAL NOT NULL);
CREATE TABLE runs (id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
                   mode TEXT NOT NULL, args_json TEXT NOT NULL, status TEXT NOT NULL, phase TEXT,
                   head_sha TEXT, base_sha TEXT, dirty INTEGER, snapshot_json TEXT, tags_spec TEXT,
                   workers INTEGER, warnings_json TEXT NOT NULL DEFAULT '[]', error TEXT,
                   created_at REAL NOT NULL, started_at REAL, finished_at REAL);
"""


def test_old_databases_gain_the_selection_column(tmp_path):
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript(OLD_SCHEMA)
    db.close()

    store = Store(path)
    pid = store.upsert_project(tmp_path, "p", "18.0")
    run_id = store.create_run(pid, "fast", {})
    store.update_run(run_id, selection={"specs": ["/a"]})

    assert store.get_run(run_id)["selection"] == {"specs": ["/a"]}


def test_interactive_runs_are_taken_before_background_baselines(store, tmp_path):
    pid, baseline = new_run(store, tmp_path / "repo", "baseline")
    fast = store.create_run(pid, "fast", {})

    assert store.next_queued() == fast and store.has_queued_interactive()
    store.update_run(fast, status="passed")
    assert store.next_queued() == baseline and not store.has_queued_interactive()


def test_find_baseline_matches_snapshot_and_base_exactly(store, tmp_path):
    pid, b1 = new_run(store, tmp_path / "repo", "baseline")
    store.update_run(b1, status="failed", base_sha="aaa", snapshot={"odoo": "1", "enterprise": "2"})

    assert store.find_baseline(pid, {"enterprise": "2", "odoo": "1"}, "aaa")["id"] == b1
    assert store.find_baseline(pid, {"odoo": "1", "enterprise": "3"}, "aaa") is None
    assert store.find_baseline(pid, {"odoo": "1", "enterprise": "2"}, "bbb") is None

    b2 = store.create_run(pid, "baseline", {})
    assert store.pending_baseline(pid)["id"] == b2
    store.update_run(b2, status="error", base_sha="aaa", snapshot={"odoo": "1", "enterprise": "2"})
    assert store.find_baseline(pid, {"odoo": "1", "enterprise": "2"}, "aaa")["id"] == b1  # errors don't count
    assert store.pending_baseline(pid) is None


def test_labels_are_stored_counted_and_filterable(store, tmp_path):
    pid, run_id = new_run(store, tmp_path / "repo", "fast")
    a = store.add_result(run_id, fail_result("odoo.addons.m.tests.t.C.test_a", method="test_a"))
    b = store.add_result(run_id, fail_result())
    store.add_result(run_id, {"test_id": "ok", "status": "pass"})
    store.update_run(run_id, status="failed", base_sha="aaa", snapshot={"odoo": "1"})

    assert store.failing_keys(run_id) == {("odoo.addons.m.tests.t.C.test_a", "C", "test_a"),
                                          ("odoo.addons.m.tests.t.C.test_b", "C", "test_b")}
    assert store.get_run(run_id)["labels"] == {"unlabelled": 2}
    assert store.runs_awaiting_labels(pid, {"odoo": "1"}, "aaa") == [run_id]

    store.set_labels({a: "baseline", b: "new"})

    assert [r["id"] for r in store.results(run_id, ["fail", "error"], label="new")] == [b]
    assert store.get_run(run_id)["labels"] == {"baseline": 1, "new": 1}
    assert store.runs_awaiting_labels(pid, {"odoo": "1"}, "aaa") == []
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_store.py -q`
Expected: FAIL. `test_old_databases_gain_the_selection_column` fails with `ValueError: unknown run fields: ['selection']`; the others with `AttributeError` (`has_queued_interactive`, `find_baseline`, `failing_keys`).

- [ ] **Step 3: Implement.** In `src/odoo_ci/store.py`:

Add `selection_json TEXT,` to the `runs` table in `SCHEMA`, right after `error TEXT,`, and add after `SCHEMA`:

```python
# Columns added after Phase 2: (table, column, declaration). Applied to existing databases.
MIGRATIONS = [("runs", "selection_json", "TEXT")]
```

Replace the constants block (`TERMINAL` … `RUN_SELECT`) with:

```python
TERMINAL = ("passed", "failed", "error", "cancelled", "aborted")
BACKGROUND_MODES = ("baseline",)
HISTORY_MODES = ("full", "changed", "module", "fast", "baseline")  # runs whose durations feed sharding
JSON_COLUMNS = {"args_json": "args", "snapshot_json": "snapshot", "warnings_json": "warnings",
                "installed_json": "installed", "selection_json": "selection"}
KEY_TO_COLUMN = {key: column for column, key in JSON_COLUMNS.items()}
RUN_FIELDS = {"status", "phase", "head_sha", "base_sha", "dirty", "snapshot", "tags_spec",
              "workers", "error", "started_at", "finished_at", "warnings", "selection"}
RESULT_COLUMNS = ("test_id", "module", "klass", "method", "status", "duration", "message",
                  "traceback", "log_tail", "label", "worker", "logfile")
LIST_COLUMNS = "id, run_id, test_id, module, klass, method, status, duration, message, label, worker"
RUN_SELECT = ("SELECT r.*, p.root AS project_root, p.name AS project_name, p.version AS version "
              "FROM runs r JOIN projects p ON p.id = r.project_id")
_IN = lambda values: ", ".join(f"'{v}'" for v in values)  # noqa: E731 - constants only, never user input
```

In `Store.__init__`, after `self._db.executescript(SCHEMA)`:

```python
            for table, column, declaration in MIGRATIONS:
                existing = {row[1] for row in self._db.execute(f"PRAGMA table_info({table})")}
                if column not in existing:
                    self._db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
```

In `update_run`, write JSON with sorted keys:

```python
            values.append(json.dumps(value, sort_keys=True) if column in JSON_COLUMNS else value)
```

Replace `_with_counts` and `next_queued`, and add `has_queued_interactive`:

```python
    def _with_counts(self, run: dict) -> dict:
        rows = self._query("SELECT status, COUNT(*) AS n FROM results WHERE run_id = ? GROUP BY status",
                           (run["id"],))
        run["counts"] = {r["status"]: r["n"] for r in rows}
        rows = self._query("SELECT COALESCE(label, 'unlabelled') AS label, COUNT(*) AS n FROM results "
                           "WHERE run_id = ? AND status IN ('fail', 'error') GROUP BY 1", (run["id"],))
        run["labels"] = {r["label"]: r["n"] for r in rows}
        return run
```

```python
    def next_queued(self) -> int | None:
        """Interactive runs first; background runs (baselines) only when nothing else waits."""
        rows = self._query("SELECT id FROM runs WHERE status = 'queued' ORDER BY "
                           f"CASE WHEN mode IN ({_IN(BACKGROUND_MODES)}) THEN 1 ELSE 0 END, id LIMIT 1")
        return rows[0]["id"] if rows else None

    def has_queued_interactive(self) -> bool:
        return bool(self._query("SELECT 1 FROM runs WHERE status = 'queued' "
                                f"AND mode NOT IN ({_IN(BACKGROUND_MODES)}) LIMIT 1"))
```

Add a `# baselines and labels` section after `abort_unfinished`:

```python
    # baselines and labels
    def find_baseline(self, project_id: int, snapshot: dict, base_sha: str) -> dict | None:
        """Latest finished baseline for exactly this (snapshot, base commit)."""
        rows = self._query(f"{RUN_SELECT} WHERE r.project_id = ? AND r.mode = 'baseline' "
                           "AND r.status IN ('passed', 'failed') AND r.base_sha = ? AND r.snapshot_json = ? "
                           "ORDER BY r.id DESC LIMIT 1",
                           (project_id, base_sha, json.dumps(snapshot, sort_keys=True)))
        return self._with_counts(rows[0]) if rows else None

    def pending_baseline(self, project_id: int) -> dict | None:
        rows = self._query(f"{RUN_SELECT} WHERE r.project_id = ? AND r.mode = 'baseline' "
                           "AND r.status IN ('queued', 'running') ORDER BY r.id DESC LIMIT 1", (project_id,))
        return rows[0] if rows else None

    def failing_keys(self, run_id: int) -> set[tuple[str, str | None, str | None]]:
        rows = self._query("SELECT test_id, klass, method FROM results "
                           "WHERE run_id = ? AND status IN ('fail', 'error')", (run_id,))
        return {(r["test_id"], r["klass"], r["method"]) for r in rows}

    def set_labels(self, labels: dict[int, str]) -> None:
        with self._lock:
            self._db.executemany("UPDATE results SET label = ? WHERE id = ?",
                                 [(label, result_id) for result_id, label in labels.items()])

    def runs_awaiting_labels(self, project_id: int, snapshot: dict, base_sha: str) -> list[int]:
        """Finished non-baseline runs on this key that still have unlabelled failures."""
        rows = self._query(
            "SELECT DISTINCT r.id FROM runs r JOIN results res ON res.run_id = r.id "
            "WHERE r.project_id = ? AND r.mode NOT IN ('baseline', 'basecheck') "
            "AND r.status IN ('passed', 'failed', 'error') AND r.base_sha = ? AND r.snapshot_json = ? "
            "AND res.status IN ('fail', 'error') AND res.label IS NULL ORDER BY r.id",
            (project_id, base_sha, json.dumps(snapshot, sort_keys=True)))
        return [r["id"] for r in rows]
```

Replace `results` with a version that filters on labels:

```python
    def results(self, run_id: int, statuses: list[str] | None = None,
                label: str | None = None) -> list[dict]:
        sql, params = f"SELECT {LIST_COLUMNS} FROM results WHERE run_id = ?", [run_id]
        if statuses:
            sql += f" AND status IN ({', '.join('?' for _ in statuses)})"
            params += list(statuses)
        if label == "unlabelled":
            sql += " AND label IS NULL"
        elif label:
            sql += " AND label = ?"
            params.append(label)
        return self._query(sql + " ORDER BY id", params)
```

In both `module_durations` and `test_durations`, replace `AND ru.mode IN ('full', 'changed', 'module')` with an f-string using the constant (make each SQL literal an f-string):

```python
                  WHERE ru.project_id = ? AND ru.mode IN ({_IN(HISTORY_MODES)})
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_store.py -q`
Expected: all pass (the 9 existing tests + 4 new = 13).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/store.py tests/test_store.py
git commit -m "Store: selection column, baselines, labels, interactive-first queue

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 2: Static index — models and test classes per module

**Files:**
- Create: `src/odoo_ci/index.py`
- Test: `tests/test_index.py`

**Interfaces:**
- Consumes: `ModuleInfo` and `module_info` (Phase 1, `odoo_ci.manifest`).
- Produces (`odoo_ci.index`):
  - `TestClass(module: str, klass: str, post_install: bool, standard: bool, browser: bool, models: tuple[str, ...])` (frozen). `models` holds every dotted lower-case string literal in the class and its in-module base classes (`"sale.order"`, but also xmlids like `"base.main_company"`; consumers intersect it with real model names). `browser` means the class (or a base) calls `start_tour(` or `browser_js(`.
  - `ModuleIndex(name: str, models: tuple[str, ...], tests: tuple[TestClass, ...], notes: tuple[str, ...] = ())` (frozen). `models` holds the models the module defines (`_name`) or, without `_name`, extends (`_inherit`).
  - `model_names(node: ast.ClassDef) -> list[str]`
  - `index_module(info: ModuleInfo) -> ModuleIndex`
  - `index_cache_dir(data_dir: Path, version: str, shas: dict[str, str]) -> Path` (= `data_dir / "index" / f"{version}-{hash16}-v{INDEX_VERSION}"`)
  - `load_index(modules: dict[str, ModuleInfo], cache_dir: Path | None, cacheable: Callable[[ModuleInfo], bool]) -> dict[str, ModuleIndex]`
- Tag rules mirror Odoo's `tagged`: a class starts from the tags of its first in-module base (else `{"standard", "at_install"}`); each `@tagged(...)` adds tags, or removes them when prefixed with `-`. Only files reachable from `tests/__init__.py` through `from . import …` / `from .x import …` count, as in Odoo.

- [ ] **Step 1: Write the failing tests.** Create `tests/test_index.py`:

```python
from odoo_ci.index import index_cache_dir, index_module, load_index
from odoo_ci.manifest import module_info
from tests.helpers import manifest, write_files

MODELS = '''
from odoo import fields, models


class Order(models.Model):
    _inherit = "sale.order"


class Thing(models.Model):
    _name = "acme.thing"
    _inherit = ["mail.thread"]


class Both(models.Model):
    _inherit = ["res.partner", "res.users"]
'''

COMMON = '''
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class AcmeCommon(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.order = cls.env["sale.order"].create({})
'''

TESTS_A = '''
from odoo.tests import HttpCase, TransactionCase, tagged
from .common import AcmeCommon


class TestOrders(AcmeCommon):
    def test_confirm(self):
        self.env["account.move"].search([])


@tagged("-standard", "slow")
class TestSlow(TransactionCase):
    def test_slow(self):
        pass


class TestDefault(TransactionCase):
    def test_x(self):
        self.env.ref("base.main_company")


@tagged("post_install", "-at_install")
class TestUi(HttpCase):
    def test_tour(self):
        self.start_tour("/odoo", "acme_tour")
'''

UNUSED = '''
from odoo.tests import TransactionCase


class TestNever(TransactionCase):
    def test_n(self):
        pass
'''


def make_module(root, files):
    write_files(root / "acme", {"__manifest__.py": manifest(), "__init__.py": "", **files})
    return module_info(root / "acme")


def test_models_defined_or_extended(tmp_path):
    info = make_module(tmp_path, {"models/order.py": MODELS, "tests/__init__.py": ""})
    # Thing defines acme.thing; it does not extend mail.thread
    assert index_module(info).models == ("acme.thing", "res.partner", "res.users", "sale.order")


def test_test_classes_tags_inheritance_browser_and_models(tmp_path):
    info = make_module(tmp_path, {"tests/__init__.py": "from . import common, test_a\n",
                                  "tests/common.py": COMMON, "tests/test_a.py": TESTS_A,
                                  "tests/test_unused.py": UNUSED})
    tests = {t.klass: t for t in index_module(info).tests}

    assert set(tests) == {"TestOrders", "TestSlow", "TestDefault", "TestUi"}  # no tests: AcmeCommon
    orders = tests["TestOrders"]
    assert orders.post_install and orders.standard and not orders.browser
    assert orders.models == ("account.move", "sale.order")  # sale.order comes from AcmeCommon
    assert not tests["TestSlow"].standard and not tests["TestSlow"].post_install
    assert not tests["TestDefault"].post_install and "base.main_company" in tests["TestDefault"].models
    assert tests["TestUi"].browser and tests["TestUi"].post_install


def test_test_subpackages_are_followed(tmp_path):
    info = make_module(tmp_path, {"tests/__init__.py": "from . import sub\n",
                                  "tests/sub/__init__.py": "from . import test_s\n",
                                  "tests/sub/test_s.py": UNUSED})
    assert [t.klass for t in index_module(info).tests] == ["TestNever"]


def test_unparsable_files_are_noted_not_fatal(tmp_path):
    info = make_module(tmp_path, {"models/broken.py": "class X(:\n", "models/order.py": MODELS,
                                  "tests/__init__.py": ""})
    index = index_module(info)
    assert "sale.order" in index.models
    assert any("broken.py" in note for note in index.notes)


def test_cacheable_modules_are_read_back_from_the_cache(tmp_path):
    info = make_module(tmp_path / "src", {"models/order.py": MODELS, "tests/__init__.py": ""})
    cache = tmp_path / "cache"
    first = load_index({"acme": info}, cache, cacheable=lambda i: True)
    (info.path / "models" / "order.py").write_text("")  # a cached module is not read again

    assert load_index({"acme": info}, cache, cacheable=lambda i: True) == first
    assert load_index({"acme": info}, cache, cacheable=lambda i: False)["acme"].models == ()
    (cache / "acme.json").write_text("{broken")
    assert load_index({"acme": info}, cache, cacheable=lambda i: True)["acme"].models == ()  # rebuilt


def test_cache_dir_depends_on_version_and_shas_not_key_order(tmp_path):
    a = index_cache_dir(tmp_path, "18.0", {"odoo": "1", "enterprise": "2"})
    assert a == index_cache_dir(tmp_path, "18.0", {"enterprise": "2", "odoo": "1"})
    assert a != index_cache_dir(tmp_path, "18.0", {"odoo": "1", "enterprise": "3"})
    assert a != index_cache_dir(tmp_path, "17.0", {"odoo": "1", "enterprise": "2"})
    assert a.parent == tmp_path / "index"
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_index.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'odoo_ci.index'`.

- [ ] **Step 3: Implement `src/odoo_ci/index.py`**

```python
"""Static index of Odoo modules: the models each module defines or extends, and its test
classes with their tags and the model names they mention.

Built from the AST only (Odoo and client code are never imported). Standard modules are
cached per source snapshot; client modules are indexed on every run (they are few and change).
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from .manifest import ModuleInfo

INDEX_VERSION = 1
DEFAULT_TAGS = frozenset({"standard", "at_install"})
DOTTED = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
SKIP_DIRS = {"tests", "migrations", "upgrades", "static", "__pycache__"}
BROWSER_CALLS = ("start_tour(", "browser_js(")


@dataclass(frozen=True)
class TestClass:
    module: str
    klass: str
    post_install: bool
    standard: bool
    browser: bool
    models: tuple[str, ...]


@dataclass(frozen=True)
class ModuleIndex:
    name: str
    models: tuple[str, ...]
    tests: tuple[TestClass, ...]
    notes: tuple[str, ...] = ()


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [v for v in value if isinstance(v, str)]
    return []


def model_names(node: ast.ClassDef) -> list[str]:
    """Models a class defines (`_name`) or, when it has no `_name`, extends (`_inherit`)."""
    name, inherit = None, []
    for stmt in node.body:
        if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)):
            continue
        try:
            value = ast.literal_eval(stmt.value)
        except (ValueError, TypeError, SyntaxError):
            continue
        if stmt.targets[0].id == "_name" and isinstance(value, str):
            name = value
        elif stmt.targets[0].id == "_inherit":
            inherit = _strings(value)
    return [name] if name else inherit


def _parse(path: Path, notes: list[str]) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(errors="replace"), filename=str(path))
    except SyntaxError as e:
        notes.append(f"cannot parse {path}: {e.msg} (line {e.lineno})")
        return None


def _test_files(package: Path) -> list[Path]:
    """Files Odoo would load: what tests/__init__.py imports with `from . import …`."""
    init = package / "__init__.py"
    if not init.is_file():
        return []
    try:
        tree = ast.parse(init.read_text(errors="replace"))
    except SyntaxError:
        return []
    files: list[Path] = []
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom) or node.level != 1:
            continue
        targets = [node.module] if node.module else [alias.name for alias in node.names]
        for target in targets:
            path = package.joinpath(*target.split("."))
            if path.is_dir():
                files += _test_files(path)
            elif path.with_suffix(".py").is_file():
                files.append(path.with_suffix(".py"))
    return list(dict.fromkeys(files))


def _base_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _decorator_tags(node: ast.ClassDef) -> list[str]:
    tags: list[str] = []
    for deco in node.decorator_list:
        if isinstance(deco, ast.Call) and _base_name(deco.func) == "tagged":
            tags += [a.value for a in deco.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    return tags


def _test_classes(info: ModuleInfo, notes: list[str]) -> list[TestClass]:
    classes: dict[str, dict] = {}
    for path in _test_files(info.path / "tests"):
        tree = _parse(path, notes)
        if tree is None:
            continue
        source = path.read_text(errors="replace")
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            segment = ast.get_source_segment(source, node) or ""
            classes[node.name] = {
                "bases": [_base_name(b) for b in node.bases],
                "tags": _decorator_tags(node),
                "has_tests": any(isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))
                                 and s.name.startswith("test") for s in node.body),
                "browser": any(call in segment for call in BROWSER_CALLS),
                "models": {c.value for c in ast.walk(node) if isinstance(c, ast.Constant)
                           and isinstance(c.value, str) and DOTTED.match(c.value)},
            }

    resolved: dict[str, tuple] = {}

    def resolve(name: str, seen: frozenset[str]) -> tuple:
        if name in resolved:
            return resolved[name]
        data = classes[name]
        inherited, has_tests, browser, models = None, data["has_tests"], data["browser"], set(data["models"])
        for base in data["bases"]:
            if base in classes and base not in seen and base != name:
                b_tags, b_tests, b_browser, b_models = resolve(base, seen | {name})
                if inherited is None:  # Odoo reads test_tags through the MRO: first base wins
                    inherited = b_tags
                has_tests, browser = has_tests or b_tests, browser or b_browser
                models |= b_models
        tags = set(inherited if inherited is not None else DEFAULT_TAGS)
        for tag in data["tags"]:
            if tag.startswith("-"):
                tags.discard(tag[1:])
            else:
                tags.add(tag)
        resolved[name] = (frozenset(tags), has_tests, browser, frozenset(models))
        return resolved[name]

    out = []
    for name in classes:
        tags, has_tests, browser, models = resolve(name, frozenset())
        if has_tests:
            out.append(TestClass(info.name, name, "post_install" in tags, "standard" in tags,
                                 browser, tuple(sorted(models))))
    return out


def index_module(info: ModuleInfo) -> ModuleIndex:
    notes: list[str] = []
    models: set[str] = set()
    for path in sorted(info.path.rglob("*.py")):
        if SKIP_DIRS & set(path.relative_to(info.path).parts[:-1]):
            continue
        tree = _parse(path, notes)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                models.update(model_names(node))
    return ModuleIndex(info.name, tuple(sorted(models)), tuple(_test_classes(info, notes)), tuple(notes))


def index_cache_dir(data_dir: Path, version: str, shas: dict[str, str]) -> Path:
    digest = hashlib.sha256(json.dumps(shas, sort_keys=True).encode()).hexdigest()[:16]
    return data_dir / "index" / f"{version}-{digest}-v{INDEX_VERSION}"


def _from_json(data: dict) -> ModuleIndex:
    return ModuleIndex(data["name"], tuple(data["models"]),
                       tuple(TestClass(**{**t, "models": tuple(t["models"])}) for t in data["tests"]),
                       tuple(data["notes"]))


def load_index(modules: dict[str, ModuleInfo], cache_dir: Path | None,
               cacheable: Callable[[ModuleInfo], bool]) -> dict[str, ModuleIndex]:
    out: dict[str, ModuleIndex] = {}
    for name, info in modules.items():
        path = cache_dir / f"{name}.json" if cache_dir is not None and cacheable(info) else None
        if path is not None and path.exists():
            try:
                out[name] = _from_json(json.loads(path.read_text()))
                continue
            except (ValueError, KeyError, TypeError):
                pass  # unreadable cache entry: rebuild it
        index = index_module(info)
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(asdict(index)))
            tmp.replace(path)
        out[name] = index
    return out
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_index.py -q`
Expected: 6 passed.

- [ ] **Step 5: Check the cost on real Odoo** (no assertion, a number for Task 9):

```bash
uv run python - <<'EOF'
import time
from pathlib import Path
from odoo_ci.index import index_module
from odoo_ci.manifest import scan_addons
dirs = [Path("/home/odoo/odoo-dev/odoo-18.0/addons"), Path("/home/odoo/odoo-dev/odoo-18.0/odoo/addons"),
        Path("/home/odoo/odoo-dev/enterprise-18.0")]
mods = scan_addons(dirs)
t = time.time()
idx = {n: index_module(i) for n, i in mods.items()}
print(len(idx), "modules", round(time.time() - t, 1), "s,",
      sum(len(i.tests) for i in idx.values()), "test classes,",
      sum(1 for i in idx.values() for t in i.tests if t.post_install and t.standard), "post_install")
EOF
```
Expected: one line, e.g. `1300 modules 40 s, 9000 test classes, 4000 post_install`. Indexing every module is the worst case: a run indexes only its scope, once per snapshot.

- [ ] **Step 6: Commit**

```bash
git add src/odoo_ci/index.py tests/test_index.py
git commit -m "Static index: models per module and test classes with tags

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 3: Change analysis — the diff in Odoo terms

**Files:**
- Create: `src/odoo_ci/changes.py`
- Modify: `src/odoo_ci/testspec.py` (add `module_for_path`, use it in `changed_modules`)
- Test: `tests/test_changes.py`

**Interfaces:**
- Consumes: `gitutil.git(repo, *args, check=True) -> str` and `gitutil.changed_paths(repo, base_sha) -> list[str]` (repo-relative paths, untracked included); `index.model_names` (Task 2); `ModuleInfo`, `scan_addons` (Phase 1).
- Produces:
  - `testspec.module_for_path(path: str, tree: Path, index: dict[str, ModuleInfo]) -> str | None`: the client module a repo-relative path belongs to (repo root or one container level deep, as `changed_modules` already does).
  - `changes.ChangeSet` dataclass, every field defaulting to empty:
    - `modules: list[str]`: changed modules, sorted.
    - `touched: dict[str, list[str]]`: model → reasons.
    - `blast: dict[str, list[str]]`: model → reasons for high-impact changes.
    - `views: list[str]`
    - `assets: list[str]`
    - `patched: dict[str, list[str]]`: module whose JS a changed asset imports (`@module/…`) → reasons.
    - `added_deps: dict[str, list[str]]`
    - `notes: list[str]`: what could not be analysed.
  - `changes.analyse_changes(repo: Path, base_sha: str, paths: list[str], index: dict[str, ModuleInfo], known_models: set[str]) -> ChangeSet`
- What counts as what:
  - **Python files outside `tests/`, `migrations/`, `upgrades/`:** a model class whose lines overlap a changed hunk (old side for the old file, new side for the new) touches its models. Inside such a class, a changed `create`/`write`/`unlink`/`_compute*` method or a changed `fields.X(..., required=True)` is high-impact.
  - **XML:** a record added, removed or changed. `ir.ui.view` records and `<template>`s count as views; a view also touches its `model`. `ir.rule` records are high-impact for their model.
  - **`ir.model.access.csv`:** any added or removed row is high-impact for its model.
  - **`__manifest__.py`:** new `depends` become `added_deps`.
  - **`static/`:** `.js/.scss/.css/.xml` files are assets.
  - **Anything else in a module** (tests, `.po`, data files) only marks the module changed.
  - **A file that cannot be parsed** is noted, and its module still counts.

- [ ] **Step 1: Write the failing tests.** Create `tests/test_changes.py`:

```python
from odoo_ci.changes import analyse_changes
from odoo_ci.gitutil import changed_paths
from odoo_ci.manifest import scan_addons
from odoo_ci.testspec import changed_modules, module_for_path
from tests.helpers import commit_all, git, make_repo, manifest

SALE = '''from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    note_x = fields.Char()

    def action_x(self):
        return True


class Partner(models.Model):
    _inherit = "res.partner"

    flag = fields.Boolean()
'''

VIEWS = '''<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <record id="view_order_form_x" model="ir.ui.view">
        <field name="name">sale.order.form.x</field>
        <field name="model">sale.order</field>
        <field name="arch" type="xml"><form><field name="note_x"/></form></field>
    </record>
    <record id="action_x" model="ir.actions.act_window">
        <field name="name">X</field>
        <field name="res_model">sale.order</field>
    </record>
</odoo>
'''

ACCESS = "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n" \
         "access_order_x,order x,sale.model_sale_order,base.group_user,1,0,0,0\n"

KNOWN = {"sale.order", "res.partner", "stock.picking", "ir.actions.act_window"}


def repo_with_module(tmp_path):
    files = {
        "README.md": "readme\n",
        "psae_x/__init__.py": "",
        "psae_x/__manifest__.py": manifest(depends=["sale"]),
        "psae_x/models/sale.py": SALE,
        "psae_x/views/sale.xml": VIEWS,
        "psae_x/security/ir.model.access.csv": ACCESS,
        "psae_x/static/src/x.js": 'import { patch } from "@web/core/utils/patch";\n',
        "psae_x/tests/__init__.py": "",
    }
    repo = make_repo(tmp_path / "psae-acme", files, branch="18.0-x")
    return repo, git(repo, "rev-parse", "HEAD")


def analyse(repo, base):
    index = scan_addons([repo])
    return analyse_changes(repo, base, changed_paths(repo, base), index, KNOWN)


def edit(repo, rel, old, new):
    path = repo / rel
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def test_a_changed_method_touches_only_its_model(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "return True", "return False")
    changes = analyse(repo, base)
    assert changes.modules == ["psae_x"]
    assert changes.touched == {"sale.order": ["psae_x/models/sale.py: class SaleOrder"]}
    assert changes.blast == {}


def test_write_override_and_required_field_are_high_impact(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    def action_x(self):",
         "    def write(self, vals):\n        return super().write(vals)\n\n    def action_x(self):")
    edit(repo, "psae_x/models/sale.py", "    flag = fields.Boolean()",
         "    flag = fields.Boolean()\n    ref_y = fields.Char(required=True)")
    changes = analyse(repo, base)
    assert changes.blast == {
        "sale.order": ["psae_x/models/sale.py: write() override in SaleOrder"],
        "res.partner": ["psae_x/models/sale.py: required field ref_y in Partner"],
    }


def test_view_change_and_record_rule(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/views/sale.xml", '<field name="note_x"/>', '<field name="note_x" invisible="1"/>')
    edit(repo, "psae_x/views/sale.xml", "</odoo>",
         '    <record id="rule_x" model="ir.rule">\n        <field name="name">x</field>\n'
         '        <field name="model_id" ref="sale.model_sale_order"/>\n    </record>\n</odoo>')
    changes = analyse(repo, base)
    assert changes.views == ["psae_x/views/sale.xml: view_order_form_x"]
    assert changes.touched == {"sale.order": ["psae_x/views/sale.xml: view view_order_form_x"]}
    assert changes.blast == {"sale.order": ["psae_x/views/sale.xml: record rule rule_x"]}


def test_access_rule_change_is_high_impact(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/security/ir.model.access.csv", "1,0,0,0", "1,1,0,0")
    changes = analyse(repo, base)
    assert list(changes.blast) == ["sale.order"]
    assert "access rule access_order_x" in changes.blast["sale.order"][0]


def test_new_dependency_and_assets(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/__manifest__.py", "'sale'", "'sale', 'stock'")
    (repo / "psae_x/static/src/x.js").write_text(
        'import { patch } from "@web/core/utils/patch";\nimport { Chatter } from "@mail/chatter";\n')
    changes = analyse(repo, base)
    assert list(changes.added_deps) == ["stock"]
    assert changes.assets == ["psae_x/static/src/x.js"]
    assert set(changes.patched) == {"mail", "web"}


def test_untracked_and_deleted_files_count(tmp_path):
    repo, base = repo_with_module(tmp_path)
    (repo / "psae_x/models/picking.py").write_text(
        'from odoo import models\n\n\nclass Picking(models.Model):\n    _inherit = "stock.picking"\n')
    (repo / "psae_x/models/sale.py").unlink()
    changes = analyse(repo, base)
    assert set(changes.touched) == {"stock.picking", "sale.order", "res.partner"}


def test_unparsable_working_file_is_noted_and_its_module_still_counts(tmp_path):
    repo, base = repo_with_module(tmp_path)
    (repo / "psae_x/models/sale.py").write_text(SALE + "\n    def broken(:\n")
    (repo / "psae_x/views/sale.xml").write_text("<odoo><record")
    changes = analyse(repo, base)
    assert changes.modules == ["psae_x"]
    assert any("psae_x/models/sale.py" in n for n in changes.notes)
    assert any("psae_x/views/sale.xml" in n for n in changes.notes)


def test_files_outside_modules_are_ignored(tmp_path):
    repo, base = repo_with_module(tmp_path)
    (repo / "README.md").write_text("changed\n")
    changes = analyse(repo, base)
    assert changes.modules == [] and changes.touched == {}


def test_module_for_path_and_changed_modules_agree(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    index = scan_addons([repo])
    assert module_for_path("psae_x/models/sale.py", repo, index) == "psae_x"
    assert module_for_path("README.md", repo, index) is None
    assert changed_modules(["psae_x/models/sale.py", "README.md"], repo, index) == ["psae_x"]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_changes.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'odoo_ci.changes'`.

- [ ] **Step 3: Add `module_for_path` to `src/odoo_ci/testspec.py`.** Replace `changed_modules` with:

```python
def module_for_path(path: str, tree: Path, index: dict[str, ModuleInfo]) -> str | None:
    """The client module a repo-relative path belongs to (repo root or one container deep)."""
    parts = Path(path).parts
    if not parts:
        return None
    first = parts[0]
    if first in index and index[first].path.parent == tree:
        return first
    if len(parts) >= 2 and parts[1] in index and index[parts[1]].path.parent == tree / first:
        return parts[1]
    return None


def changed_modules(paths: list[str], tree: Path, index: dict[str, ModuleInfo]) -> list[str]:
    """Modules of the client tree touched by `paths` (relative to the repo root)."""
    found: set[str] = set()
    for path in paths:
        module = module_for_path(path, tree, index)
        if module is not None:
            found.add(module)
            continue
        parts = Path(path).parts
        if len(parts) == 1 and (tree / parts[0]).is_dir():  # a submodule pointer moved
            found |= {name for name, info in index.items() if info.path.parent == tree / parts[0]}
    return sorted(found)
```

- [ ] **Step 4: Implement `src/odoo_ci/changes.py`**

```python
"""What a diff changes, in Odoo terms: modules, models, views, access rules, assets, manifests."""
from __future__ import annotations

import ast
import csv
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .gitutil import git
from .index import model_names
from .manifest import ModuleInfo
from .testspec import module_for_path

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.M)
JS_IMPORT = re.compile(r"""(?:from|import)\s+["']@(\w+)/""")
BLAST_METHODS = {"create", "write", "unlink"}
ASSET_SUFFIXES = {".js", ".scss", ".css", ".xml"}
NOT_MODEL_CODE = {"tests", "migrations", "upgrades"}
PARSE_ERRORS = (SyntaxError, ValueError, ET.ParseError, csv.Error, UnicodeDecodeError)


@dataclass
class ChangeSet:
    modules: list[str] = field(default_factory=list)
    touched: dict[str, list[str]] = field(default_factory=dict)
    blast: dict[str, list[str]] = field(default_factory=dict)
    views: list[str] = field(default_factory=list)
    assets: list[str] = field(default_factory=list)
    patched: dict[str, list[str]] = field(default_factory=dict)
    added_deps: dict[str, list[str]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def add(self, kind: str, key: str, reason: str) -> None:
        bucket = getattr(self, kind).setdefault(key, [])
        if reason not in bucket:
            bucket.append(reason)


def analyse_changes(repo: Path, base_sha: str, paths: list[str], index: dict[str, ModuleInfo],
                    known_models: set[str]) -> ChangeSet:
    changes = ChangeSet()
    modules: set[str] = set()
    by_flat: dict[str, list[str]] = {}
    for model in known_models:
        by_flat.setdefault(model.replace(".", "_"), []).append(model)
    for path in paths:
        module = module_for_path(path, repo, index)
        if module is None:
            continue
        modules.add(module)
        inner = (repo / path).relative_to(index[module].path).parts
        name = inner[-1] if inner else ""
        old = git(repo, "show", f"{base_sha}:{path}", check=False) or None
        new = (repo / path).read_text(errors="replace") if (repo / path).is_file() else None
        try:
            if inner and inner[0] == "static":
                if PurePosixPath(name).suffix in ASSET_SUFFIXES:
                    changes.assets.append(path)
                    for imported in sorted(set(JS_IMPORT.findall(new or ""))):
                        if imported != module:
                            changes.add("patched", imported, f"{path} imports @{imported}")
            elif name == "__manifest__.py":
                _manifest(changes, path, old, new)
            elif name.endswith(".py") and not NOT_MODEL_CODE & set(inner[:-1]):
                _python(changes, repo, base_sha, path, old, new)
            elif name == "ir.model.access.csv":
                _access(changes, path, old, new, by_flat)
            elif name.endswith(".xml"):
                _xml(changes, path, old, new, by_flat)
        except PARSE_ERRORS as e:
            changes.notes.append(f"could not analyse {path}: {e}; only its module's tests are selected")
    changes.modules = sorted(modules)
    return changes


def _span(node: ast.AST) -> tuple[int, int]:
    start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
    return start, node.end_lineno or node.lineno


def _overlaps(node: ast.AST, lines: set[int]) -> bool:
    start, end = _span(node)
    return any(start <= line <= end for line in lines)


def _changed_lines(repo: Path, base_sha: str, path: str, old: str | None,
                   new: str | None) -> tuple[set[int], set[int]]:
    if old is None:
        return set(), set(range(1, len((new or "").splitlines()) + 1))
    if new is None:
        return set(range(1, len(old.splitlines()) + 1)), set()
    old_lines: set[int] = set()
    new_lines: set[int] = set()
    for m in HUNK.finditer(git(repo, "diff", "-U0", base_sha, "--", path, check=False)):
        a, b, c, d = int(m[1]), int(m[2] or 1), int(m[3]), int(m[4] or 1)
        old_lines.update(range(a, a + b))
        new_lines.update(range(c, c + d))
    return old_lines, new_lines


def _is_required_field(value: ast.expr) -> bool:
    return (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
            and isinstance(value.func.value, ast.Name) and value.func.value.id == "fields"
            and any(k.arg == "required" and isinstance(k.value, ast.Constant) and k.value.value is True
                    for k in value.keywords))


def _blast_reasons(node: ast.ClassDef, lines: set[int]) -> list[str]:
    reasons = []
    for stmt in node.body:
        if not _overlaps(stmt, lines):
            continue
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                stmt.name in BLAST_METHODS or stmt.name.startswith("_compute")):
            reasons.append(f"{stmt.name}() override")
        elif isinstance(stmt, ast.Assign) and _is_required_field(stmt.value):
            reasons.append(f"required field {getattr(stmt.targets[0], 'id', '?')}")
    return reasons


def _python(changes: ChangeSet, repo: Path, base_sha: str, path: str, old: str | None,
            new: str | None) -> None:
    old_lines, new_lines = _changed_lines(repo, base_sha, path, old, new)
    for text, lines, side in ((old, old_lines, "before"), (new, new_lines, "after")):
        if not text or not lines:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError as e:
            changes.notes.append(f"cannot parse {path} ({side} the change): {e.msg} (line {e.lineno}); "
                                 "only its module's tests are selected")
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or not _overlaps(node, lines):
                continue
            for model in model_names(node):
                changes.add("touched", model, f"{path}: class {node.name}")
                for reason in _blast_reasons(node, lines):
                    changes.add("blast", model, f"{path}: {reason} in {node.name}")


def _depends(text: str | None) -> set[str]:
    if not text:
        return set()
    data = ast.literal_eval(text)
    return set(data.get("depends") or ()) if isinstance(data, dict) else set()


def _manifest(changes: ChangeSet, path: str, old: str | None, new: str | None) -> None:
    for dep in sorted(_depends(new) - _depends(old)):
        changes.add("added_deps", dep, f"{path} now depends on {dep}")


def _model_from_ref(ref: str, by_flat: dict[str, list[str]]) -> str | None:
    name = ref.rsplit(".", 1)[-1]
    if not name.startswith("model_"):
        return None
    candidates = by_flat.get(name[len("model_"):], [])
    return candidates[0] if len(candidates) == 1 else None


def _rows(text: str | None) -> set[tuple]:
    if not text:
        return set()
    return {tuple(sorted((k, v) for k, v in row.items() if k)) for row in csv.DictReader(io.StringIO(text))}


def _access(changes: ChangeSet, path: str, old: str | None, new: str | None,
            by_flat: dict[str, list[str]]) -> None:
    for row in sorted(_rows(old) ^ _rows(new)):
        data = dict(row)
        model = _model_from_ref(data.get("model_id:id", ""), by_flat)
        if model:
            changes.add("blast", model, f"{path}: access rule {data.get('id', '?')}")


def _records(text: str | None) -> dict[str, dict]:
    if not text:
        return {}
    root = ET.fromstring(text.encode())
    out: dict[str, dict] = {}
    for el in root.iter():
        if el.tag not in ("record", "template"):
            continue
        rid = el.get("id") or f"<{el.tag} #{len(out)}>"
        if el.tag == "template":
            kind, fields_ = "ir.ui.view", {"inherit_id": el.get("inherit_id", "")}
        else:
            kind = el.get("model", "")
            fields_ = {f.get("name"): (f.text or "").strip() or f.get("ref") or "" for f in el.findall("field")}
        out[rid] = {"kind": kind, "fields": fields_, "raw": ET.tostring(el)}
    return out


def _xml(changes: ChangeSet, path: str, old: str | None, new: str | None,
         by_flat: dict[str, list[str]]) -> None:
    before, after = _records(old), _records(new)
    for rid in sorted(set(before) | set(after)):
        if rid in before and rid in after and before[rid]["raw"] == after[rid]["raw"]:
            continue
        record = after.get(rid) or before[rid]
        if record["kind"] == "ir.ui.view":
            changes.views.append(f"{path}: {rid}")
            if record["fields"].get("model"):
                changes.add("touched", record["fields"]["model"], f"{path}: view {rid}")
        elif record["kind"] == "ir.rule":
            model = _model_from_ref(record["fields"].get("model_id", ""), by_flat)
            if model:
                changes.add("blast", model, f"{path}: record rule {rid}")
```

- [ ] **Step 5: Run tests**

Run: `uv run pytest tests/test_changes.py tests/test_testspec.py tests/test_runner_odoo.py -q`
Expected: `test_changes.py` 9 passed; `test_testspec.py` still passes. The runner Odoo tests are skipped without the Odoo env vars; with them they still pass, since `changed_modules` behaves the same.

- [ ] **Step 6: Commit**

```bash
git add src/odoo_ci/changes.py src/odoo_ci/testspec.py tests/test_changes.py
git commit -m "Change analysis: the diff as modules, models, views, access rules and assets

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 4: Selector — rules (a)–(e) with reasons and coverage

**Files:**
- Create: `src/odoo_ci/selector.py`
- Test: `tests/test_selector.py`

**Interfaces:**
- Consumes: `ChangeSet` (Task 3); `ModuleIndex`, `TestClass` (Task 2); `ModuleInfo`, `scope.dependents(changed: set[str], candidates, index) -> set[str]` (Phase 1; returns the candidates that are in `changed` or depend on one of them).
- Produces (`odoo_ci.selector`):
  - `VIEW_WIDE_TESTS: dict[str, tuple[str, ...]]`: `"18.0"` and `"19.0"` map to `("/base:TestInvisibleField",)`. That is the post_install standard test that checks every installed view (found in Step 0). 16.0 and 17.0 have none: their `TestAllViews` is tagged `-standard` and runbot never runs it.
  - `Selection(specs: list[str], reasons: dict[str, list[str]], selected_classes: int, total_classes: int)` with `.coverage -> float` and `.to_json() -> dict` (`specs`, `reasons`, `selected_classes`, `total_classes`, `coverage` rounded to 3 decimals).
  - `select_tests(changes, tests: dict[str, ModuleIndex], scope: list[str], roots: list[str], index: dict[str, ModuleInfo], version: str) -> Selection`
- Rules. Only post_install, `standard` classes count; at_install tests of changed modules run in prepare.
  - **(a)** Every changed module in scope, and every client module (`roots`) depending on one, runs whole (`/m`). So do modules newly in scope through an added dependency.
  - **(b)** For a touched model: the classes that mention it, in scope modules that define or extend it.
  - **(c)** For a high-impact change: the classes that mention the model, in every scope module.
  - **(d)** For any view change: `VIEW_WIDE_TESTS[version]`.
  - **(e)** For any asset change: the browser classes (tours, JS suites) of `web`, of the client modules, and of the modules a changed asset imports.
  - A selected whole module absorbs its class specs. Coverage = selected classes / all post_install standard classes in scope.

- [ ] **Step 1: Write the failing tests.** Create `tests/test_selector.py`:

```python
from pathlib import Path

from odoo_ci.changes import ChangeSet
from odoo_ci.index import ModuleIndex, TestClass
from odoo_ci.manifest import ModuleInfo
from odoo_ci.selector import select_tests


def tc(module, klass, models=(), browser=False, post=True, standard=True):
    return TestClass(module, klass, post, standard, browser, tuple(models))


DEPENDS = {"base": (), "web": ("base",), "sale": ("base",), "stock": ("base",),
           "sale_stock": ("sale", "stock"), "psae_a": ("sale",), "psae_b": ("psae_a",),
           "psae_c": ("stock",)}
INDEX = {n: ModuleInfo(n, Path("/x") / n, d, False, True) for n, d in DEPENDS.items()}
TESTS = {
    "base": ModuleIndex("base", ("res.partner",), (tc("base", "TestInvisibleField", ("ir.ui.view",)),
                                                   tc("base", "TestPartner", ("res.partner",)))),
    "web": ModuleIndex("web", (), (tc("web", "WebSuite", browser=True), tc("web", "TestRoutes"))),
    "sale": ModuleIndex("sale", ("sale.order",), (tc("sale", "TestSale", ("sale.order",)),
                                                  tc("sale", "TestOther", ("product.product",)),
                                                  tc("sale", "TestSaleAt", ("sale.order",), post=False))),
    "stock": ModuleIndex("stock", ("stock.picking",), (tc("stock", "TestPicking", ("stock.picking", "sale.order")),)),
    "sale_stock": ModuleIndex("sale_stock", ("sale.order", "stock.picking"),
                              (tc("sale_stock", "TestSaleStock", ("sale.order",)),
                               tc("sale_stock", "TestTour", browser=True))),
    "psae_a": ModuleIndex("psae_a", ("sale.order",), (tc("psae_a", "TestA", ("sale.order",)),)),
    "psae_b": ModuleIndex("psae_b", (), (tc("psae_b", "TestB"),)),
    "psae_c": ModuleIndex("psae_c", ("stock.picking",), (tc("psae_c", "TestC", browser=True),)),
}
SCOPE = sorted(INDEX)
ROOTS = ["psae_a", "psae_b", "psae_c"]


def select(changes, version="18.0"):
    return select_tests(changes, TESTS, SCOPE, ROOTS, INDEX, version)


def test_changed_modules_and_client_dependents_run_whole():
    sel = select(ChangeSet(modules=["psae_a"]))
    assert sel.specs == ["/psae_a", "/psae_b"]
    assert sel.reasons == {"/psae_a": ["changed in this branch"],
                           "/psae_b": ["client module depending on a changed module"]}


def test_touched_model_selects_classes_using_it_in_modules_extending_it():
    sel = select(ChangeSet(modules=["psae_a"], touched={"sale.order": ["psae_a/models/sale.py: class SaleOrder"]}))
    # stock.TestPicking uses sale.order but stock does not extend it; TestSaleAt is at_install
    assert sel.specs == ["/psae_a", "/psae_b", "/sale:TestSale", "/sale_stock:TestSaleStock"]
    assert sel.reasons["/sale:TestSale"] == ["uses sale.order, changed in psae_a/models/sale.py: class SaleOrder"]


def test_high_impact_change_selects_every_class_using_the_model():
    sel = select(ChangeSet(modules=["psae_a"],
                           blast={"sale.order": ["psae_a/models/sale.py: write() override in SaleOrder"]}))
    assert sel.specs == ["/psae_a", "/psae_b", "/sale:TestSale", "/sale_stock:TestSaleStock", "/stock:TestPicking"]
    assert sel.reasons["/stock:TestPicking"] == [
        "uses sale.order; high-impact change: psae_a/models/sale.py: write() override in SaleOrder"]


def test_view_change_selects_the_view_wide_tests_on_versions_that_have_them():
    changes = ChangeSet(modules=["psae_a"], views=["psae_a/views/sale.xml: view_order_form_x"])
    assert "/base:TestInvisibleField" in select(changes).specs
    assert select(changes, version="17.0").specs == ["/psae_a", "/psae_b"]


def test_asset_change_selects_js_suites_client_tours_and_patched_modules_tours():
    changes = ChangeSet(modules=["psae_c"], assets=["psae_c/static/src/x.js"],
                        patched={"sale_stock": ["psae_c/static/src/x.js imports @sale_stock"]})
    sel = select(changes)
    assert sel.specs == ["/psae_c", "/sale_stock:TestTour", "/web:WebSuite"]
    assert sel.reasons["/web:WebSuite"] == ["browser test; assets changed: psae_c/static/src/x.js"]


def test_new_dependency_runs_whole_and_absorbs_class_specs_with_coverage():
    sel = select(ChangeSet(modules=["psae_a"], added_deps={"sale": ["psae_a/__manifest__.py now depends on sale"]},
                           touched={"sale.order": ["psae_a/models/sale.py: class SaleOrder"]}))
    assert sel.specs == ["/psae_a", "/psae_b", "/sale", "/sale_stock:TestSaleStock"]
    assert sel.reasons["/sale"] == ["newly in scope: psae_a/__manifest__.py now depends on sale"]
    # post_install standard classes in scope: base 2, web 2, sale 2, stock 1, sale_stock 2, psae_* 3 = 12
    assert (sel.selected_classes, sel.total_classes) == (5, 12)
    assert sel.to_json()["coverage"] == 0.417


def test_nothing_changed_selects_nothing():
    sel = select(ChangeSet())
    assert sel.specs == [] and sel.coverage == 0.0
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_selector.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'odoo_ci.selector'`.

- [ ] **Step 3: Implement `src/odoo_ci/selector.py`**

```python
"""Which tests a change can affect: the static rules of spec §5, with a reason per test."""
from __future__ import annotations

from dataclasses import dataclass

from .changes import ChangeSet
from .index import ModuleIndex, TestClass
from .manifest import ModuleInfo
from .scope import dependents

# post_install standard tests that check every installed view (rule d), per Odoo version.
VIEW_WIDE_TESTS: dict[str, tuple[str, ...]] = {
    "18.0": ("/base:TestInvisibleField",),
    "19.0": ("/base:TestInvisibleField",),
}
JS_SUITES_MODULE = "web"  # its browser tests run every installed module's JS unit tests


@dataclass
class Selection:
    specs: list[str]
    reasons: dict[str, list[str]]
    selected_classes: int
    total_classes: int

    @property
    def coverage(self) -> float:
        return self.selected_classes / self.total_classes if self.total_classes else 0.0

    def to_json(self) -> dict:
        return {"specs": self.specs, "reasons": self.reasons, "selected_classes": self.selected_classes,
                "total_classes": self.total_classes, "coverage": round(self.coverage, 3)}


def select_tests(changes: ChangeSet, tests: dict[str, ModuleIndex], scope: list[str],
                 roots: list[str], index: dict[str, ModuleInfo], version: str) -> Selection:
    in_scope = set(scope)
    reasons: dict[str, list[str]] = {}

    def add(spec: str, reason: str) -> None:
        bucket = reasons.setdefault(spec, [])
        if reason not in bucket:
            bucket.append(reason)

    def classes(module: str) -> list[TestClass]:
        entry = tests.get(module)
        return [t for t in (entry.tests if entry else ()) if t.post_install and t.standard]

    # (a) changed modules, client modules depending on them, modules newly in scope
    changed = set(changes.modules) & in_scope
    for module in sorted(changed):
        add(f"/{module}", "changed in this branch")
    for module in sorted((dependents(changed, roots, index) & in_scope) - changed):
        add(f"/{module}", "client module depending on a changed module")
    for module, why in sorted(changes.added_deps.items()):
        if module in in_scope:
            add(f"/{module}", f"newly in scope: {why[0]}")
    whole = {spec[1:] for spec in reasons}
    others = sorted(in_scope - whole)

    # (b) touched models: classes using them, in modules that define or extend them
    for model, why in sorted(changes.touched.items()):
        for module in others:
            if module in tests and model in tests[module].models:
                for test in classes(module):
                    if model in test.models:
                        add(f"/{module}:{test.klass}", f"uses {model}, changed in {why[0]}")

    # (c) high-impact changes: every class in the scope using the model
    for model, why in sorted(changes.blast.items()):
        for module in others:
            for test in classes(module):
                if model in test.models:
                    add(f"/{module}:{test.klass}", f"uses {model}; high-impact change: {why[0]}")

    # (d) views: the tests that check every installed view
    if changes.views:
        more = f" (+{len(changes.views) - 1} more)" if len(changes.views) > 1 else ""
        for spec in VIEW_WIDE_TESTS.get(version, ()):
            if spec.split(":")[0][1:] in in_scope:
                add(spec, f"checks every view; changed: {changes.views[0]}{more}")

    # (e) assets: browser tests of web (JS suites), the client modules and patched modules
    if changes.assets:
        targets = ({JS_SUITES_MODULE} | set(roots) | set(changes.patched)) & set(others)
        for module in sorted(targets):
            for test in classes(module):
                if test.browser:
                    add(f"/{module}:{test.klass}", f"browser test; assets changed: {changes.assets[0]}")

    specs = sorted(s for s in reasons if ":" not in s or s.split(":")[0][1:] not in whole)
    total = sum(len(classes(m)) for m in in_scope)
    selected = sum(len(classes(s[1:])) if ":" not in s else 1 for s in specs)
    return Selection(specs, {s: reasons[s] for s in specs}, selected, total)
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_selector.py -q`
Expected: 7 passed.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/selector.py tests/test_selector.py
git commit -m "Selector: rules (a)-(e) with a reason per selected test

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 5: Fast mode becomes the default, with `odoo-ci explain`

**Files:**
- Modify: `src/odoo_ci/config.py` (`Config.fast_threshold`)
- Modify: `src/odoo_ci/runner.py` (mode `fast`, `Runner._select`)
- Modify: `src/odoo_ci/daemon/app.py` (`RunCreate.mode` default `"fast"`)
- Modify: `src/odoo_ci/cli.py` (`run` defaults to fast; new `explain`)
- Test: `tests/test_config.py`, `tests/test_cli.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: `load_index`, `index_cache_dir` (Task 2); `analyse_changes` (Task 3); `select_tests`, `Selection` (Task 4); `Store.update_run(selection=…)` (Task 1); `gitutil.changed_paths`; `Snapshot.shas()`.
- Produces:
  - `Config.fast_threshold: float = 0.6`, read from `[general] fast_threshold`.
  - `runner.MODES = ("fast", "full", "changed", "module", "tags", "failed")`, with `fast` the API and CLI default.
  - A fast run stores `selection` on the run (`Selection.to_json()`) and adds warnings: one per change-analysis note; one when nothing changed; one when coverage exceeds `fast_threshold`, naming `odoo-ci run --full`.
  - CLI `odoo-ci explain RUN [--json]` prints `{"run_id", "mode", "tags_spec", "selection"}`.

- [ ] **Step 1: Write the failing tests.**

Append to `tests/test_config.py`:

```python
def test_fast_threshold_default_and_override(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    assert load_config(path).fast_threshold == 0.6
    path.write_text("[general]\nfast_threshold = 0.4\n" + MINIMAL)
    assert load_config(path).fast_threshold == 0.4
```

In `tests/test_cli.py`, replace `test_run_defaults_to_changed_mode_and_returns_the_run_id` with:

```python
def test_run_defaults_to_fast_mode_and_returns_the_run_id(fake, tmp_path):
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"run_id": 7}
    _, _, kwargs = fake.calls[0]
    assert kwargs["json"] == {"repo": str(tmp_path.resolve()), "mode": "fast", "modules": [],
                              "tags": None, "from_run": None}
    assert runner.invoke(cli.app, ["run", "--fast", "--full"]).exit_code == 2  # still one mode only
```

and append:

```python
SELECTION = {"specs": ["/psae_a", "/sale:TestSale"],
             "reasons": {"/psae_a": ["changed in this branch"],
                         "/sale:TestSale": ["uses sale.order, changed in psae_a/models/sale.py: class SaleOrder"]},
             "selected_classes": 2, "total_classes": 40, "coverage": 0.05}


def test_explain_prints_each_spec_with_its_reasons(monkeypatch):
    run = run_obj(mode="fast", selection=SELECTION, tags_spec="/psae_a,/sale:TestSale")
    monkeypatch.setattr(cli, "_client", lambda: FakeClient({("GET", "/runs/7"): run}))

    result = runner.invoke(cli.app, ["explain", "7"])

    assert result.exit_code == 0, result.output
    assert "2/40 test classes (5%)" in result.output
    assert "/sale:TestSale" in result.output and "uses sale.order" in result.output
    as_json = json.loads(runner.invoke(cli.app, ["explain", "7", "--json"]).stdout)
    assert as_json == {"run_id": 7, "mode": "fast", "tags_spec": "/psae_a,/sale:TestSale",
                       "selection": SELECTION}


def test_explain_on_a_run_without_selection(monkeypatch):
    run = run_obj(mode="full", selection=None, tags_spec="/a,/b")
    monkeypatch.setattr(cli, "_client", lambda: FakeClient({("GET", "/runs/7"): run}))
    result = runner.invoke(cli.app, ["explain", "7"])
    assert result.exit_code == 0 and "full run" in result.output and "/a,/b" in result.output
```

Append to `tests/test_runner_odoo.py` (add `import dataclasses` at the top):

```python
def test_fast_run_selects_the_change_explains_it_and_warns(stack):
    test_file = stack.repo / "odooci_fixture_two" / "tests" / "test_two.py"
    broken = stack.repo / "odooci_fixture_two" / "broken.py"  # not imported by the module
    original, original_cfg = test_file.read_text(), stack.runner.cfg
    test_file.write_text(original + "\n# touched for a fast run\n")
    broken.write_text("def oops(:\n")
    stack.runner.cfg = dataclasses.replace(original_cfg, fast_threshold=0.0)
    try:
        run = start(stack, "fast")
    finally:
        stack.runner.cfg = original_cfg
        test_file.write_text(original)
        broken.unlink()

    assert run["status"] == "passed", run["error"]
    assert run["tags_spec"] == "/odooci_fixture_two"
    assert run["selection"]["reasons"] == {"/odooci_fixture_two": ["changed in this branch"]}
    assert run["selection"]["total_classes"] > 1  # base's post_install classes are indexed too
    assert any("cannot parse odooci_fixture_two/broken.py" in w for w in run["warnings"])
    assert any("odoo-ci run --full" in w for w in run["warnings"])
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_config.py tests/test_cli.py -q`
Expected: FAIL. `test_fast_threshold…` fails with `AttributeError: 'Config' object has no attribute 'fast_threshold'`, `test_run_defaults_to_fast…` with `'changed' != 'fast'`, and the explain tests because no such command exists.

Run: `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 uv run pytest tests/test_runner_odoo.py -q -k fast_run`
Expected: FAIL. The run ends `error` with `unknown mode 'fast'`.

- [ ] **Step 3: Config.** In `src/odoo_ci/config.py`, add as the last field of `Config`:

```python
    fast_threshold: float = 0.6  # warn when a fast run selects more than this share of test classes
```

and in `load_config`'s `Config(...)` call, after `versions=versions,`:

```python
        fast_threshold=float(general.get("fast_threshold", 0.6)),
```

- [ ] **Step 4: Runner.** In `src/odoo_ci/runner.py`:

Add imports:

```python
from .changes import analyse_changes
from .index import index_cache_dir, load_index
from .selector import select_tests
```

change the `resolve_project` and `SourceManager` imports to:

```python
from .project import Project, resolve_project
from .sources import Snapshot, SourceManager
```

set `MODES = ("fast", "full", "changed", "module", "tags", "failed")`, and in `_execute` replace

```python
        specs = self._specs(run_id, mode, args, available=available, roots=roots,
                            changed=changed, index=index)
```

with

```python
        if mode == "fast":
            specs = self._select(run_id, project, snapshot, root, base, scope, roots, index, available)
        else:
            specs = self._specs(run_id, mode, args, available=available, roots=roots,
                                changed=changed, index=index)
```

Add the method after `_specs`:

```python
    def _select(self, run_id: int, project: Project, snapshot: Snapshot, tree: Path, base: str,
                scope: list[str], roots: list[str], index: dict[str, ModuleInfo],
                available: set[str]) -> list[str]:
        """Fast mode: the tests the change can affect (spec §5), each with its reasons."""
        modules = {m: index[m] for m in scope if m in index}
        tests = load_index(modules, index_cache_dir(self.cfg.data_dir, project.version, snapshot.shas()),
                           cacheable=lambda info: not info.path.is_relative_to(tree))
        known = {model for entry in tests.values() for model in entry.models}
        changes = analyse_changes(tree, base, changed_paths(tree, base), index, known)
        selection = select_tests(changes, tests, scope, roots, index, project.version)
        self.store.update_run(run_id, selection=selection.to_json())
        for note in changes.notes:
            self.store.add_warning(run_id, note)
        if not selection.specs:
            self.store.add_warning(run_id, "no module changed compared to the base branch; nothing to run")
        elif selection.coverage > self.cfg.fast_threshold:
            self.store.add_warning(
                run_id, f"the selection covers {selection.coverage:.0%} of the scope's test classes: "
                        "`odoo-ci run --full` takes about as long and matches runbot exactly")
        return [s for s in selection.specs if s.lstrip("/").split(":")[0] in available]
```

- [ ] **Step 5: API default.** In `src/odoo_ci/daemon/app.py`, `RunCreate.mode: str = "fast"`.

- [ ] **Step 6: CLI.** In `src/odoo_ci/cli.py`, in `run`:
  - change the docstring to `"""Queue a test run. Default: the tests your change can affect (fast; see `odoo-ci explain`)."""`
  - add the option `fast: bool = typer.Option(False, "--fast", help="Only the tests the change can affect (the default)."),` before `full`, add `("fast", fast),` at the start of the `chosen` list, and change `mode = chosen[0] if chosen else "changed"` to `mode = chosen[0] if chosen else "fast"`.

  Then add after `failure`:

```python
@app.command()
def explain(run_id: int, as_json: bool = _json_option()):
    """Why each test of a fast run was selected."""
    run = _call(_get_client(), "GET", f"/runs/{run_id}")
    data = {"run_id": run_id, "mode": run["mode"], "tags_spec": run.get("tags_spec"),
            "selection": run.get("selection")}

    def human(d: dict) -> None:
        selection = d["selection"]
        if not selection:
            typer.echo(f"run {run_id} is a {d['mode']} run: no selection; it ran {d['tags_spec'] or 'nothing yet'}")
            return
        typer.echo(f"run {run_id}: {len(selection['specs'])} specs, {selection['selected_classes']}/"
                   f"{selection['total_classes']} test classes ({selection['coverage']:.0%})")
        for spec in selection["specs"]:
            typer.echo(f"  {spec}")
            for reason in selection["reasons"].get(spec, []):
                typer.echo(f"      ← {reason}")

    _emit(data, as_json, human)
```

- [ ] **Step 7: Run tests**

Run: `uv run pytest -q`
Expected: all pass (Odoo tests skipped).

Run: `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 uv run pytest tests/test_runner_odoo.py -q`
Expected: all pass. The first fast run indexes `base` and the fixtures (a few seconds).

- [ ] **Step 8: Commit**

```bash
git add src/odoo_ci/config.py src/odoo_ci/runner.py src/odoo_ci/daemon/app.py src/odoo_ci/cli.py \
        tests/test_config.py tests/test_cli.py tests/test_runner_odoo.py
git commit -m "Fast mode by default: select the tests a change can affect, explain why

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 6: Baseline runs of the base branch, and `basecheck`

**Files:**
- Modify: `src/odoo_ci/runner.py` (modes `baseline` and `basecheck`: test the base-branch export, not the working tree)
- Modify: `src/odoo_ci/daemon/app.py` (`GET /baseline`; `basecheck` needs `from_run`)
- Modify: `src/odoo_ci/cli.py` (`odoo-ci baseline status|run`)
- Test: `tests/test_runner_odoo.py`, `tests/test_daemon.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `SourceManager.export_client_tree(project, sha) -> (Path, warnings)`, `merge_base`, `specs_for_failures` (Phase 1); `Store.find_baseline`, `Store.pending_baseline` (Task 1).
- Produces:
  - `runner.MODES = ("fast", "full", "changed", "module", "tags", "failed", "baseline", "basecheck")`, `runner.ON_BASE_MODES = ("baseline", "basecheck")`.
  - A `baseline` run is a full run (workers + at_install part) of the export at `base_sha`. Its `head_sha == base_sha` and `dirty == 0`.
  - A `basecheck` run reruns exactly the failing tests of `args["from_run"]` on that export, with the at_install tests not filtered out.
  - `GET /baseline?repo=PATH` → `{"project", "base_ref", "base_sha", "snapshot", "baseline": run|null, "pending": run|null}` for the current snapshot and merge base.
  - CLI `odoo-ci baseline status [--repo] [--json]` and `odoo-ci baseline run [--repo] [--wait] [--timeout] [--json]`.

- [ ] **Step 1: Write the failing tests.**

Append to `tests/test_runner_odoo.py`:

```python
def test_baseline_runs_the_base_branch_not_the_working_tree(stack):
    test_file = stack.repo / "odooci_fixture" / "tests" / "test_fixture.py"
    original = test_file.read_text()
    test_file.write_text(original.replace('self.assertEqual(1, 2, "deliberate failure")', "pass"))
    try:
        run = start(stack, "baseline")
    finally:
        test_file.write_text(original)

    assert run["head_sha"] == run["base_sha"] and run["dirty"] == 0
    assert outcomes(stack, run["id"])[("TestFixtureOutcomes", "test_fail")] == "fail"  # base still fails
    assert len(at_install_results(stack, run["id"])) == 1  # a full run: the at_install part ran
    assert stack.store.find_baseline(run["project_id"], run["snapshot"], run["base_sha"])["id"] == run["id"]


def test_basecheck_reruns_failures_on_the_base_branch(stack):
    pid = stack.store.upsert_project(stack.repo, stack.repo.name, stack.version)
    source = stack.store.create_run(pid, "fast", {})
    for method in ("test_fail", "test_pass"):
        stack.store.add_result(source, {
            "test_id": f"odoo.addons.odooci_fixture.tests.test_fixture.TestFixtureOutcomes.{method}",
            "module": "odooci_fixture", "klass": "TestFixtureOutcomes", "method": method, "status": "fail"})

    run = start(stack, "basecheck", from_run=source)

    assert outcomes(stack, run["id"]) == {("TestFixtureOutcomes", "test_fail"): "fail",
                                          ("TestFixtureOutcomes", "test_pass"): "pass"}
```

In `tests/test_daemon.py`, give `FakeSources` a snapshot and append the tests:

```python
class FakeSources:
    def status(self):
        return {"18.0": {"odoo": {"path": "/o", "branch": "origin/18.0", "sha": "abc"}}}

    def fetch_all(self):
        return {"18.0/odoo": "ok"}

    def current(self, version):
        return SimpleNamespace(shas=lambda: {"odoo": "abc"})
```

```python
def test_baseline_status_reports_the_current_key(api):
    run_id = create(api, mode="baseline").json()["run_id"]
    wait_for(api, run_id, {"failed"})
    body = api.http.get("/baseline", params={"repo": str(api.repo)}).json()
    assert body["project"] == "psae-acme" and body["snapshot"] == {"odoo": "abc"}
    assert body["base_ref"] == "origin/staging" and len(body["base_sha"]) == 40
    assert body["pending"] is None
    assert body["baseline"] is None  # the fake runner does not record snapshot/base on the run


def test_basecheck_needs_a_source_run(api):
    assert create(api, mode="basecheck").status_code == 400
```

Append to `tests/test_cli.py`:

```python
def test_baseline_run_and_status(monkeypatch, tmp_path):
    status = {"project": "psae-acme", "base_ref": "origin/staging", "base_sha": "a" * 40,
              "snapshot": {"odoo": "abc"}, "baseline": run_obj(id=3, mode="baseline", status="failed",
                                                               counts={"pass": 5, "fail": 2}),
              "pending": None}
    client = FakeClient({("POST", "/runs"): {"run_id": 9}, ("GET", "/baseline"): status})
    monkeypatch.setattr(cli, "_client", lambda: client)

    result = runner.invoke(cli.app, ["baseline", "run", "--repo", str(tmp_path), "--json"])
    assert json.loads(result.stdout) == {"run_id": 9}
    assert client.calls[0][2]["json"]["mode"] == "baseline"

    result = runner.invoke(cli.app, ["baseline", "status", "--repo", str(tmp_path)])
    assert result.exit_code == 0
    assert "baseline: run 3 failed, 2 failing tests" in result.output
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_daemon.py tests/test_cli.py -q`
Expected: FAIL. `create(api, mode="baseline")` returns 400 (unknown mode), `/baseline` returns 404, and `odoo-ci baseline` is not a command.

Run: `ODOOCI_TEST_ODOO=… ODOOCI_TEST_VENV=… uv run pytest tests/test_runner_odoo.py -q -k "baseline or basecheck"`
Expected: FAIL, because the runs end `error` (unknown mode).

- [ ] **Step 3: Runner.** In `src/odoo_ci/runner.py`:

```python
MODES = ("fast", "full", "changed", "module", "tags", "failed", "baseline", "basecheck")
ON_BASE_MODES = ("baseline", "basecheck")   # test the base-branch export, not the working tree
FULL_MODES = ("full", "baseline")           # all modules + the at_install part
EXACT_MODES = ("tags", "failed", "basecheck")  # exact specs: never filter out at_install tests
```

At the top of `_execute`, replace the `update_run(... head_sha=…, dirty=…)` call with:

```python
        on_base = mode in ON_BASE_MODES
        self.store.update_run(run_id, head_sha=base if on_base else rev_parse(root, "HEAD"), base_sha=base,
                              dirty=0 if on_base else int(is_dirty(root)), phase="sources")
```

After `base_tree` is exported, introduce the tree under test and use it in place of `root` for the head environment, the roots and the submodule check:

```python
        tree = base_tree if on_base else root
        exclude = self.cfg.versions[project.version].exclude_tests
        env = build_odoo_env(self.cfg, project, snapshot, tree)
        index = scan_addons(env.scan_dirs())
        roots = client_modules(tree, settings.modules, settings.exclude_modules)
        if not settings.submodules:
            found = submodule_only_deps(roots, tree, index)
```

(the `raise ScopeError(...)` block under it is unchanged). Then:

```python
        changed = [] if on_base else changed_modules(changed_paths(root, base), root, index)
```

In `_specs`, before `raise RunError(f"unknown mode {mode!r}")`:

```python
        if mode == "baseline":
            return specs_for_modules(sorted(available))
        if mode == "basecheck":
            specs, warnings = specs_for_failures(self.store.results(args["from_run"], ["fail", "error"]))
            for warning in warnings:
                self.store.add_warning(run_id, warning)
            return specs
```

In the `_prepare` call use `at_install_tests=mode not in FULL_MODES`, and in the `_run_tests` call use

```python
                               exclude=exclude, tags_mode=mode in EXACT_MODES,
                               at_install_roots=roots if mode in FULL_MODES else None)
```

- [ ] **Step 4: API.** In `src/odoo_ci/daemon/app.py`, add `from ..gitutil import merge_base, repo_root`. In `create_run`, change the `failed` check to cover `basecheck`:

```python
        if body.mode in ("failed", "basecheck") and (body.from_run is None
                                                     or store.get_run(body.from_run) is None):
            raise HTTPException(400, f"mode '{body.mode}' needs an existing from_run")
```

and add the route after `rerun_failed`:

```python
    @app.get("/baseline")
    def baseline_status(repo: str):
        project = resolve_project(Path(repo), cfg)
        project_id = store.upsert_project(project.root, project.name, project.version)
        base = merge_base(project.root, "HEAD", project.base_ref)
        snapshot = sources.current(project.version).shas()
        return {"project": project.name, "base_ref": project.base_ref, "base_sha": base,
                "snapshot": snapshot, "baseline": store.find_baseline(project_id, snapshot, base),
                "pending": store.pending_baseline(project_id)}
```

- [ ] **Step 5: CLI.** In `src/odoo_ci/cli.py`, register a sub-app next to the others:

```python
baseline_app = typer.Typer(no_args_is_help=True,
                           help="Full runs of the base branch; failures that also fail there are 'baseline'.")
app.add_typer(baseline_app, name="baseline")
```

and add the commands:

```python
@baseline_app.command("status")
def baseline_status(repo: Path = typer.Option(Path("."), "--repo"), as_json: bool = _json_option()):
    """The baseline for the current sources and base commit, and any pending one."""
    data = _call(_get_client(), "GET", "/baseline", params={"repo": str(repo.resolve())})

    def human(d: dict) -> None:
        typer.echo(f"{d['project']}: base {d['base_ref']} @ {d['base_sha'][:12]}")
        baseline, pending = d["baseline"], d["pending"]
        if baseline:
            failing = baseline["counts"].get("fail", 0) + baseline["counts"].get("error", 0)
            typer.echo(f"  baseline: run {baseline['id']} {baseline['status']}, {failing} failing tests")
        else:
            typer.echo("  baseline: none for the current sources yet")
        if pending:
            typer.echo(f"  pending: run {pending['id']} {pending['status']}")

    _emit(data, as_json, human)


@baseline_app.command("run")
def baseline_run(
    repo: Path = typer.Option(Path("."), "--repo"),
    wait: bool = typer.Option(False, "--wait"),
    timeout: int = typer.Option(14400, "--timeout"),
    as_json: bool = _json_option(),
):
    """Queue a full run of the base branch (it runs after interactive runs)."""
    client = _get_client()
    body = {"repo": str(repo.resolve()), "mode": "baseline", "modules": [], "tags": None, "from_run": None}
    run_id = _call(client, "POST", "/runs", json=body)["run_id"]
    if wait:
        _wait_and_report(client, run_id, timeout, as_json)
    _emit({"run_id": run_id}, as_json, lambda d: typer.echo(f"baseline run {run_id} queued"))
```

- [ ] **Step 6: Run tests**

Run: `uv run pytest -q`
Expected: all pass.

Run: `ODOOCI_TEST_ODOO=… ODOOCI_TEST_VENV=… uv run pytest tests/test_runner_odoo.py -q`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add src/odoo_ci/runner.py src/odoo_ci/daemon/app.py src/odoo_ci/cli.py \
        tests/test_runner_odoo.py tests/test_daemon.py tests/test_cli.py
git commit -m "Baseline and basecheck runs of the base branch

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 7: Scheduler — labels after every run, background baselines, preemption

**Files:**
- Create: `src/odoo_ci/daemon/scheduler.py`
- Modify: `src/odoo_ci/daemon/executor.py` (`on_finished` hook, preemption of background runs)
- Modify: `src/odoo_ci/daemon/fetcher.py` (ensure a baseline after the daily fetch)
- Modify: `src/odoo_ci/daemon/__main__.py` (wiring)
- Modify: `src/odoo_ci/config.py` (`Config.background_baselines`)
- Test: `tests/test_scheduler.py` (new), `tests/test_daemon.py`, `tests/test_config.py`

**Interfaces:**
- Consumes: `Store.find_baseline`, `pending_baseline`, `failing_keys`, `set_labels`, `results(…, label=)`, `runs_awaiting_labels`, `has_queued_interactive`, `BACKGROUND_MODES` (Task 1); modes `baseline`/`basecheck` (Task 6).
- Produces:
  - `Config.background_baselines: bool = True` (`[general] background_baselines`).
  - `scheduler.label_against(store, run_id, base_keys: set[tuple]) -> None`: every unlabelled fail/error result of the run becomes `baseline` if its `(test_id, klass, method)` is in `base_keys`, else `new`.
  - `Scheduler(cfg, store, sources, wake: Callable[[], None] = lambda: None)` with:
    - `after_run(run_id: int) -> None`. A finished `baseline` labels the runs waiting for it. A finished `basecheck` labels its source run (or warns on it if the check errored). Any other finished run is labelled against its baseline if one exists; if not and it has failures, a `basecheck` is queued; either way `ensure_baseline` runs.
    - `ensure_baseline(project_id, root: str, snapshot: dict, base_sha) -> int | None` queues a `baseline` run unless background baselines are off, one already exists for the key, or one is pending for the project. Returns the new run id.
  - `Executor(store, runner, on_finished: Callable[[int], None] | None = None)`. `wake()` preempts a running background run when an interactive run is queued: the background run ends `cancelled`, gets the warning `"preempted by an interactive run; requeued as run N"`, and run N repeats it. `on_finished(run_id)` is called after every run that was not preempted.
  - `Fetcher(cfg, store, sources, check_every=900, scheduler=None)`: after fetching a project's base branch it calls `scheduler.ensure_baseline(...)` with the project's current key.

- [ ] **Step 1: Write the failing tests.**

Append to `tests/test_config.py`:

```python
def test_background_baselines_default_on_and_can_be_turned_off(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    assert load_config(path).background_baselines is True
    path.write_text("[general]\nbackground_baselines = false\n" + MINIMAL)
    assert load_config(path).background_baselines is False
```

Create `tests/test_scheduler.py`:

```python
import time

import pytest

from odoo_ci.daemon.scheduler import Scheduler
from odoo_ci.store import Store
from tests.helpers import make_config

SNAP = {"odoo": "o1", "enterprise": "e1"}


@pytest.fixture
def env(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    woken = []
    scheduler = Scheduler(make_config(tmp_path / "data"), store, sources=None, wake=lambda: woken.append(1))
    return store, pid, scheduler, woken


def finished(store, pid, mode, fails=(), status="failed", snapshot=SNAP, base="b1", from_run=None):
    run_id = store.create_run(pid, mode, {"repo": "/repo", "mode": mode, "modules": [], "tags": None,
                                          "from_run": from_run})
    for name in fails:
        store.add_result(run_id, {"test_id": f"odoo.addons.m.tests.t.C.{name}", "module": "m",
                                  "klass": "C", "method": name, "status": "fail"})
    store.update_run(run_id, status=status, snapshot=snapshot, base_sha=base, finished_at=time.time())
    return run_id


def labels(store, run_id):
    return {r["method"]: r["label"] for r in store.results(run_id, ["fail", "error"])}


def queued(store, pid):
    return [(r["mode"], r["args"]["from_run"]) for r in reversed(store.list_runs())
            if r["status"] == "queued" and r["project_id"] == pid]


def test_failures_are_labelled_against_the_matching_baseline(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", fails=["test_a", "test_b"])
    run = finished(store, pid, "fast", fails=["test_b", "test_c"])

    scheduler.after_run(run)

    assert labels(store, run) == {"test_b": "baseline", "test_c": "new"}
    assert queued(store, pid) == []


def test_without_a_baseline_a_basecheck_and_one_background_baseline_are_queued(env):
    store, pid, scheduler, woken = env
    run = finished(store, pid, "fast", fails=["test_a"])
    scheduler.after_run(run)
    other = finished(store, pid, "full", fails=["test_b"])
    scheduler.after_run(other)

    assert queued(store, pid) == [("basecheck", run), ("baseline", None), ("basecheck", other)]
    assert woken


def test_a_passing_run_queues_no_basecheck(env):
    store, pid, scheduler, _ = env
    scheduler.after_run(finished(store, pid, "fast", status="passed"))
    assert queued(store, pid) == [("baseline", None)]


def test_basecheck_labels_its_source_run(env):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_a", "test_b"])
    check = finished(store, pid, "basecheck", fails=["test_a"], from_run=source)

    scheduler.after_run(check)

    assert labels(store, source) == {"test_a": "baseline", "test_b": "new"}


def test_errored_basecheck_leaves_labels_empty_with_a_warning(env):
    store, pid, scheduler, _ = env
    source = finished(store, pid, "fast", fails=["test_a"])
    check = finished(store, pid, "basecheck", status="error", from_run=source)

    scheduler.after_run(check)

    assert labels(store, source) == {"test_a": None}
    assert "could not check the failures on the base branch" in store.get_run(source)["warnings"][0]


def test_a_finished_baseline_labels_the_runs_waiting_for_it(env):
    store, pid, scheduler, _ = env
    waiting = finished(store, pid, "fast", fails=["test_a", "test_b"])
    baseline = finished(store, pid, "baseline", fails=["test_a"])

    scheduler.after_run(baseline)

    assert labels(store, waiting) == {"test_a": "baseline", "test_b": "new"}


def test_a_baseline_for_other_sources_never_labels(env):
    store, pid, scheduler, _ = env
    finished(store, pid, "baseline", fails=["test_a"], snapshot={"odoo": "o2", "enterprise": "e1"})
    run = finished(store, pid, "fast", fails=["test_a"])

    scheduler.after_run(run)

    assert labels(store, run) == {"test_a": None}
    assert ("basecheck", run) in queued(store, pid)


def test_background_baselines_can_be_turned_off(env, tmp_path):
    store, pid, _, _ = env
    scheduler = Scheduler(make_config(tmp_path / "data", background_baselines=False), store, sources=None)
    scheduler.after_run(finished(store, pid, "fast", status="passed"))
    assert queued(store, pid) == []
```

Append to `tests/test_daemon.py`:

```python
def test_interactive_run_preempts_a_background_baseline(api):
    api.runner.block = True
    baseline = create(api, mode="baseline").json()["run_id"]
    assert api.runner.started.wait(5)
    api.runner.block = False

    interactive = create(api, mode="full").json()["run_id"]

    wait_for(api, interactive, {"failed"})
    run = api.http.get(f"/runs/{baseline}").json()
    assert run["status"] == "cancelled"
    assert run["warnings"][0].startswith("preempted by an interactive run; requeued as run ")
    requeued = int(run["warnings"][0].rsplit(" ", 1)[1])
    assert api.http.get(f"/runs/{requeued}").json()["mode"] == "baseline"


def test_finished_runs_are_reported_to_the_hook(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path, "p", "18.0")
    seen = []
    executor = Executor(store, FakeRunner(store), on_finished=seen.append)
    executor.start()
    run_id = store.create_run(pid, "full", {})
    executor.wake()
    deadline = time.monotonic() + 5
    while not seen and time.monotonic() < deadline:
        time.sleep(0.05)
    executor.stop()
    assert seen == [run_id]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_scheduler.py tests/test_daemon.py tests/test_config.py -q`
Expected: FAIL. `odoo_ci.daemon.scheduler` does not exist, `Executor` has no `on_finished`, `Config` has no `background_baselines`, and the preemption test times out waiting for the interactive run.

- [ ] **Step 3: Config.** In `src/odoo_ci/config.py`, add as the last field of `Config`:

```python
    background_baselines: bool = True  # queue full runs of the base branch in the background
```

and in `load_config`'s `Config(...)` call:

```python
        background_baselines=bool(general.get("background_baselines", True)),
```

- [ ] **Step 4: Scheduler.** Create `src/odoo_ci/daemon/scheduler.py`:

```python
"""After each run: label its failures against the base branch, and queue the baseline work
(a quick `basecheck` of just the failures, a background full `baseline`) when it is missing."""
from __future__ import annotations

import logging
from collections.abc import Callable

from ..config import Config
from ..store import Store

_logger = logging.getLogger(__name__)
FINISHED = ("passed", "failed", "error")


def label_against(store: Store, run_id: int, base_keys: set[tuple]) -> None:
    store.set_labels({
        r["id"]: "baseline" if (r["test_id"], r["klass"], r["method"]) in base_keys else "new"
        for r in store.results(run_id, ["fail", "error"], label="unlabelled")})


class Scheduler:
    def __init__(self, cfg: Config, store: Store, sources, wake: Callable[[], None] = lambda: None):
        self.cfg = cfg
        self.store = store
        self.sources = sources
        self.wake = wake

    def after_run(self, run_id: int) -> None:
        run = self.store.get_run(run_id)
        if run is None or run["status"] not in FINISHED:
            return
        if run["mode"] == "baseline":
            self._label_waiting(run)
        elif run["mode"] == "basecheck":
            self._label_from_check(run)
        elif run["snapshot"] and run["base_sha"]:
            baseline = self.store.find_baseline(run["project_id"], run["snapshot"], run["base_sha"])
            if baseline is not None:
                label_against(self.store, run_id, self.store.failing_keys(baseline["id"]))
            elif self.store.failing_keys(run_id):
                self._queue(run["project_id"], "basecheck", run["project_root"], from_run=run_id)
            self.ensure_baseline(run["project_id"], run["project_root"], run["snapshot"], run["base_sha"])

    def ensure_baseline(self, project_id: int, root: str, snapshot: dict, base_sha: str) -> int | None:
        if not self.cfg.background_baselines:
            return None
        if self.store.find_baseline(project_id, snapshot, base_sha) or self.store.pending_baseline(project_id):
            return None
        return self._queue(project_id, "baseline", root)

    def _label_waiting(self, baseline: dict) -> None:
        if baseline["status"] == "error" or not baseline["snapshot"]:
            return  # an errored baseline is not a reference: runs keep waiting or use their basecheck
        keys = self.store.failing_keys(baseline["id"])
        for run_id in self.store.runs_awaiting_labels(baseline["project_id"], baseline["snapshot"],
                                                      baseline["base_sha"]):
            label_against(self.store, run_id, keys)

    def _label_from_check(self, check: dict) -> None:
        source = check["args"].get("from_run")
        if source is None:
            return
        if check["status"] == "error":
            self.store.add_warning(source, f"could not check the failures on the base branch (run "
                                           f"{check['id']} ended in error); they stay unlabelled")
            return
        label_against(self.store, source, self.store.failing_keys(check["id"]))

    def _queue(self, project_id: int, mode: str, root: str, from_run: int | None = None) -> int:
        run_id = self.store.create_run(project_id, mode, {"repo": root, "mode": mode, "modules": [],
                                                          "tags": None, "from_run": from_run})
        _logger.info("queued %s run %s for project %s", mode, run_id, project_id)
        self.wake()
        return run_id
```

- [ ] **Step 5: Executor.** Replace `src/odoo_ci/daemon/executor.py`'s `Executor` with:

```python
class Executor:
    def __init__(self, store: Store, runner, on_finished: Callable[[int], None] | None = None):
        self.store = store
        self.runner = runner
        self.on_finished = on_finished
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._current: tuple[int, threading.Event, str] | None = None  # run id, cancel, mode
        self._preempted: set[int] = set()
        self._thread = threading.Thread(target=self._loop, name="odoo-ci-executor", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wake(self) -> None:
        """New work is queued. An interactive run never waits behind a background run."""
        with self._lock:
            current = self._current
            if (current is not None and current[2] in BACKGROUND_MODES
                    and self.store.has_queued_interactive()):
                self._preempted.add(current[0])
                current[1].set()
        self._wake.set()

    def cancel(self, run_id: int) -> bool:
        with self._lock:
            if self._current and self._current[0] == run_id:
                self._current[1].set()
                return True
        run = self.store.get_run(run_id)
        if run and run["status"] == "queued":
            self.store.update_run(run_id, status="cancelled", finished_at=time.time())
            return True
        return False

    def stop(self, timeout: float = 30) -> None:
        self._stopping.set()
        with self._lock:
            if self._current:
                self._current[1].set()
        self._wake.set()
        self._thread.join(timeout)

    def _loop(self) -> None:
        while not self._stopping.is_set():
            run_id = self.store.next_queued()
            if run_id is None:
                self._wake.wait(5)
                self._wake.clear()
                continue
            run = self.store.get_run(run_id)
            cancel = threading.Event()
            with self._lock:
                self._current = (run_id, cancel, run["mode"])
            try:
                self.runner.execute(run_id, cancel)
            except Exception:
                _logger.exception("run %s crashed the executor", run_id)
            finally:
                with self._lock:
                    self._current = None
                    preempted = run_id in self._preempted
                    self._preempted.discard(run_id)
            if preempted and not self._stopping.is_set():
                new_id = self.store.create_run(run["project_id"], run["mode"], run["args"])
                self.store.add_warning(run_id, f"preempted by an interactive run; requeued as run {new_id}")
            elif self.on_finished is not None:
                try:
                    self.on_finished(run_id)
                except Exception:
                    _logger.exception("after-run hook failed for run %s", run_id)
```

and update the imports at the top of the file:

```python
import logging
import threading
import time
from collections.abc import Callable

from ..store import BACKGROUND_MODES, Store
```

- [ ] **Step 6: Fetcher.** In `src/odoo_ci/daemon/fetcher.py`, add `from ..gitutil import fetch, merge_base` (replacing the `fetch` import), give `__init__` a `scheduler=None` parameter stored as `self.scheduler`, and inside the `try:` of the per-project loop, after `results[key] = "ok"`:

```python
                if self.scheduler is not None:
                    base = merge_base(resolved.root, "HEAD", resolved.base_ref)
                    snapshot = self.sources.current(resolved.version).shas()
                    self.scheduler.ensure_baseline(project["id"], str(resolved.root), snapshot, base)
```

- [ ] **Step 7: Wiring.** In `src/odoo_ci/daemon/__main__.py`, add `from .scheduler import Scheduler` and replace the executor/fetcher lines with:

```python
    scheduler = Scheduler(cfg, store, sources)
    executor = Executor(store, runner, on_finished=scheduler.after_run)
    scheduler.wake = executor.wake
    executor.start()
    Fetcher(cfg, store, sources, scheduler=scheduler).start()
```

- [ ] **Step 8: Run tests**

Run: `uv run pytest -q`
Expected: all pass (`test_scheduler.py`: 8).

- [ ] **Step 9: Commit**

```bash
git add src/odoo_ci/daemon src/odoo_ci/config.py tests/test_scheduler.py tests/test_daemon.py tests/test_config.py
git commit -m "Scheduler: label failures new/baseline, queue basecheck and background baselines

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 8: Labels in the API and CLI; docs, skill and spec

**Files:**
- Modify: `src/odoo_ci/daemon/app.py` (`GET /runs/{id}/results?label=`)
- Modify: `src/odoo_ci/cli.py` (`failures --label`, label column, failures by label in the run summary)
- Modify: `docs/cli-json.md`, `skill/odoo-ci/SKILL.md`, `README.md`, `docs/backlog.md`, `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`
- Test: `tests/test_daemon.py`, `tests/test_cli.py`, `tests/test_docs.py`

**Interfaces:**
- Consumes: `Store.results(…, label=)` and the run's `labels` counts (Task 1); `selection` (Task 5); `/baseline` (Task 6).
- Produces:
  - `GET /runs/{id}/results?status=…&label=new|baseline|unlabelled`.
  - `odoo-ci failures N [--label new|baseline|unlabelled]`.
  - The run summary prints `failures: 1 new, 2 baseline (not yours), 3 unlabelled`, with `next: odoo-ci failures N --label new` when there are new failures.
  - The JSON contract documents `fast`, `selection`, `labels`, `explain` and `baseline`.

- [ ] **Step 1: Write the failing tests.**

Append to `tests/test_daemon.py`:

```python
def test_results_can_be_filtered_by_label(api):
    run_id = create(api).json()["run_id"]
    wait_for(api, run_id, {"failed"})
    [result] = api.store.results(run_id)
    api.store.set_labels({result["id"]: "baseline"})

    def listed(label):
        return api.http.get(f"/runs/{run_id}/results", params={"status": "fail,error", "label": label}).json()

    assert [r["id"] for r in listed("baseline")["results"]] == [result["id"]]
    assert listed("new")["results"] == []
    assert api.http.get(f"/runs/{run_id}").json()["labels"] == {"baseline": 1}
```

Append to `tests/test_cli.py`:

```python
def test_failures_can_be_filtered_by_label_and_show_it(fake):
    fake.responses[("GET", "/runs/8/results")] = {"results": [
        {"id": 1, "status": "fail", "module": "m", "klass": "C", "method": "test_x", "test_id": "x",
         "duration": 1.0, "message": "boom", "label": "new"}]}
    result = runner.invoke(cli.app, ["failures", "8", "--label", "new"])
    assert result.exit_code == 0 and "  new  " in result.stdout
    assert fake.calls[-1][2]["params"] == {"status": "fail,error", "label": "new"}
    result = runner.invoke(cli.app, ["failures", "8", "--label", "mine"])
    assert result.exit_code == 2 and "new, baseline or unlabelled" in result.output


def test_run_summary_splits_failures_by_label(fake):
    fake.responses[("GET", "/runs/7")] = run_obj(status="failed", counts={"pass": 3, "fail": 3},
                                                 labels={"new": 1, "baseline": 2})
    result = runner.invoke(cli.app, ["status", "7"])
    assert "failures: 1 new, 2 baseline (not yours)" in result.output
    assert "next: odoo-ci failures 7 --label new" in result.output
```

Append to `tests/test_docs.py` (it already defines `ROOT`, the repo root):

```python
def test_contract_and_skill_cover_phase3():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    for text in ('"selection"', '"labels"', "odoo-ci explain", "odoo-ci baseline status", "unlabelled"):
        assert text in contract
    skill = (ROOT / "skill" / "odoo-ci" / "SKILL.md").read_text()
    assert "--label new" in skill and "odoo-ci explain" in skill
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_daemon.py tests/test_cli.py tests/test_docs.py -q`
Expected: FAIL. The label filter is ignored (`listed("new")` is not empty), `--label` is an unknown option, the summary has no `failures:` line, and the docs miss the new words.

- [ ] **Step 3: API.** In `src/odoo_ci/daemon/app.py`, replace `run_results`:

```python
    @app.get("/runs/{run_id}/results")
    def run_results(run_id: int, status: str | None = None, label: str | None = None):
        run_or_404(run_id)
        statuses = [s for s in (status or "").split(",") if s] or None
        return {"results": store.results(run_id, statuses, label)}
```

- [ ] **Step 4: CLI.** In `src/odoo_ci/cli.py`:

Add `LABELS = ("new", "baseline", "unlabelled")` next to `FINISHED`.

In `_print_run`, replace the final `if counts.get("fail") or counts.get("error"):` block with:

```python
    labels = run.get("labels") or {}
    if labels:
        parts = [f"{labels['new']} new" if labels.get("new") else "",
                 f"{labels['baseline']} baseline (not yours)" if labels.get("baseline") else "",
                 f"{labels['unlabelled']} unlabelled" if labels.get("unlabelled") else ""]
        typer.echo(f"  failures: {', '.join(p for p in parts if p)}")
    if labels.get("new"):
        typer.echo(f"  next: odoo-ci failures {run['id']} --label new")
    elif counts.get("fail") or counts.get("error"):
        typer.echo(f"  next: odoo-ci failures {run['id']}")
```

In `_print_results`, show the label:

```python
        label = r.get("label") or "-"
        typer.echo(f"{r['id']:>7}  {r['status']:<5}  {label:<9}  {name}  {duration}  "
                   f"{_first_line(r.get('message'))}")
```

Replace `failures`:

```python
@app.command()
def failures(
    run_id: int,
    label: Optional[str] = typer.Option(None, "--label", help="new, baseline or unlabelled."),
    as_json: bool = _json_option(),
):
    """List the failed and errored results of a run (labelled new / baseline when known)."""
    params = {"status": "fail,error"}
    if label is not None:
        if label not in LABELS:
            _fail("--label must be new, baseline or unlabelled")
        params["label"] = label
    _emit(_call(_get_client(), "GET", f"/runs/{run_id}/results", params=params), as_json, _print_results)
```

- [ ] **Step 5: JSON contract.** In `docs/cli-json.md`:
  - In the Run example, change `"mode": "changed"` to `"mode": "fast"` (both places) and add after `"counts": …`:

```json
  "labels": {"new": 1, "baseline": 88, "unlabelled": 0},
  "selection": {"specs": ["/psae_x", "/sale:TestSale"], "reasons": {"/sale:TestSale": ["uses sale.order, changed in psae_x/models/sale.py: class SaleOrder"]},
                "selected_classes": 14, "total_classes": 1830, "coverage": 0.008},
```

  - Under the Run bullets add:

```markdown
- `mode`: `fast` (default: the tests the change can affect), `full`, `changed`, `module`, `tags`,
  `failed`, `baseline` (a full run of the base branch, queued in the background), `basecheck`
  (the failures of another run, rerun on the base branch).
- `labels`: failing results (fail + error) by label. `new`: does not fail on the base branch —
  yours. `baseline`: also fails on the base branch with the same sources — not yours.
  `unlabelled`: no baseline yet; a `basecheck` run is labelling them.
- `selection` (fast runs only, else `null`): every selected test-tags spec with its reasons, and
  the share of the scope's post_install test classes selected.
```

  - In the Results section, replace the `label` bullet with:

```markdown
- `label`: `new` | `baseline` | `null` (not labelled yet). Filter with
  `odoo-ci failures N --label new|baseline|unlabelled` (`?label=` on the API).
```

  - Add before `## Sources`:

````markdown
## Explain (`odoo-ci explain N --json`)

```json
{"run_id": 12, "mode": "fast", "tags_spec": "/psae_x,/sale:TestSale", "selection": {…}}
```

`selection` is the run's `selection` (above); `null` for runs of other modes.

## Baseline (`odoo-ci baseline status --json`, `odoo-ci baseline run --json`)

```json
{"project": "psae-acme", "base_ref": "origin/staging", "base_sha": "…", "snapshot": {"odoo": "…"},
 "baseline": <run> | null, "pending": <run> | null}
```

`baseline` is the latest finished baseline for exactly these sources and base commit.
`odoo-ci baseline run --json` prints `{"run_id": N}`.
````

- [ ] **Step 6: Skill.** In `skill/odoo-ci/SKILL.md`, replace the section `## The loop` up to (not including) `## Reading results` with:

```markdown
## The loop

1. `odoo-ci run --json` (run it inside the client repo). Default mode `fast`: only the tests
   the change can affect (uncommitted work included). Returns `{"run_id": N}` at once.
   `odoo-ci explain N --json` says why each test was selected.
2. `odoo-ci status N --json` until `status` is `passed`, `failed`, `error`, `cancelled` or
   `aborted`. Poll every 30–60 s. The first run of a project builds a template database and
   can take 10–30 minutes. If your shell allows long commands, `odoo-ci run --wait --timeout 3000 --json` does both.
3. `failed`: `odoo-ci failures N --label new --json` lists the failures that are yours. Then
   `odoo-ci failure <result id> --json` for each one: `message`, `traceback`, `log_tail`,
   `screenshots` (for a tour, open the PNG).
4. Fix the code, then `odoo-ci rerun-failed N --json`: only the failures, a few minutes. Repeat
   until there is no `new` failure.
5. Before saying the work is ready for review: `odoo-ci run --full --json` (same scope as
   runbot, long) must end with no `new` failure, and every `baseline` failure must be reported
   to the user as "already failing on the base branch".
```

and add to `## Reading results`:

```markdown
- Labels: `new` = yours to fix. `baseline` = the same test fails on the base branch with the
  same Odoo sources: not caused by this change; report it, do not fix it here. `unlabelled` =
  no baseline yet; wait a few minutes (`odoo-ci status N --json` shows `labels`) or treat it as
  yours.
- A fast run warning that the selection covers most of the scope: run `--full` instead.
```

and add to `## Other commands`: ``- `odoo-ci baseline status --json`: is there a baseline for the current sources; `odoo-ci baseline run`: queue one.``

- [ ] **Step 7: README.** In `README.md` `## Use`, replace the code block with:

```bash
cd ~/Dev/custom/psae-acme
odoo-ci run --wait               # fast: only the tests your change can affect
odoo-ci explain 12               # why each test was selected
odoo-ci failures 12 --label new  # failures that are yours (baseline = already failing on the base branch)
odoo-ci failure 345              # traceback, log tail, screenshots
odoo-ci rerun-failed 12 --wait   # only the failures
odoo-ci run --full --wait        # everything runbot runs; do this before asking for review
odoo-ci baseline status          # the base-branch run used for the labels
```

and add after the paragraph on the daemon:

```markdown
After each run the daemon labels failures `new` or `baseline` by comparing with a full run of
the base branch (`odoo-ci baseline …`), which it queues in the background when the sources or
the base commit change. Interactive runs always go first: a running baseline is paused and
requeued. Turn background baselines off with `background_baselines = false` in `[general]`.
```

- [ ] **Step 8: Spec and backlog.**
  - In the spec's §5 *Selector*, after the *Static rules* bullet, add: `   - As built (Phase 3): rule (b) selects the test classes that mention the model, within modules defining/extending it, not whole modules (Step 0: whole modules explode on common models such as res.company).`
  - In §10 *Classifier*, replace the bullet starting `While the baseline for the current snapshot is still building` with: `    - While no baseline exists for the run's (snapshot, base commit): a quick \`basecheck\` run reruns only the failing tests on the base-branch export, and labels them.`
  - In `docs/backlog.md`, add a `## Selection and labels` section:

```markdown
## Selection and labels
- Traced impact map (spec §5 "traced map", Phase 6): selection by recorded execution instead of static rules.
- `flaky` label and retry of failed tours on a fresh clone (Phase 5).
- "Base branch red on current Odoo" label after a source update with no client change (Phase 5).
- Background baselines limited to idle time / configured hours (spec §9).
- Rule (d)'s view-wide test list is hard-coded per version (`selector.VIEW_WIDE_TESTS`); derive it from the index (tests that iterate `ir.ui.view`).
- Cross-module test base classes: tags and model mentions inherited from a base class in another module are not followed.
- Inherited views given only by `inherit_id` (no `model` field) count as view changes (rule d) but touch no model; resolve the parent view's model from the index.
```

- [ ] **Step 9: Run tests**

Run: `uv run pytest -q`
Expected: all pass.

- [ ] **Step 10: Commit**

```bash
git add src/odoo_ci/daemon/app.py src/odoo_ci/cli.py tests docs skill README.md
git commit -m "Labels in the API and CLI; document fast mode, explain and baselines

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 9: Measure on the Step 0 PRs and on a real fast + baseline loop

**Files:**
- Create: `scripts/replay_selection.py` (measurement script; not shipped in the package)
- Create: `docs/measurements/phase3.md`
- Modify: `docs/superpowers/specs/2026-10-02-odoo-ci-design.md` (phase status)

No new product code. Every number in `phase3.md` comes from output recorded in this task.

- [ ] **Step 1: Full test suite with real Odoo**

```bash
ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 uv run pytest -q
```
Expected: all pass, none skipped except for missing tools.

- [ ] **Step 2: Write `scripts/replay_selection.py`**

```python
"""Replay fast-mode selection on a real checkout (Phase 3 measurement; not product code).

usage: uv run python scripts/replay_selection.py REPO BASE VERSION ODOO_SRC [ADDONS_DIR ...]
           [--expect /module:Class ...]
BASE is a ref or commit: the PR's base (for a merged PR, the merge commit's first parent).
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from odoo_ci.changes import analyse_changes
from odoo_ci.errors import OdooCiError
from odoo_ci.gitutil import changed_paths, merge_base
from odoo_ci.index import load_index
from odoo_ci.manifest import scan_addons
from odoo_ci.scope import client_modules, compute_scope
from odoo_ci.selector import select_tests


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("base")
    parser.add_argument("version")
    parser.add_argument("odoo", type=Path)
    parser.add_argument("addons", type=Path, nargs="*")
    parser.add_argument("--expect", action="append", default=[])
    args = parser.parse_args()

    index = scan_addons([args.repo, *args.addons, args.odoo / "addons", args.odoo / "odoo" / "addons"])
    roots = client_modules(args.repo)
    try:
        scope = compute_scope(roots, index)
    except OdooCiError as e:
        print(f"scope error (runbot fails to install the same way): {e}")
        return 1
    started = time.time()
    tests = load_index({m: index[m] for m in scope if m in index}, None, cacheable=lambda info: False)
    seconds = time.time() - started
    known = {model for entry in tests.values() for model in entry.models}
    base = merge_base(args.repo, "HEAD", args.base)
    changes = analyse_changes(args.repo, base, changed_paths(args.repo, base), index, known)
    selection = select_tests(changes, tests, scope, roots, index, args.version)

    print(f"scope {len(scope)} modules, indexed in {seconds:.1f} s; selected {len(selection.specs)} specs, "
          f"{selection.selected_classes}/{selection.total_classes} classes ({selection.coverage:.1%})")
    for note in changes.notes:
        print(f"note: {note}")
    for spec in selection.specs:
        print(f"  {spec}  <- {selection.reasons[spec][0]}")
    for wanted in args.expect:
        module_spec = wanted.split(":")[0]
        hit = wanted in selection.specs or module_spec in selection.specs
        print(f"{'HIT ' if hit else 'MISS'} {wanted}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 3: Replay the Step 0 PRs.** Check each PR out at its head in a scratch clone, never in the developer's checkout. For a merged PR, the base is the merge commit's first parent. The expected tests come from `docs/measurements/step0.md` `## Replay`:

```bash
R=$HOME/Dev/odoo-ci-phase3/repos; mkdir -p $R
git clone -q /home/odoo/Dev/custom/psae-aimshee $R/psae-aimshee && git -C $R/psae-aimshee checkout -q 8053638
gh repo clone odoo-ps/psae-sharjah-government $R/sharjah -- -q
git -C $R/sharjah fetch -q origin pull/115/head:pr115 pull/116/head:pr116
gh repo clone odoo-ps/psae-alan-technology-llc $R/alan -- -q
git -C $R/alan fetch -q origin pull/44/head:pr44
O18=/home/odoo/odoo-dev/odoo-18.0; E18=/home/odoo/odoo-dev/enterprise-18.0
O19=/home/odoo/odoo-dev/odoo-19.0; E19=/home/odoo/odoo-dev/enterprise-19.0
S="uv run python scripts/replay_selection.py"

$S $R/psae-aimshee f9713f5 18.0 $O18 $E18 --expect /base:TestInvisibleField

git -C $R/sharjah checkout -q pr115
$S $R/sharjah origin/pre-production 18.0 $O18 $E18 --expect /planning:TestUserAccess \
   --expect /web:MobileWebSuite --expect /sharjah_employee_update

git -C $R/sharjah checkout -q pr116
$S $R/sharjah 8bb6e3101d36^1 18.0 $O18 $E18 --expect /hr_appraisal:TestHrAppraisalRequestUi

git -C $R/alan checkout -q pr44
$S $R/alan f58e9b16da06^1 19.0 $O19 $E19
```

Expected:
- aimshee#28: `HIT /base:TestInvisibleField`.
- sharjah#115: the three expected specs are `HIT`. `/sharjah_employee_update` is whole, by rule (a).
- sharjah#116: `HIT /hr_appraisal:TestHrAppraisalRequestUi`.
- alan#44: `scope error … pdc_management …`, the same install failure runbot hit.

Record, for each PR, the selected specs, the classes and coverage, and the index time. A `MISS` is a finding: write down why (which rule should have caught it) in `phase3.md`. Do not change the rules in this task.

- [ ] **Step 4: Real loop on psae-aimshee PR #28.** Use a scratch clone (as in Phase 2's parity check) and a config whose 18.0 sources are pinned to runbot's commits (`branch = "2bce6a999c4e"` / `"cbe7b36fe9d"`), so results compare with the Step 0 runbot logs:

```bash
cd <scratch clone at 8053638>
time odoo-ci run --wait --json > fast.json; echo "exit $?"
RUN=$(python3 -c "import json;print(json.load(open('fast.json'))['id'])")
odoo-ci explain $RUN | head -30
odoo-ci failures $RUN
odoo-ci status --limit 5                 # basecheck + baseline queued
```

Then wait for the `basecheck` run to finish, and check `odoo-ci failures $RUN --label new`. Expected: the only `new` result is `log:odoo.addons.base.tests.test_views` (the PR's `invisible="1"` field). Everything else selected that fails is `baseline`. Then wait for the background baseline to finish (`odoo-ci baseline status`).

Record:
- the fast run: wall time, selected specs and classes, coverage, failures;
- the basecheck: wall time, labels;
- the baseline: wall time, failing tests, and whether it matches Step 0's 91 + 2 runbot failures;
- whether an interactive run started during the baseline preempted it.

- [ ] **Step 5: Write `docs/measurements/phase3.md`** with sections `## Index cost`, `## Replay of the Step 0 PRs` (a table: PR | specs | classes | coverage | expected tests | hit?), `## Real loop (aimshee#28)`, and `## Findings` (misses, surprises, follow-ups for `docs/backlog.md`).

- [ ] **Step 6: Phase status.** In the spec's *Delivery phases*, mark item 3 **Done** (fast selection + `explain` + baseline labels; traced map, flaky and invalidation stay in phases 5–6). Point to `docs/measurements/phase3.md`.

- [ ] **Step 7: Commit and report**

```bash
git add scripts/replay_selection.py docs/measurements/phase3.md docs/superpowers/specs/2026-10-02-odoo-ci-design.md
git commit -m "Phase 3: measure selection on the Step 0 PRs and a real fast + baseline loop

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

Report to the user:
- the replay hit rate, and the selection size per PR;
- the real loop's timings and labels;
- the misses, with a proposed next step.
