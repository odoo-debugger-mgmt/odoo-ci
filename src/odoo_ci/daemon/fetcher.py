"""Daily `git fetch` of the configured sources and of active projects' base branches."""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from ..config import Config
from ..errors import OdooCiError
from ..gitutil import fetch
from ..project import resolve_project
from ..store import Store

_logger = logging.getLogger(__name__)


class Fetcher:
    def __init__(self, cfg: Config, store: Store, sources, check_every: float = 900):
        self.cfg = cfg
        self.store = store
        self.sources = sources
        self.check_every = check_every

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
        results = self.sources.fetch_all()
        for project in self.store.active_projects():
            key = f"project/{project['name']}"
            try:
                resolved = resolve_project(Path(project["root"]), self.cfg)
                fetch(resolved.root, resolved.base_ref)
                results[key] = "ok"
            except OdooCiError as e:
                results[key] = str(e)
        self.store.set_meta("last_fetch", str(now))
        self.store.set_meta("last_fetch_results", json.dumps(results))
        return True
