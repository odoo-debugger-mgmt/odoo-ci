"""Template databases: the project's scope installed once at the base revision, then cloned."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .errors import RunCancelled, TemplateError
from .fingerprint import last_line, result_fingerprint
from .odoo_cmd import OdooEnv, odoo_args
from .pgdb import PgAdmin
from .sources import Snapshot, SourceManager
from .store import Store
from .worker import run_odoo, stray_tracebacks


@dataclass(frozen=True)
class Template:
    key: str
    dbname: str
    installed: list[str]
    warnings: list[str]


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
                 demo: bool | None) -> str:
    payload = json.dumps({"format": 1, "version": version, "sources": shas, "client": content_key,
                          "scope": sorted(scope), "demo": demo}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


class TemplateManager:
    def __init__(self, cfg: Config, store: Store, pg: PgAdmin, sources: SourceManager):
        self.cfg = cfg
        self.store = store
        self.pg = pg
        self.sources = sources

    def ensure(self, *, project_id: int, env: OdooEnv, snapshot: Snapshot, content_key: str,
               tree: Path, roots: list[str], scope: list[str], logdir: Path,
               cancel: threading.Event, on_build=None) -> Template:
        """The template for this key: reused when ready, else built (`on_build()` is called first)."""
        key = template_key(env.version, snapshot.shas(), content_key, scope, env.demo)
        row = self.store.get_template(key)
        if row and row["status"] == "ready" and self.pg.exists(row["dbname"]):
            self.store.touch_template(key)
            return Template(key, row["dbname"], row["installed"], [])
        if on_build is not None:
            on_build()
        return self._build(key, project_id, env, snapshot, tree, roots, logdir, cancel)

    def _build(self, key, project_id, env, snapshot, tree, roots, logdir, cancel) -> Template:
        tmp, final = f"odooci_tmp_{key}", f"odooci_tpl_{key}"
        self.pg.drop(tmp)
        self.pg.drop(final)
        log = logdir / "template.log"
        events: list[dict] = []
        started = time.monotonic()
        result = run_odoo(env, odoo_args(env, db=tmp, logfile=log, install=roots),
                          logdir / "template.events",
                          on_event=lambda ev: events.append(ev) if ev["event"] in ("log_error", "log_warning")
                          else None,
                          cancel=cancel, timeout=self.cfg.run_timeout, stdout=logdir / "template.out")
        if result.cancelled:
            self.pg.drop(tmp)
            raise RunCancelled()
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
                                tree=str(tree), build_seconds=time.monotonic() - started)
        self.gc()
        warnings = install_warnings(events, stray_tracebacks(logdir / "template.out"))
        return Template(key, final, installed, warnings)

    def gc(self) -> list[str]:
        ready = [t for t in self.store.list_templates() if t["status"] == "ready"]
        dropped = []
        for template in ready[self.cfg.max_templates:]:
            self.pg.drop(template["dbname"])
            self.store.delete_template(template["key"])
            dropped.append(template["dbname"])
        keep: set[Path] = set()
        for template in self.store.list_templates():
            keep |= {Path(p) for p in (template["snapshot"] or {}).values()}
            if template["tree"]:
                keep.add(Path(template["tree"]))
        self.sources.gc(keep)
        return dropped
