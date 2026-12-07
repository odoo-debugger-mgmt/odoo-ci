"""SQLite persistence for projects, runs, results, templates and daemon metadata."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .fingerprint import add_filesystem_roots, result_fingerprint

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY,
    root TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    last_used_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    mode TEXT NOT NULL,
    args_json TEXT NOT NULL,
    status TEXT NOT NULL,
    phase TEXT,
    head_sha TEXT,
    base_sha TEXT,
    dirty INTEGER,
    snapshot_json TEXT,
    tags_spec TEXT,
    workers INTEGER,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    selection_json TEXT,
    results_version INTEGER,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    test_id TEXT NOT NULL,
    module TEXT,
    klass TEXT,
    method TEXT,
    status TEXT NOT NULL,
    duration REAL,
    message TEXT,
    traceback TEXT,
    log_tail TEXT,
    label TEXT,
    worker INTEGER,
    logfile TEXT,
    fingerprint TEXT,
    level TEXT,
    occurrences INTEGER,
    base_message TEXT,
    odoo_update TEXT
);
CREATE INDEX IF NOT EXISTS results_by_run ON results(run_id, status);
CREATE INDEX IF NOT EXISTS results_by_module ON results(module, run_id);
CREATE INDEX IF NOT EXISTS results_by_test ON results(run_id, test_id);
CREATE TABLE IF NOT EXISTS templates (
    key TEXT PRIMARY KEY,
    dbname TEXT NOT NULL,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    status TEXT NOT NULL,
    installed_json TEXT,
    snapshot_json TEXT,
    tree TEXT,
    build_seconds REAL,
    error TEXT,
    created_at REAL NOT NULL,
    last_used_at REAL NOT NULL,
    kind TEXT,
    events_json TEXT,
    params_json TEXT,
    carried_from TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS impact (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    path TEXT NOT NULL,
    qualname TEXT NOT NULL,
    test TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS impact_by_function ON impact(run_id, path, qualname, test);
"""
# Columns added after Phase 2: (table, column, declaration). Applied to existing databases.
MIGRATIONS = [("runs", "selection_json", "TEXT"), ("results", "fingerprint", "TEXT"),
              ("results", "level", "TEXT"), ("runs", "results_version", "INTEGER"),
              ("results", "occurrences", "INTEGER"), ("runs", "uncommitted_json", "TEXT"),
              ("runs", "upstream_json", "TEXT"), ("results", "base_message", "TEXT"),
              ("templates", "kind", "TEXT"), ("templates", "events_json", "TEXT"),
              ("runs", "inputs_key", "TEXT"), ("runs", "reused_from", "INTEGER"),
              ("templates", "params_json", "TEXT"), ("templates", "carried_from", "TEXT"),
              ("results", "odoo_update", "TEXT"), ("results", "queries", "INTEGER"),
              ("results", "base_queries", "INTEGER"), ("runs", "held", "TEXT")]
# What a run reports. Bump it when runs start reporting errors older runs did not (2: tracebacks
# logged at INFO; 3: WARNING records): a baseline recorded with another version is not reused
# for labels.
RESULTS_VERSION = 3

TERMINAL = ("passed", "failed", "error", "cancelled", "aborted")
BACKGROUND_MODES = ("baseline",)
# a run the scheduler queued in the background; a baseline the user asked for (`odoo-ci baseline run`)
# has no `background` flag and is the user's run: it goes first like the other interactive runs
BACKGROUND_SQL = (f"(mode IN ({', '.join(repr(m) for m in BACKGROUND_MODES)}) "
                  "AND COALESCE(json_extract(args_json, '$.background'), 0) = 1)")


FOREGROUND, BACKGROUND = "foreground", "background"
LANES = (FOREGROUND, BACKGROUND)  # the daemon's two lanes (spec 2026-11-11-two-lanes): one run each


def is_background(run: dict) -> bool:
    return run["mode"] in BACKGROUND_MODES and bool((run.get("args") or {}).get("background"))


def lane_of(run: dict) -> str:
    """The lane a run goes to: the scheduler's baselines to the background one, every other run (a manual
    `baseline run` and every basecheck included) to the foreground one."""
    return BACKGROUND if is_background(run) else FOREGROUND


def _lane_sql(lane: str, alias: str = "") -> str:
    sql = BACKGROUND_SQL.replace("mode IN", f"{alias}mode IN").replace("json_extract(args_json",
                                                                       f"json_extract({alias}args_json")
    return sql if lane == BACKGROUND else f"NOT {sql}"


# order within a lane: foreground basechecks first (short, and they label a run the user has), then by id
_LANE_ORDER = "CASE WHEN mode = 'basecheck' THEN 0 ELSE 1 END, id"


HISTORY_MODES = ("full", "changed", "module", "baseline")  # runs of whole modules: their durations feed sharding
JSON_COLUMNS = {"args_json": "args", "snapshot_json": "snapshot", "warnings_json": "warnings",
                "installed_json": "installed", "selection_json": "selection",
                "uncommitted_json": "uncommitted_files", "upstream_json": "upstream",
                "events_json": "events", "params_json": "params"}
KEY_TO_COLUMN = {key: column for column, key in JSON_COLUMNS.items()}
RUN_FIELDS = {"status", "phase", "head_sha", "base_sha", "dirty", "snapshot", "tags_spec",
              "workers", "error", "started_at", "finished_at", "warnings", "selection",
              "uncommitted_files", "upstream", "inputs_key", "reused_from", "held"}
RESULT_COLUMNS = ("test_id", "module", "klass", "method", "status", "duration", "message",
                  "traceback", "log_tail", "label", "worker", "logfile", "fingerprint", "level",
                  "occurrences", "base_message", "odoo_update", "queries", "base_queries")
LIST_COLUMNS = ("id, run_id, test_id, module, klass, method, status, duration, message, label, worker, "
                "fingerprint, level, occurrences, base_message, odoo_update, queries, base_queries")
# A passing test is `slower` when it ran at least ×1.1 and 20 more SQL queries than in the baseline: identical
# runs differ by at most 3 queries, a class run alone by 33 (4.9%) (docs/measurements/query-counts.md).
SLOWER_RATIO = (11, 10)  # ×1.1 compared in integers (200 * 1.1 is 220.00000000000003)
SLOWER_MIN_QUERIES = 20
RUN_SELECT = ("SELECT r.*, p.root AS project_root, p.name AS project_name, p.version AS version "
              "FROM runs r JOIN projects p ON p.id = r.project_id")
_IN = lambda values: ", ".join(f"'{v}'" for v in values)  # noqa: E731 - constants only, never user input


def _decode(row: sqlite3.Row) -> dict:
    data = dict(row)
    for column, key in JSON_COLUMNS.items():
        if column in data:
            raw = data.pop(column)
            data[key] = json.loads(raw) if raw is not None else None
    return data


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.executescript(SCHEMA)
            for table, column, declaration in MIGRATIONS:
                existing = {row[1] for row in self._db.execute(f"PRAGMA table_info({table})")}
                if column not in existing:
                    self._db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
        add_filesystem_roots(Path(p["root"]) for p in self.list_projects())  # before fingerprints are recomputed
        self.refresh_fingerprints()

    def _query(self, sql: str, params=()) -> list[dict]:
        with self._lock:
            rows = self._db.execute(sql, params).fetchall()
        return [_decode(r) for r in rows]

    @contextmanager
    def _transaction(self):
        """One transaction for many writes: in autocommit mode each row is synced to disk on its own."""
        with self._lock:
            self._db.execute("BEGIN")
            try:
                yield
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _exec(self, sql: str, params=()) -> int:
        with self._lock:
            return self._db.execute(sql, params).lastrowid

    # projects
    def upsert_project(self, root: Path, name: str, version: str) -> int:
        self._exec("INSERT INTO projects (root, name, version, last_used_at) VALUES (?, ?, ?, ?) "
                   "ON CONFLICT(root) DO UPDATE SET name = excluded.name, "
                   "version = excluded.version, last_used_at = excluded.last_used_at",
                   (str(root), name, version, time.time()))
        return self._query("SELECT id FROM projects WHERE root = ?", (str(root),))[0]["id"]

    def find_project(self, root: Path) -> dict | None:
        """The project at `root`, without marking it used (`upsert_project` does)."""
        rows = self._query("SELECT * FROM projects WHERE root = ?", (str(root),))
        return rows[0] if rows else None

    def list_projects(self) -> list[dict]:
        return self._query("SELECT id, name, root, version, last_used_at FROM projects ORDER BY last_used_at DESC")

    def active_projects(self, days: int = 14) -> list[dict]:
        return self._query("SELECT * FROM projects WHERE last_used_at >= ? ORDER BY last_used_at DESC",
                           (time.time() - days * 86400,))

    # runs
    def create_run(self, project_id: int, mode: str, args: dict) -> int:
        return self._exec("INSERT INTO runs (project_id, mode, args_json, status, created_at, "
                          "results_version) VALUES (?, ?, ?, 'queued', ?, ?)",
                          (project_id, mode, json.dumps(args), time.time(), RESULTS_VERSION))

    def update_run(self, run_id: int, **fields) -> None:
        unknown = set(fields) - RUN_FIELDS
        if unknown:
            raise ValueError(f"unknown run fields: {sorted(unknown)}")
        sets, values = [], []
        for key, value in fields.items():
            column = KEY_TO_COLUMN.get(key, key)
            sets.append(f"{column} = ?")
            values.append(json.dumps(value, sort_keys=True) if column in JSON_COLUMNS else value)
        self._exec(f"UPDATE runs SET {', '.join(sets)} WHERE id = ?", (*values, run_id))

    def add_warning(self, run_id: int, message: str) -> None:
        with self._lock:
            row = self._db.execute("SELECT warnings_json FROM runs WHERE id = ?", (run_id,)).fetchone()
            warnings = [*json.loads(row["warnings_json"]), message]
            self._db.execute("UPDATE runs SET warnings_json = ? WHERE id = ?", (json.dumps(warnings), run_id))

    def _with_counts(self, run: dict) -> dict:
        rows = self._query("SELECT status, COUNT(*) AS n FROM results WHERE run_id = ? GROUP BY status",
                           (run["id"],))
        run["counts"] = {r["status"]: r["n"] for r in rows}
        rows = self._query("SELECT COALESCE(label, 'unlabelled') AS label, COUNT(*) AS n FROM results "
                           "WHERE run_id = ? AND status IN ('fail', 'error') GROUP BY 1", (run["id"],))
        run["labels"] = {r["label"]: r["n"] for r in rows}
        rows = self._query("SELECT COALESCE(label, 'unlabelled') AS label, COUNT(*) AS n FROM results "
                           "WHERE run_id = ? AND status = 'warn' GROUP BY 1", (run["id"],))
        run["log_warnings"] = {r["label"]: r["n"] for r in rows}
        run["slower"] = self.slower(run["id"])
        run["lane"] = lane_of(run)
        run["queue"] = self.queue_info(run["id"]) if run["status"] == "queued" else None
        run["uncommitted_files"] = run.get("uncommitted_files") or []
        run["committed"] = bool((run.get("args") or {}).get("committed"))
        return run

    def get_run(self, run_id: int) -> dict | None:
        rows = self._query(f"{RUN_SELECT} WHERE r.id = ?", (run_id,))
        return self._with_counts(rows[0]) if rows else None

    def list_runs(self, project_root: Path | None = None, limit: int = 20) -> list[dict]:
        if project_root is None:
            rows = self._query(f"{RUN_SELECT} ORDER BY r.id DESC LIMIT ?", (limit,))
        else:
            rows = self._query(f"{RUN_SELECT} WHERE p.root = ? ORDER BY r.id DESC LIMIT ?",
                               (str(project_root), limit))
        return [self._with_counts(r) for r in rows]

    def next_queued(self, lane: str | None = None, background: bool = True) -> int | None:
        """The next run of `lane` (store.LANES): foreground basechecks first, then by id. Without a lane (one
        queue, before two lanes): interactive runs first, then background runs unless `background=False`."""
        if lane is not None:
            rows = self._query(f"SELECT id FROM runs WHERE status = 'queued' AND {_lane_sql(lane)} "
                               f"ORDER BY {_LANE_ORDER} LIMIT 1")
            return rows[0]["id"] if rows else None
        only = "" if background else f"AND NOT {BACKGROUND_SQL} "
        rows = self._query(f"SELECT id FROM runs WHERE status = 'queued' {only}ORDER BY "
                           f"CASE WHEN {BACKGROUND_SQL} THEN 1 ELSE 0 END, id LIMIT 1")
        return rows[0]["id"] if rows else None

    def last_interactive_activity(self) -> float | None:
        """When the latest interactive run was queued or finished (background runs wait for idle time)."""
        rows = self._query("SELECT MAX(MAX(created_at, COALESCE(finished_at, 0))) AS t FROM runs "
                           f"WHERE mode NOT IN ({_IN(BACKGROUND_MODES)})")
        return rows[0]["t"] if rows else None

    def foreground_last_active(self, now: float) -> float | None:
        """The foreground lane's last activity (the idle gate counts from it): `now` while one of its runs is
        queued or running, else when its latest run ended; None when it never had a run."""
        fg = _lane_sql(FOREGROUND)
        if self._query(f"SELECT 1 FROM runs WHERE status IN ('queued', 'running') AND {fg} LIMIT 1"):
            return now
        rows = self._query(f"SELECT MAX(COALESCE(finished_at, created_at)) AS t FROM runs WHERE {fg}")
        return rows[0]["t"] if rows else None

    def queue_info(self, run_id: int) -> dict | None:
        """For a queued run: its lane, how many queued runs of that lane start before it (next_queued's
        order), the run in progress in that lane (the one it waits behind), and why it is held (`held`)."""
        rows = self._query(f"SELECT id, mode, held, {BACKGROUND_SQL} AS background FROM runs "
                           "WHERE status = 'queued'")
        me = next((r for r in rows if r["id"] == run_id), None)
        if me is None:
            return None

        def order(r: dict) -> tuple[int, int]:
            return (0 if r["mode"] == "basecheck" and not r["background"] else 1), r["id"]

        lane = BACKGROUND if me["background"] else FOREGROUND
        running = self._query(f"SELECT id FROM runs WHERE status = 'running' AND {_lane_sql(lane)} "
                              "ORDER BY id LIMIT 1")
        return {"ahead": sum(1 for r in rows if bool(r["background"]) == bool(me["background"])
                             and order(r) < order(me)),
                "running": running[0]["id"] if running else None, "lane": lane, "held": me["held"]}

    def set_held_queued(self, lane: str, held: str | None) -> None:
        """Why the queued runs of `lane` do not start (a background gate), or None."""
        self._exec(f"UPDATE runs SET held = ? WHERE status = 'queued' AND {_lane_sql(lane)}", (held,))

    def lane_counts(self) -> dict[str, dict]:
        """Per lane: the running run (lowest id) and how many runs are queued."""
        counts = {}
        for lane in LANES:
            running = self._query(f"SELECT id FROM runs WHERE status = 'running' AND {_lane_sql(lane)} "
                                  "ORDER BY id LIMIT 1")
            queued = self._query(f"SELECT COUNT(*) AS n FROM runs WHERE status = 'queued' AND {_lane_sql(lane)}")
            counts[lane] = {"running": running[0]["id"] if running else None, "queued": queued[0]["n"]}
        return counts

    def running_background_baseline(self, project_id: int) -> dict | None:
        """The project's background baseline in progress (the scheduler's), if any."""
        rows = self._query(f"{RUN_SELECT} WHERE r.project_id = ? AND r.status = 'running' AND "
                           f"{_lane_sql(BACKGROUND, 'r.')} ORDER BY r.id DESC LIMIT 1", (project_id,))
        return self._with_counts(rows[0]) if rows else None

    def has_queued_interactive(self) -> bool:
        return bool(self._query(f"SELECT 1 FROM runs WHERE status = 'queued' AND NOT {BACKGROUND_SQL} LIMIT 1"))

    def replace_background_baselines(self, project_id: int, by_run: int) -> list[int]:
        """Cancel the project's queued background baselines: `by_run`, a baseline the user asked
        for, does the same work first. One the executor already started is not touched (the new
        run preempts it, and it is not queued again while `by_run` is pending)."""
        with self._lock:
            ids = [r["id"] for r in self._db.execute(
                f"SELECT id FROM runs WHERE project_id = ? AND status = 'queued' AND id != ? AND {BACKGROUND_SQL}",
                (project_id, by_run)).fetchall()]
            for run_id in ids:
                self._db.execute("UPDATE runs SET status = 'cancelled', finished_at = ? "
                                 "WHERE id = ? AND status = 'queued'", (time.time(), run_id))
        for run_id in ids:
            self.add_warning(run_id, f"replaced by run {by_run} (odoo-ci baseline run)")
        return ids

    def abort_unfinished(self) -> int:
        with self._lock:
            cur = self._db.execute(
                "UPDATE runs SET status = 'aborted', phase = NULL, finished_at = ?, "
                "error = 'the daemon stopped during this run' WHERE status = 'running'",
                (time.time(),))
            return cur.rowcount

    # baselines and labels
    def find_baseline(self, project_id: int, snapshot: dict, base_sha: str) -> dict | None:
        """Latest finished baseline for exactly this (snapshot, base commit), recorded by this
        RESULTS_VERSION."""
        rows = self._query(f"{RUN_SELECT} WHERE r.project_id = ? AND r.mode = 'baseline' "
                           "AND r.status IN ('passed', 'failed') AND r.base_sha = ? AND r.snapshot_json = ? "
                           "AND r.results_version = ? ORDER BY r.id DESC LIMIT 1",
                           (project_id, base_sha, json.dumps(snapshot, sort_keys=True), RESULTS_VERSION))
        return self._with_counts(rows[0]) if rows else None

    def baselines_for_base(self, project_id: int, base_sha: str) -> list[dict]:
        """Finished baselines of this base commit on any snapshot, recorded by this RESULTS_VERSION,
        newest first: candidates to carry over an Odoo update."""
        rows = self._query(f"{RUN_SELECT} WHERE r.project_id = ? AND r.mode = 'baseline' "
                           "AND r.status IN ('passed', 'failed') AND r.base_sha = ? AND r.results_version = ? "
                           "ORDER BY r.id DESC LIMIT 5", (project_id, base_sha, RESULTS_VERSION))
        return [self._with_counts(r) for r in rows]

    def previous_baseline(self, project_id: int, base_sha: str, before_id: int, snapshot: dict) -> dict | None:
        """The latest finished baseline of this base commit before run `before_id`, on other sources
        than `snapshot`, recorded by this RESULTS_VERSION: the base branch before an Odoo update."""
        rows = self._query(f"{RUN_SELECT} WHERE r.project_id = ? AND r.mode = 'baseline' "
                           "AND r.status IN ('passed', 'failed') AND r.base_sha = ? AND r.id < ? "
                           "AND r.snapshot_json IS NOT NULL AND r.snapshot_json != ? AND r.results_version = ? "
                           "ORDER BY r.id DESC LIMIT 1",
                           (project_id, base_sha, before_id, json.dumps(snapshot, sort_keys=True), RESULTS_VERSION))
        return rows[0] if rows else None

    def latest_baseline(self, project_id: int) -> dict | None:
        """The project's latest baseline run, whatever its status and sources."""
        rows = self._query(f"{RUN_SELECT} WHERE r.project_id = ? AND r.mode = 'baseline' ORDER BY r.id DESC LIMIT 1",
                           (project_id,))
        return rows[0] if rows else None

    def finished_basecheck(self, from_run: int, statuses: tuple[str, ...] = ("passed", "failed")) -> dict | None:
        """The latest basecheck of run `from_run`'s failures in one of `statuses` (finished by default)."""
        rows = self._query(f"{RUN_SELECT} WHERE r.mode = 'basecheck' AND r.status IN ({_IN(statuses)}) "
                           "AND json_extract(r.args_json, '$.from_run') = ? ORDER BY r.id DESC LIMIT 1", (from_run,))
        return rows[0] if rows else None

    def reused_runs(self, source: int) -> list[int]:
        """Runs whose results were copied from run `source`."""
        return [r["id"] for r in self._query("SELECT id FROM runs WHERE reused_from = ?", (source,))]

    def pending_baseline(self, project_id: int) -> dict | None:
        rows = self._query(f"{RUN_SELECT} WHERE r.project_id = ? AND r.mode = 'baseline' "
                           "AND r.status IN ('queued', 'running') ORDER BY r.id DESC LIMIT 1", (project_id,))
        return self._with_counts(rows[0]) if rows else None

    def passed_tests(self, run_id: int) -> set[tuple[str | None, str, str]]:
        """(module, klass, method) of every test that passed in the run."""
        rows = self._query("SELECT module, klass, method FROM results WHERE run_id = ? AND status = 'pass' "
                           "AND klass IS NOT NULL", (run_id,))
        return {(r["module"], r["klass"], r["method"]) for r in rows}

    def failing_keys(self, run_id: int) -> set[tuple[str, str | None, str | None, str | None]]:
        """(test_id, klass, method, fingerprint) of every failing result; the fingerprint is NULL
        only for rows stored with an explicit None (data from before fingerprints)."""
        rows = self._query("SELECT test_id, klass, method, fingerprint FROM results "
                           "WHERE run_id = ? AND status IN ('fail', 'error')", (run_id,))
        return {(r["test_id"], r["klass"], r["method"], r["fingerprint"]) for r in rows}

    def failing_messages(self, run_id: int) -> dict[tuple[str, str | None, str | None], str | None]:
        """(test_id, klass, method) -> the message of its first failing result."""
        rows = self._query("SELECT test_id, klass, method, message FROM results "
                           "WHERE run_id = ? AND status IN ('fail', 'error') ORDER BY id", (run_id,))
        messages: dict[tuple, str | None] = {}
        for r in rows:
            messages.setdefault((r["test_id"], r["klass"], r["method"]), r["message"])
        return messages

    def warning_keys(self, run_id: int) -> set[tuple[str, str]]:
        """(test_id, fingerprint) of every warning: the same warning wherever it was logged."""
        rows = self._query("SELECT test_id, fingerprint FROM results WHERE run_id = ? AND status = 'warn'",
                           (run_id,))
        return {(r["test_id"], r["fingerprint"]) for r in rows}

    def refresh_fingerprints(self) -> int:
        """Recompute stored fingerprints with the current cleaners, so that a cleaner change does
        not label known errors `new`, and give one to failures stored without it (test failures
        stored before they had one). Passed and skipped results stay NULL. Returns how many changed."""
        with self._lock:
            rows = self._db.execute("SELECT id, test_id, message, traceback, fingerprint FROM results "
                                    "WHERE fingerprint IS NOT NULL OR status IN ('fail', 'error')").fetchall()
            changed = [(fp, r["id"]) for r in rows
                       if (fp := result_fingerprint(r["test_id"], r["message"], r["traceback"]))
                       != r["fingerprint"]]
            with self._transaction():
                self._db.executemany("UPDATE results SET fingerprint = ? WHERE id = ?", changed)
        return len(changed)

    def set_labels(self, labels: dict[int, str], base_messages: dict[int, str | None] | None = None) -> None:
        """Set `label`, and `base_message` (the base branch's error) for the ids in `base_messages`."""
        with self._transaction():
            self._db.executemany("UPDATE results SET label = ? WHERE id = ?",
                                 [(label, result_id) for result_id, label in labels.items()])
            self._db.executemany("UPDATE results SET base_message = ? WHERE id = ?",
                                 [(message, result_id) for result_id, message in (base_messages or {}).items()])

    def set_odoo_updates(self, updates: dict[int, str]) -> None:
        """Set `odoo_update` (the source update after which the base branch started failing)."""
        with self._transaction():
            self._db.executemany("UPDATE results SET odoo_update = ? WHERE id = ?",
                                 [(update, result_id) for result_id, update in updates.items()])

    def runs_awaiting_labels(self, project_id: int, snapshot: dict, base_sha: str) -> list[int]:
        """Finished non-baseline runs on this key that still have unlabelled failures or warnings."""
        rows = self._query(
            "SELECT DISTINCT r.id FROM runs r JOIN results res ON res.run_id = r.id "
            "WHERE r.project_id = ? AND r.mode NOT IN ('baseline', 'basecheck') "
            "AND r.status IN ('passed', 'failed', 'error') AND r.base_sha = ? AND r.snapshot_json = ? "
            "AND res.status IN ('fail', 'error', 'warn') AND res.label IS NULL ORDER BY r.id",
            (project_id, base_sha, json.dumps(snapshot, sort_keys=True)))
        return [r["id"] for r in rows]

    def runs_awaiting_comparison(self, project_id: int, snapshot: dict, base_sha: str) -> list[int]:
        """Finished non-baseline runs on this key with counted passing tests that no baseline compared yet
        (a passing run, or one a basecheck labelled, is not awaiting labels)."""
        rows = self._query(
            "SELECT r.id FROM runs r WHERE r.project_id = ? AND r.mode NOT IN ('baseline', 'basecheck') "
            "AND r.status IN ('passed', 'failed', 'error') AND r.base_sha = ? AND r.snapshot_json = ? "
            "AND EXISTS (SELECT 1 FROM results res WHERE res.run_id = r.id AND res.status = 'pass' "
            "AND res.queries IS NOT NULL) AND NOT EXISTS (SELECT 1 FROM results res WHERE res.run_id = r.id "
            "AND res.base_queries IS NOT NULL) ORDER BY r.id",
            (project_id, base_sha, json.dumps(snapshot, sort_keys=True)))
        return [r["id"] for r in rows]

    # results
    def add_result(self, run_id: int, result: dict) -> int:
        """A failure without a `fingerprint` key gets one, so the base branch's run can tell the same
        error from another one in the same test."""
        if result["status"] in ("fail", "error") and "fingerprint" not in result:
            result = {**result, "fingerprint": result_fingerprint(result["test_id"], result.get("message"),
                                                                  result.get("traceback"))}
        columns = [c for c in RESULT_COLUMNS if c in result]
        placeholders = ", ".join("?" for _ in columns)
        return self._exec(f"INSERT INTO results (run_id, {', '.join(columns)}) VALUES (?, {placeholders})",
                          (run_id, *(result[c] for c in columns)))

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

    def set_base_queries(self, run_id: int, base_run_id: int) -> None:
        """Each passing, counted test of `run_id` gets the query count of the same test (`test_id`: the file is
        part of it) when it passed in `base_run_id`; NULL when it did not."""
        self._exec("UPDATE results SET base_queries = (SELECT b.queries FROM results b WHERE b.run_id = ? "
                   "AND b.status = 'pass' AND b.test_id = results.test_id AND b.queries IS NOT NULL LIMIT 1) "
                   "WHERE run_id = ? AND status = 'pass' AND queries IS NOT NULL", (base_run_id, run_id))

    def slower(self, run_id: int) -> list[dict] | None:
        """The run's tests with clearly more queries than in its base run, biggest increase first; None when
        nothing was compared (no base run with counts)."""
        if not self._query("SELECT 1 FROM results WHERE run_id = ? AND base_queries IS NOT NULL LIMIT 1", (run_id,)):
            return None
        num, den = SLOWER_RATIO
        return self._query("SELECT test_id, module, klass, method, queries, base_queries FROM results "
                           "WHERE run_id = ? AND base_queries IS NOT NULL AND queries * ? >= base_queries * ? "
                           "AND queries - base_queries >= ? ORDER BY queries - base_queries DESC, test_id",
                           (run_id, den, num, SLOWER_MIN_QUERIES))

    def result(self, result_id: int) -> dict | None:
        rows = self._query("SELECT * FROM results WHERE id = ?", (result_id,))
        return rows[0] if rows else None

    # impact map: which client functions each test of a traced run reached (spec phase 6)
    def add_trace(self, run_id: int, test: str, functions: list[list[str]]) -> None:
        with self._transaction():
            self._db.executemany("INSERT OR IGNORE INTO impact (run_id, path, qualname, test) VALUES (?, ?, ?, ?)",
                                 [(run_id, path, qualname, test) for path, qualname in functions])

    def prune_impact(self, project_id: int, keep: int) -> None:
        """Only the latest traced baseline's map is read: drop the project's older ones."""
        with self._transaction():
            self._db.execute("DELETE FROM impact WHERE run_id != ? AND run_id IN "
                             "(SELECT id FROM runs WHERE project_id = ?)", (keep, project_id))

    def has_impact(self, run_id: int) -> bool:
        return bool(self._query("SELECT 1 FROM impact WHERE run_id = ? LIMIT 1", (run_id,)))

    def impact_tests(self, run_id: int, functions: list[tuple[str, str]]) -> dict[tuple[str, str], set[str]]:
        """(path, qualname) -> the tests of `run_id` that reached it; functions never reached are absent."""
        found: dict[tuple[str, str], set[str]] = {}
        wanted = set(functions)
        if not wanted:
            return found
        qualnames = sorted({q for _, q in wanted})
        rows = self._query(f"SELECT path, qualname, test FROM impact WHERE run_id = ? AND qualname IN "
                           f"({', '.join('?' * len(qualnames))})", (run_id, *qualnames))
        for r in rows:  # one query; the (path, qualname) pairs filtered here
            if (r["path"], r["qualname"]) in wanted:
                found.setdefault((r["path"], r["qualname"]), set()).add(r["test"])
        return found

    def find_reusable(self, project_id: int, key: str, before: int) -> dict | None:
        """The latest passed/failed run before `before` whose inputs were these (runner.inputs_key)."""
        rows = self._query(f"{RUN_SELECT} WHERE r.project_id = ? AND r.inputs_key = ? AND r.id < ? "
                           "AND r.status IN ('passed', 'failed') "
                           "AND r.mode IN ('fast', 'changed', 'module', 'tags', 'full') ORDER BY r.id DESC LIMIT 1",
                           (project_id, key, before))
        return self._with_counts(rows[0]) if rows else None

    def copy_results(self, source_run: int, run_id: int, skip: tuple[str, ...] = ()) -> int:
        """Copy `source_run`'s results into `run_id`, unlabelled (labelled again against the current
        baseline) but for `flaky`, which comes from the source's own retry; not those whose test_id is in
        `skip`. Rows copied."""
        columns = [c for c in RESULT_COLUMNS if c not in ("label", "base_message", "odoo_update", "base_queries")]
        listed = ", ".join(columns)
        skipped = f" AND test_id NOT IN ({', '.join('?' * len(skip))})" if skip else ""
        with self._lock:
            cursor = self._db.execute(f"INSERT INTO results (run_id, {listed}, label) SELECT ?, {listed}, "
                                      "CASE WHEN label = 'flaky' THEN 'flaky' END FROM results "
                                      f"WHERE run_id = ?{skipped} ORDER BY id", (run_id, source_run, *skip))
        return cursor.rowcount

    def module_durations(self, project_id: int) -> dict[str, float]:
        """Total test time per module in the latest full/changed/module run that ran it, in its
        workers only: the at_install part (worker == the run's workers) is never a worker's job."""
        rows = self._query(
            f"""
            SELECT r.module AS module, SUM(r.duration) AS total
            FROM results r
            JOIN (SELECT res.module AS module, MAX(res.run_id) AS run_id
                  FROM results res JOIN runs ru ON ru.id = res.run_id
                  WHERE ru.project_id = ? AND ru.mode IN ({_IN(HISTORY_MODES)})
                    AND res.module IS NOT NULL AND res.duration IS NOT NULL
                  GROUP BY res.module) last
              ON last.module = r.module AND last.run_id = r.run_id
            JOIN runs w ON w.id = r.run_id
            WHERE r.duration IS NOT NULL AND COALESCE(r.worker, 0) < COALESCE(w.workers, 1)
            GROUP BY r.module
            """, (project_id,))
        return {r["module"]: r["total"] for r in rows}

    def test_durations(self, project_id: int) -> dict[tuple[str, str, str], float]:
        """Seconds per (module, class, method), from the runs module_durations uses."""
        rows = self._query(
            f"""
            SELECT r.module AS module, r.klass AS klass, r.method AS method, SUM(r.duration) AS total
            FROM results r
            JOIN (SELECT res.module AS module, MAX(res.run_id) AS run_id
                  FROM results res JOIN runs ru ON ru.id = res.run_id
                  WHERE ru.project_id = ? AND ru.mode IN ({_IN(HISTORY_MODES)})
                    AND res.module IS NOT NULL AND res.duration IS NOT NULL
                  GROUP BY res.module) last
              ON last.module = r.module AND last.run_id = r.run_id
            JOIN runs w ON w.id = r.run_id
            WHERE r.duration IS NOT NULL AND r.klass IS NOT NULL AND r.method IS NOT NULL
              AND COALESCE(r.worker, 0) < COALESCE(w.workers, 1)
            GROUP BY r.module, r.klass, r.method
            """, (project_id,))
        return {(r["module"], r["klass"], r["method"]): r["total"] for r in rows}

    # templates
    def put_template(self, key: str, dbname: str, project_id: int, status: str, *,
                     installed: list[str] | None = None, snapshot: dict | None = None,
                     tree: str | None = None, build_seconds: float | None = None,
                     error: str | None = None, kind: str | None = None, events: dict | None = None,
                     params: dict | None = None, carried_from: str | None = None) -> None:
        """`kind`: None for a base template, "head" for a fresh install of a run's tree, whose build
        `events` (errors, warnings, printed tracebacks) every run using it reports."""
        now = time.time()
        self._exec(
            "INSERT INTO templates (key, dbname, project_id, status, installed_json, snapshot_json, "
            "tree, build_seconds, error, created_at, last_used_at, kind, events_json, params_json, carried_from) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET dbname = excluded.dbname, project_id = excluded.project_id, "
            "status = excluded.status, installed_json = excluded.installed_json, "
            "snapshot_json = excluded.snapshot_json, tree = excluded.tree, "
            "build_seconds = excluded.build_seconds, error = excluded.error, "
            "created_at = excluded.created_at, last_used_at = excluded.last_used_at, "
            "kind = excluded.kind, events_json = excluded.events_json, params_json = excluded.params_json, "
            "carried_from = excluded.carried_from",
            (key, dbname, project_id, status,
             json.dumps(installed) if installed is not None else None,
             json.dumps(snapshot) if snapshot is not None else None,
             tree, build_seconds, error, now, now, kind,
             json.dumps(events) if events is not None else None,
             json.dumps(params, sort_keys=True) if params is not None else None, carried_from))

    def get_template(self, key: str) -> dict | None:
        rows = self._query("SELECT * FROM templates WHERE key = ?", (key,))
        return rows[0] if rows else None

    def touch_template(self, key: str) -> None:
        self._exec("UPDATE templates SET last_used_at = ? WHERE key = ?", (time.time(), key))

    def list_templates(self) -> list[dict]:
        return self._query("SELECT * FROM templates ORDER BY last_used_at DESC")

    def delete_template(self, key: str) -> None:
        self._exec("DELETE FROM templates WHERE key = ?", (key,))

    # meta
    def get_meta(self, key: str) -> str | None:
        rows = self._query("SELECT value FROM meta WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def set_meta(self, key: str, value: str) -> None:
        self._exec("INSERT INTO meta (key, value) VALUES (?, ?) "
                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
