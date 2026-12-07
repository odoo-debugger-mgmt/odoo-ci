"""Daily `git fetch` of the configured sources and of active projects' base branches."""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from ..config import Config
from ..errors import OdooCiError
from ..gitutil import fetch, merge_base
from ..project import resolve_project
from ..store import Store
from .fetchjob import FetchJobs, fetch_error_text

_logger = logging.getLogger(__name__)


class Fetcher:
    def __init__(self, cfg: Config, store: Store, sources, jobs: FetchJobs, check_every: float = 900, scheduler=None):
        self.cfg = cfg
        self.store = store
        self.sources = sources
        self.jobs = jobs
        self.check_every = check_every
        self.scheduler = scheduler

    def start(self) -> None:
        threading.Thread(target=self._loop, name="odoo-ci-fetcher", daemon=True).start()

    def _loop(self) -> None:
        while True:
            try:
                self.tick(time.time())
            except Exception:
                _logger.exception("daily fetch failed")
            time.sleep(self.check_every)

    def tick(self, now: float) -> bool:
        last = float(self.store.get_meta("last_fetch") or 0)
        if now - last < self.cfg.fetch_interval_hours * 3600:
            return False
        self.jobs.run_if_idle()  # None while a job runs: it records its own sources when it ends
        results: dict[str, str] = {}
        for project in self.store.active_projects():
            key = f"project/{project['name']}"
            try:
                resolved = resolve_project(Path(project["root"]), self.cfg)
                fetch(resolved.root, resolved.base_ref, timeout=self.cfg.fetch_timeout_minutes * 60)
                results[key] = "ok"
            except OdooCiError as e:
                results[key] = fetch_error_text(e)
                continue
            if self.scheduler is None:
                continue
            try:  # its own result: a failure here is not the fetch's, and must not stop the tick
                base = merge_base(resolved.root, "HEAD", resolved.base_ref)
                snapshot = self.sources.current(resolved.version, low_priority=True).shas()  # beside runs
                self.scheduler.ensure_baseline(project["id"], str(resolved.root), snapshot, base,
                                               resolved.version)
            except Exception as e:
                _logger.exception("could not queue a baseline for %s", project["name"])
                results[f"baseline/{project['name']}"] = str(e) or repr(e)
        self.jobs.record(results, now)
        return True
