"""Template databases: the project's scope installed once at the base revision, then cloned."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .errors import RunCancelled, TemplateError
from .fingerprint import last_line, result_fingerprint
from .invalidation import affected
from .lanes import Lane
from .manifest import ModuleInfo
from .odoo_cmd import OdooEnv, odoo_args
from .pgdb import PgAdmin, namespace
from .sources import Snapshot, SourceManager
from .store import BACKGROUND, FOREGROUND, Store
from .worker import run_odoo, stray_blocks


@dataclass(frozen=True)
class Template:
    key: str
    dbname: str
    installed: list[str]
    warnings: list[str]


@dataclass(frozen=True)
class HeadTemplate:
    """A fresh install of a run's tree (`--full`), as runbot's install build. `dbname` is None when
    the install failed; `events` are its build's error/warning events, printed tracebacks and log."""
    key: str
    dbname: str | None
    installed: list[str]
    events: dict
    returncode: int | None = 0
    timed_out: bool = False


def install_error(events: list[dict]) -> str:
    """First line of the first ERROR/CRITICAL `log_error` event: what made an install fail.
    Tracebacks logged at INFO are reported too (bootstrap.ErrorLogHandler) but rarely say why."""
    for ev in events:
        if ev["level"] in ("ERROR", "CRITICAL"):
            return ev["message"].partition("\n")[0]
    return "no error was logged"


def _first(text: str) -> str:
    return text.partition("\n")[0]


def install_warnings(events: list[dict], strays: list[str] = ()) -> list[str]:
    """What a successful base install did that runbot's install build would colour: ERROR records
    and printed tracebacks (red), WARNING records (yellow; summed up in one line). Runbot checks
    tracebacks (printed, or logged below ERROR) only in a build no WARNING made yellow."""
    distinct: dict[tuple[str, str], dict] = {}
    for e in events:
        if e["event"] == "log_warning":
            test_id = f"log:{e['logger']}"
            distinct.setdefault((test_id, result_fingerprint(test_id, e["message"], e.get("traceback"))), e)
    yellow = " (runbot's install build shows it only as yellow: it also logged WARNING lines)" if distinct else ""
    found = [f"the base install logged an error ({e['logger']}): {_first(e['message'])}"
             + ("" if e.get("level") in ("ERROR", "CRITICAL") else yellow)
             for e in events if e["event"] == "log_error"]
    for exception in dict.fromkeys(last_line(block) for block in strays):
        found.append(f"the base install printed a traceback: {exception}{yellow}" if yellow else
                     f"the base install printed a traceback (runbot's install build fails on it): {exception}")
    if distinct:
        first = next(iter(distinct.values()))
        n = len(distinct)
        found.append(f"the base install logged {n} distinct WARNING line{'' if n == 1 else 's'} (runbot's "
                     f"install build turns yellow); first: {first['logger']}: {_first(first['message'])}")
    return found


def template_key(version: str, shas: dict[str, str], content_key: str, scope: list[str],
                 demo: bool | None, kind: str = "base") -> str:
    """`kind` "head": a fresh install of the head tree (`content_key` from `tree_key`). Base keys
    leave it out of the payload, so that existing templates keep their keys."""
    data = {"format": 1, "version": version, "sources": shas, "client": content_key,
            "scope": sorted(scope), "demo": demo}
    if kind != "base":
        data["kind"] = kind
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


SKIPPED_DIRS = {"__pycache__"}  # and every hidden directory (.git, .idea): see tree_key


def _junk(name: str) -> bool:
    """Bytecode, hidden files and editor leftovers: Odoo never loads them, and they change with
    every keystroke (a new key would rebuild the head template)."""
    return (name.endswith((".pyc", "~", ".swp", ".swo")) or name.startswith(".")
            or (name.startswith("#") and name.endswith("#")))
MAX_HEAD_TEMPLATES = 2  # fresh installs of a run's tree (`--full`) kept beside the base templates


def tree_key(tree: Path, roots: list[str], index: dict[str, ModuleInfo]) -> str:
    """Hash of every file in the module folders of `roots` as they are on disk (uncommitted files
    included: odoo-ci tests the checkout), without bytecode, hidden directories and editor files: a
    fresh install of this tree is reusable while it stays the same. Directory links inside `tree`
    are followed once; a link out of it counts by its target text. Only reads."""
    digest = hashlib.sha256()
    for name in sorted(r for r in roots if r in index):
        folder = index[name].path
        seen: set[str] = set()  # real directories: a symlink loop is walked once
        inside = os.path.realpath(tree)
        for current, dirs, files in os.walk(folder, followlinks=True):
            real = os.path.realpath(current)
            if real in seen:
                dirs[:] = []
                continue
            seen.add(real)
            dirs[:] = sorted(d for d in dirs if d not in SKIPPED_DIRS and not d.startswith("."))
            for d in list(dirs):  # a link out of the tree: its target, not its files (a venv, the repo's parent)
                target = os.path.realpath(os.path.join(current, d))
                if os.path.islink(os.path.join(current, d)) and os.path.commonpath([target, inside]) != inside:
                    dirs.remove(d)
                    digest.update(f"{name}/{Path(current, d).relative_to(folder)} -> {os.readlink(Path(current, d))}\0".encode())
            for file in sorted(f for f in files if not _junk(f)):
                path = Path(current) / file
                digest.update(f"{name}/{path.relative_to(folder)}\0".encode())
                try:
                    digest.update(path.read_bytes())
                except OSError:  # a broken symlink, a file removed meanwhile
                    digest.update(b"<unreadable>")
                digest.update(b"\0")
    return digest.hexdigest()[:16]


class BuildYielded(Exception):
    """A background build stopped for a foreground run that needs the same key (never leaves TemplateManager)."""


class BuildStop:
    """What stops a template build: the run's cancel, or a foreground run taking the build over (`yield_`)."""

    def __init__(self, cancel: threading.Event, yield_: threading.Event):
        self.cancel = cancel
        self.yield_ = yield_

    def is_set(self) -> bool:
        return self.cancel.is_set() or self.yield_.is_set()

    def yielded(self) -> bool:
        return self.yield_.is_set() and not self.cancel.is_set()


@dataclass
class _Build:
    """A key being built, by `lane`. `reserved`: its background build stopped for the foreground run that
    asked (`yield_`), which builds it next; `taker_gone`: that run was cancelled before it could."""
    lane: str
    done: threading.Event = field(default_factory=threading.Event)
    yield_: threading.Event = field(default_factory=threading.Event)
    reserved: bool = False
    taker_gone: bool = False
    failure: TemplateError | HeadTemplate | None = None  # how the build failed: the runs that waited get it


@dataclass(frozen=True)
class _Failed:
    """The build a run waited for failed: the same key installs the same modules, so the waiter is not
    built again to fail the same way (a later run, not a waiter, tries again)."""
    failure: TemplateError | HeadTemplate


class TemplateManager:
    def __init__(self, cfg: Config, store: Store, pg: PgAdmin, sources: SourceManager):
        self.cfg = cfg
        self.store = store
        self.pg = pg
        self.sources = sources
        self._guard = threading.Lock()
        self._builds: dict[str, _Build] = {}  # one build per key at a time (two lanes)
        self._pins: Counter[str] = Counter()  # template databases a run has yet to clone: gc keeps them

    def unpin(self, dbname: str) -> None:
        with self._guard:
            self._pins[dbname] -= 1
            if self._pins[dbname] <= 0:
                del self._pins[dbname]

    def _ready(self, ready, pin: bool):
        """`ready()`, pinned in the same step when asked (gc holds the guard too)."""
        with self._guard:
            found = ready()
            if found is not None and pin and found.dbname is not None:
                self._pins[found.dbname] += 1
            return found

    def _one_build(self, key: str, lane: Lane | None, cancel: threading.Event, ready, build, pin: bool = False):
        """`ready()`: the template when it is there, else None; `build(stop)` builds it. A run that finds its
        key being built waits, then looks again. A foreground run finding a background build of its key
        stops it (a niced process cannot be un-niced) and builds it itself; the background run waits.
        `pin`: the template returned is pinned against gc (unpin it); `build` returns (template, already
        pinned) — a carry-over pins in the step that picks its database."""
        name = lane.name if lane is not None else FOREGROUND
        while True:
            found = self._ready(ready, pin)
            if found is not None:
                return found
            claim = self._claim(key, name, cancel)
            if claim is None:
                continue
            if isinstance(claim, _Failed):
                if isinstance(claim.failure, TemplateError):
                    raise TemplateError(str(claim.failure), hint=claim.failure.hint)
                return claim.failure
            yielded = False
            try:
                found = self._ready(ready, pin)
                if found is not None:
                    return found
                try:
                    template, pinned = build(BuildStop(cancel, claim.yield_))
                except BuildYielded:
                    yielded = True
                    continue
                except TemplateError as e:
                    claim.failure = e
                    raise
                if isinstance(template, HeadTemplate) and template.dbname is None:
                    claim.failure = template
                return template if pinned else self._pinned(template, pin)
            finally:
                self._release(key, claim, yielded)

    def _pinned(self, template, pin: bool):
        if pin and template.dbname is not None:
            with self._guard:
                self._pins[template.dbname] += 1
        return template

    def _claim(self, key: str, lane: str, cancel: threading.Event) -> _Build | _Failed | None:
        """The key's build for this run to make, or None once the build it waited for ended (_Failed: it
        failed)."""
        took_over = False
        with self._guard:
            build = self._builds.get(key)
            if build is None:
                build = self._builds[key] = _Build(lane)
                return build
            if build.reserved and lane == FOREGROUND:
                build.reserved, build.lane, build.yield_ = False, FOREGROUND, threading.Event()
                return build
            if lane == FOREGROUND and build.lane == BACKGROUND and not build.reserved:
                build.yield_.set()
                build.taker_gone = False
                took_over = True
            done = build.done
        while not done.wait(0.2):
            if cancel.is_set():
                with self._guard:
                    if took_over:
                        build.taker_gone = True
                        if build.reserved:  # reserved for this run: free it for the waiting background run
                            self._builds.pop(key, None)
                            build.done.set()
                raise RunCancelled()
        return _Failed(build.failure) if build.failure is not None else None

    def _release(self, key: str, build: _Build, yielded: bool) -> None:
        with self._guard:
            if yielded and not build.taker_gone:
                build.reserved = True
                done, build.done = build.done, threading.Event()
                done.set()  # wakes the foreground run that asked; the background one waits for the new event
            else:
                self._builds.pop(key, None)
                build.done.set()

    def ensure(self, *, project_id: int, env: OdooEnv, snapshot: Snapshot, content_key: str,
               tree: Path, roots: list[str], scope: list[str], logdir: Path,
               cancel: threading.Event, on_build=None, lane: Lane | None = None, pin: bool = False) -> Template:
        """The template for this key: reused when ready, else built (`on_build()` is called first), once
        per key whichever lanes need it (_one_build)."""
        key = template_key(env.version, snapshot.shas(), content_key, scope, env.demo)

        def ready() -> Template | None:
            row = self.store.get_template(key)
            if row and row["status"] == "ready" and self.pg.exists(row["dbname"]):
                self.store.touch_template(key)
                return Template(key, row["dbname"], row["installed"], [])
            return None

        params = {"version": env.version, "shas": snapshot.shas(), "client": content_key, "scope": sorted(scope),
                  "demo": env.demo}

        def build(stop: BuildStop) -> tuple[Template, bool]:
            carried = self._carry(key, project_id, params, snapshot, tree, pin)
            if carried is not None:
                return carried, True
            if on_build is not None:
                on_build()
            return self._build(key, project_id, env, snapshot, tree, roots, logdir, stop, params, lane), False

        return self._one_build(key, lane, cancel, ready, build, pin)

    def _carry(self, key: str, project_id: int, params: dict, snapshot: Snapshot, tree: Path,
               pin: bool = False) -> Template | None:
        """A ready template of the same client tree, scope and demo on other Odoo sources, when the
        update between them touches neither the framework nor a module in scope (spec §9): reused
        under this key, same database. The row is checked again, written and (`pin`) pinned under the
        guard, which gc holds too: the other lane's gc cannot drop the database in between."""
        same = {k: v for k, v in params.items() if k != "shas"}
        for row in self.store.list_templates():  # most recently used first
            old = row["params"] or {}
            if (row["status"] != "ready" or row["kind"] is not None or row["project_id"] != project_id
                    or {k: v for k, v in old.items() if k != "shas"} != same or not self.pg.exists(row["dbname"])):
                continue
            # modules a post-init hook installed (account's l10n_*) count too: they are in the database
            if affected(self.cfg, params["version"], old["shas"], params["shas"],
                        set(params["scope"]) | set(row["installed"] or ())):
                continue
            with self._guard:
                now = self.store.get_template(row["key"])
                if (now is None or now["status"] != "ready" or now["dbname"] != row["dbname"]
                        or not self.pg.exists(row["dbname"])):  # gone meanwhile (the other lane's gc)
                    continue
                self.store.put_template(key, row["dbname"], project_id, "ready", installed=row["installed"],
                                        snapshot={name: str(rev.path) for name, rev in snapshot.revs.items()},
                                        tree=str(tree), params=params, carried_from=row["key"])
                if pin:
                    self._pins[row["dbname"]] += 1
            moved = ", ".join(f"{name}@{sha[:8]}" for name, sha in sorted(old["shas"].items())
                              if params["shas"].get(name) != sha)
            return Template(key, row["dbname"], row["installed"],
                            [f"template carried over from {moved} (the Odoo update touches nothing in this scope)"])
        return None

    def ensure_head(self, *, project_id: int, env: OdooEnv, snapshot: Snapshot, tree: Path,
                    roots: list[str], scope: list[str], index: dict[str, ModuleInfo], logdir: Path,
                    cancel: threading.Event, on_build=None, lane: Lane | None = None,
                    pin: bool = False) -> HeadTemplate:
        """A fresh install of `roots` from `tree` (no tests), reused while the files of the tree's
        modules in scope stay the same, roots and the in-tree modules they depend on (submodules,
        a `modules =` subset). `on_build()` is called before building. A failed install is not kept."""
        in_tree = sorted(m for m in set(roots) | set(scope) if m in index and index[m].path.is_relative_to(tree))
        key = template_key(env.version, snapshot.shas(), tree_key(tree, in_tree, index), scope, env.demo,
                           kind="head")

        def ready() -> HeadTemplate | None:
            row = self.store.get_template(key)
            if row and row["status"] == "ready" and self.pg.exists(row["dbname"]):
                self.store.touch_template(key)
                return HeadTemplate(key, row["dbname"], row["installed"], row["events"])
            return None

        def build(stop: BuildStop) -> tuple[HeadTemplate, bool]:
            if on_build is not None:
                on_build()
            return self._build_head(key, project_id, env, snapshot, tree, roots, logdir, stop, lane), False

        return self._one_build(key, lane, cancel, ready, build, pin)

    def _build_head(self, key, project_id, env, snapshot, tree, roots, logdir, cancel, lane) -> HeadTemplate:
        tmp, final = self._names(key)
        started = time.monotonic()
        result, events, strays = self._install(tmp, final, env, roots, logdir, cancel, lane)
        stored = {"events": events, "strays": strays, "log": str(logdir / "template.log")}
        if result.timed_out or result.returncode != 0:
            self.pg.drop(tmp)
            self.store.put_template(key, final, project_id, "failed", kind="head", events=stored,
                                    error=install_error([e for e in events if e["event"] == "log_error"]))
            return HeadTemplate(key, None, [], stored, result.returncode, result.timed_out)
        installed = self.pg.installed_modules(tmp)
        self.pg.rename(tmp, final)
        self.store.put_template(key, final, project_id, "ready", installed=installed,
                                snapshot={name: str(rev.path) for name, rev in snapshot.revs.items()},
                                tree=str(tree), build_seconds=time.monotonic() - started, kind="head",
                                events=stored)
        self.gc()
        return HeadTemplate(key, final, installed, stored)

    def _names(self, key: str) -> tuple[str, str]:
        """(build database, template database) for `key`, tagged with this data dir."""
        tag = namespace(self.cfg.data_dir)
        return f"odooci_tmp_{tag}_{key}", f"odooci_tpl_{tag}_{key}"

    def _install(self, tmp: str, final: str, env: OdooEnv, roots: list[str], logdir: Path,
                 cancel: threading.Event, lane: Lane | None = None) -> tuple:
        """`-i roots` into a new `tmp` database, no tests: (result, error/warning events, printed
        tracebacks). Cancelling drops `tmp` and raises RunCancelled. A background `lane` builds niced, with
        its longer timeout."""
        self.pg.drop(tmp)
        self.pg.drop(final)
        events: list[dict] = []
        result = run_odoo(env, odoo_args(env, db=tmp, logfile=logdir / "template.log", install=roots),
                          logdir / "template.events",
                          on_event=lambda ev: events.append(ev) if ev["event"] in ("log_error", "log_warning")
                          else None,
                          cancel=cancel, timeout=lane.timeout(self.cfg.run_timeout) if lane else self.cfg.run_timeout,
                          stdout=logdir / "template.out", low_priority=bool(lane and lane.niced))
        if result.cancelled:
            self.pg.drop(tmp)
            if isinstance(cancel, BuildStop) and cancel.yielded():
                raise BuildYielded()
            raise RunCancelled()
        return result, events, [block for block, _ in stray_blocks(logdir / "template.out")]

    def _build(self, key, project_id, env, snapshot, tree, roots, logdir, cancel, params=None,
               lane: Lane | None = None) -> Template:
        tmp, final = self._names(key)
        log = logdir / "template.log"
        started = time.monotonic()
        result, events, strays = self._install(tmp, final, env, roots, logdir, cancel, lane)
        if result.timed_out or result.returncode != 0:
            self.pg.drop(tmp)
            first = install_error([ev for ev in events if ev["event"] == "log_error"])
            self.store.put_template(key, final, project_id, "failed", error=first)
            reason = "timed out" if result.timed_out else f"exit {result.returncode}"
            raise TemplateError(f"installing {', '.join(roots)} at the base revision failed ({reason}): "
                                f"{first}. Log: {log}")
        installed = self.pg.installed_modules(tmp)
        self.pg.rename(tmp, final)
        self.store.put_template(key, final, project_id, "ready", installed=installed,
                                snapshot={name: str(rev.path) for name, rev in snapshot.revs.items()},
                                tree=str(tree), build_seconds=time.monotonic() - started, params=params)
        self.gc()
        warnings = install_warnings(events, strays)
        return Template(key, final, installed, warnings)

    def gc(self) -> list[str]:
        """Keep the `max_templates` most recently used base template databases and `MAX_HEAD_TEMPLATES`
        head ones per project (databases, not rows: a carried-over row shares its database); per kept
        database only its newest row. Failed rows go after a day (they only cache the failure). A pinned
        database (a run has yet to clone it) stays, with its rows. The source exports no row names go too,
        outside the guard (that gc skips the folders being written; a run's own exports are pinned)."""
        with self._guard:
            dropped, keep = self._gc()
        self.sources.gc(keep)
        return dropped

    def _gc(self) -> tuple[list[str], set[Path]]:
        rows = self.store.list_templates()  # most recent first
        ready = [t for t in rows if t["status"] == "ready"]
        groups = [[t for t in ready if t["kind"] is None]] + [
            [t for t in ready if t["kind"] == "head" and t["project_id"] == pid]
            for pid in sorted({t["project_id"] for t in ready if t["kind"] == "head"})]
        keep_rows: set[str] = set()
        keep_dbs: set[str] = set()
        for group, limit in zip(groups, [self.cfg.max_templates] + [MAX_HEAD_TEMPLATES] * (len(groups) - 1)):
            newest: dict[str, str] = {}
            for t in group:
                newest.setdefault(t["dbname"], t["key"])
            for dbname in list(newest)[:limit]:
                keep_dbs.add(dbname)
                keep_rows.add(newest[dbname])
        dropped = []
        for template in ready:
            if template["key"] in keep_rows or template["dbname"] in self._pins:
                continue
            self.store.delete_template(template["key"])
            if template["dbname"] not in keep_dbs and template["dbname"] not in dropped:
                self.pg.drop(template["dbname"])
                dropped.append(template["dbname"])
        stale = time.time() - 86400
        for template in rows:
            if template["status"] == "failed" and (template["last_used_at"] or template["created_at"]) < stale:
                self.store.delete_template(template["key"])
        keep: set[Path] = set()
        for template in self.store.list_templates():
            keep |= {Path(p) for p in (template["snapshot"] or {}).values()}
            if template["tree"]:
                keep.add(Path(template["tree"]))
        return dropped, keep
