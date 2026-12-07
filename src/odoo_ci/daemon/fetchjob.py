"""The one background `git fetch` job over the configured sources; the daily tick and the API share it."""
from __future__ import annotations

import copy
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import gitutil
from ..config import Config, SourceRepo
from ..errors import GitTimeout
from ..store import Store

_logger = logging.getLogger(__name__)
_PROJECT_GROUP = ("project/", "baseline/")


def fetch_error_text(e: BaseException) -> str:
    """What a failed fetch says: the message, plus the hint when the error has one."""
    text = str(e) or repr(e)
    hint = getattr(e, "hint", None)
    return f"{text} — {hint}" if hint else text


def _is_project(key: str) -> bool:
    return key.startswith(_PROJECT_GROUP)


class FetchJobs:
    def __init__(self, cfg: Config, store: Store, fetch=gitutil.fetch):
        self.cfg = cfg
        self.store = store
        self._fetch = fetch
        self._lock = threading.Lock()
        self._stopping = False  # stop(): nothing more is recorded
        raw = store.get_meta("fetch_job")
        self._job: dict | None = json.loads(raw) if raw else None
        if self._job and self._job["state"] == "running":
            self._job["state"] = "interrupted"
            self._job["finished_at"] = time.time()
            self._save()

    def current(self) -> dict | None:
        with self._lock:
            return copy.deepcopy(self._job)

    def start(self) -> tuple[dict, bool]:
        """The running job and False, or a new job running in a background thread and True."""
        with self._lock:
            if self._running():
                return copy.deepcopy(self._job), False
            job = self._new_job("api")
            snapshot = copy.deepcopy(job)
        threading.Thread(target=self._run, args=(job,), name="odooci-fetch", daemon=True).start()
        return snapshot, True

    def run_if_idle(self) -> dict | None:
        """Run a new job in this thread and return it finished; None when a job is running."""
        with self._lock:
            if self._running():
                return None
            job = self._new_job("daily")
        self._run(job)
        return self.current()

    def stop(self) -> None:
        """The daemon is stopping: kill the running fetches (git outlives the daemon otherwise), start
        no other and record nothing more. A job left `running` is `interrupted` for the next daemon,
        as after a crash: a killed fetch did not fail."""
        with self._lock:
            self._stopping = True
        gitutil.stop_remote_git()

    def record(self, results: dict[str, str], now: float) -> None:
        """Store `results` as the last fetch: a group (sources, or projects) replaces its whole earlier group."""
        with self._lock:
            if self._stopping:
                return
            old = json.loads(self.store.get_meta("last_fetch_results") or "{}")
            groups = {_is_project(key) for key in results}
            merged = {k: v for k, v in old.items() if _is_project(k) not in groups}
            merged.update(results)
            self.store.set_meta("last_fetch_results", json.dumps(merged))
            self.store.set_meta("last_fetch", str(now))

    def _running(self) -> bool:
        return bool(self._job) and self._job["state"] == "running"

    def _save(self) -> None:
        if not self._stopping:
            self.store.set_meta("fetch_job", json.dumps(self._job))

    def _new_job(self, origin: str) -> dict:
        """Called with the lock held."""
        self._job = {
            "id": (self._job["id"] if self._job else 0) + 1, "state": "running", "origin": origin,
            "started_at": time.time(), "finished_at": None,
            "sources": {key: {"state": "pending", "error": None, "seconds": None} for key in self._targets()},
            "results": {},
        }
        self._save()
        return self._job

    def _targets(self) -> dict[str, SourceRepo]:
        return {f"{version}/{name}": src for version, vc in self.cfg.versions.items()
                for name, src in vc.sources.items()}

    def _run(self, job: dict) -> None:
        try:
            groups: dict[str, list[tuple[str, SourceRepo]]] = {}
            for key, src in self._targets().items():
                groups.setdefault(_group_key(src.path), []).append((key, src))
            with ThreadPoolExecutor(max_workers=self.cfg.fetch_parallel) as pool:
                for future in [pool.submit(self._fetch_group, job, items) for items in groups.values()]:
                    future.result()
        except Exception:
            _logger.exception("fetch job %s failed", job["id"])
        finally:
            with self._lock:
                job["results"] = {key: "ok" if s["state"] == "ok" else s["error"]
                                  for key, s in job["sources"].items() if s["state"] in ("ok", "failed", "timed out")}
                job["state"] = "finished"
                job["finished_at"] = time.time()
                self._save()
                results, now = dict(job["results"]), job["finished_at"]
            self.record(results, now)

    def _fetch_group(self, job: dict, items: list[tuple[str, SourceRepo]]) -> None:
        for key, src in items:
            self._set(job, key, state="fetching")
            started = time.monotonic()
            try:
                self._fetch(src.path, src.branch, timeout=self.cfg.fetch_timeout_minutes * 60)
                outcome = {"state": "ok"}
            except GitTimeout as e:
                outcome = {"state": "timed out", "error": fetch_error_text(e)}
            except Exception as e:
                outcome = {"state": "failed", "error": fetch_error_text(e)}
            self._set(job, key, seconds=time.monotonic() - started, **outcome)

    def _set(self, job: dict, key: str, **fields) -> None:
        with self._lock:
            job["sources"][key].update(fields)
            self._save()


def _group_key(path: Path) -> str:
    """Worktrees of one repository share a git directory; their fetches must not run at once."""
    try:
        out = gitutil.git(path, "rev-parse", "--git-common-dir")  # relative to `path` on git < 2.31 and in the main tree
        return str((path / out).resolve())
    except Exception:
        return str(path.resolve())
