"""HTTP API of the daemon (127.0.0.1 only). The CLI is its client."""
from __future__ import annotations

import json
import os
import signal
import threading
import time
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from .. import __version__
from ..config import Config
from ..errors import OdooCiError
from ..gitutil import merge_base, repo_root
from ..memory import available_gb
from ..project import resolve_project
from ..runner import MODES, ON_BASE_MODES, screenshots_for
from ..store import FOREGROUND, Store
from .scheduler import find_reference

DASHBOARD = Path(__file__).parent.parent / "dashboard.html"  # served at /: odoo-ci dashboard


class RunCreate(BaseModel):
    repo: str
    mode: str = "fast"
    modules: list[str] = []
    tags: str | None = None
    from_run: int | None = None
    committed: bool = False
    reuse: bool = True  # False: run even when an earlier run had the same inputs
    # a baseline while the project's background baseline runs (two-lanes spec): "replace" cancels it,
    # "keep" (and no value: an older CLI) queues nothing, the running one gives the labels
    on_running: Literal["replace", "keep"] | None = None
    # internal (scripts/measure_two_lanes.py): queue a baseline as the scheduler does, in the background lane
    background: bool = False


class Shutdown(BaseModel):
    when_idle: bool = False  # after the running run (and a running fetch); no queued run starts
    restart: bool = False  # then start a new daemon (new code, new config)


def terminate() -> None:
    """Without a server to stop (__main__ sets `app.state.stop`): a signal. uvicorn re-raises it after
    its shutdown; only a host that handles it (as __main__ does) runs its code after `uvicorn.run`."""
    os.kill(os.getpid(), signal.SIGTERM)


def create_app(cfg: Config, store: Store, executor, sources, jobs) -> FastAPI:
    app = FastAPI(title="odoo-ci", version=__version__)
    app.state.restart = False  # read by __main__ once the server stopped
    app.state.stop = terminate  # __main__: the uvicorn server's should_exit
    started_at = time.time()

    @app.exception_handler(OdooCiError)
    async def user_error(_request, exc: OdooCiError):
        content = {"detail": str(exc)}
        if exc.hint:
            content["hint"] = exc.hint
        return JSONResponse(status_code=400, content=content)

    def run_or_404(run_id: int) -> dict:
        run = store.get_run(run_id)
        if run is None:
            raise HTTPException(404, f"run {run_id} not found")
        return run

    @app.get("/health")
    def health():
        lanes = executor.lanes_status()
        lanes[FOREGROUND]["last_active"] = store.foreground_last_active(time.time())
        return {"ok": True, "version": __version__, "pid": os.getpid(), "started_at": started_at,
                "ssh_agent": "SSH_AUTH_SOCK" in os.environ, "lanes": lanes,
                "memory": {"available_gb": available_gb(), "min_gb": cfg.background_min_available_gb,
                           "stop_gb": cfg.background_stop_available_gb}}

    @app.post("/runs")
    def create_run(body: RunCreate):
        if body.mode not in MODES:
            raise HTTPException(400, f"mode must be one of {', '.join(MODES)}")
        if body.mode == "module" and not body.modules:
            raise HTTPException(400, "mode 'module' needs at least one module")
        if body.mode == "tags" and not body.tags:
            raise HTTPException(400, "mode 'tags' needs tags")
        if body.mode in ("failed", "basecheck") and (body.from_run is None
                                                     or store.get_run(body.from_run) is None):
            raise HTTPException(400, f"mode '{body.mode}' needs an existing from_run")
        if body.committed and body.mode in ON_BASE_MODES:
            raise HTTPException(400, "--committed does not apply to base-branch runs")
        if body.background and body.mode != "baseline":
            raise HTTPException(400, "only a baseline runs in the background lane")
        project = resolve_project(Path(body.repo), cfg)
        project_id = store.upsert_project(project.root, project.name, project.version)
        args = body.model_dump(exclude={"on_running", "background"})
        args["repo"] = str(project.root)
        if body.background:
            pending = store.pending_baseline(project_id)
            if pending is not None:
                raise HTTPException(409, f"a baseline is already {pending['status']} for this project: run {pending['id']}")
            args["background"] = True
            run_id = store.create_run(project_id, body.mode, args)
            executor.wake()
            return {"run_id": run_id}
        if body.mode == "baseline":
            return executor.ask_baseline(project_id, body.on_running,
                                         lambda: store.create_run(project_id, body.mode, args))
        run_id = store.create_run(project_id, body.mode, args)
        executor.wake()
        return {"run_id": run_id}

    @app.get("/", response_class=HTMLResponse)
    def dashboard():
        return HTMLResponse(DASHBOARD.read_text())

    @app.get("/projects")
    def list_projects():
        return {"projects": store.list_projects()}

    @app.get("/runs")
    def list_runs(repo: str | None = None, limit: int = 20):
        wanted = os.path.normpath(repo) if repo else None
        known = next((p["root"] for p in store.list_projects()
                      if wanted and wanted in (os.path.normpath(p["root"]), os.path.realpath(p["root"]))), None)
        if not repo:
            root = None
        elif known is not None:
            root = Path(known)  # a known project, even when its folder is gone (a deleted worktree)
        else:
            root = repo_root(Path(repo))
        return {"runs": store.list_runs(root, limit)}

    @app.get("/runs/{run_id}")
    def get_run(run_id: int):
        return run_or_404(run_id)

    @app.get("/runs/{run_id}/results")
    def run_results(run_id: int, status: str | None = None, label: str | None = None):
        run_or_404(run_id)
        statuses = [s for s in (status or "").split(",") if s] or None
        return {"results": store.results(run_id, statuses, label)}

    @app.get("/results/{result_id}")
    def result_detail(result_id: int):
        result = store.result(result_id)
        if result is None:
            raise HTTPException(404, f"result {result_id} not found")
        result["screenshots"] = screenshots_for(cfg, result)
        return result

    @app.post("/runs/{run_id}/cancel")
    def cancel(run_id: int):
        run_or_404(run_id)
        return {"cancelled": executor.cancel(run_id)}

    @app.post("/runs/{run_id}/rerun-failed")
    def rerun_failed(run_id: int):
        run = run_or_404(run_id)
        args = {"repo": run["project_root"], "mode": "failed", "modules": [], "tags": None,
                "from_run": run_id, "committed": bool(run["args"].get("committed"))}
        new_id = store.create_run(run["project_id"], "failed", args)
        executor.wake()
        return {"run_id": new_id}

    @app.get("/baseline")
    def baseline_status(repo: str):
        project = resolve_project(Path(repo), cfg)
        known = store.find_project(project.root)  # read only: no "used" mark, no source export
        base = merge_base(project.root, "HEAD", project.base_ref)
        snapshot = sources.current_shas(project.version)
        return {"project": project.name, "base_ref": project.base_ref, "base_sha": base,
                "snapshot": snapshot,
                "baseline": find_reference(cfg, store, known["id"], project.version, snapshot, base)
                if known else None,
                "pending": store.pending_baseline(known["id"]) if known else None}

    @app.get("/sources")
    def sources_status():
        raw = store.get_meta("last_fetch_results")
        return {"versions": sources.status(), "last_fetch": store.get_meta("last_fetch"),
                "last_fetch_results": json.loads(raw) if raw else None, "fetch": jobs.current()}

    @app.post("/sources/fetch")
    def sources_fetch():
        job, started = jobs.start()
        return {"fetch": job, "started": started}

    @app.get("/sources/fetch")
    def sources_fetch_status():
        return {"fetch": jobs.current()}

    @app.post("/shutdown")
    def shutdown(body: Shutdown | None = None):
        body = body or Shutdown()
        app.state.restart = body.restart
        if body.when_idle:
            def no_fetch() -> bool:
                return (jobs.current() or {}).get("state") != "running"

            running = executor.stop_when_idle(no_fetch, lambda: threading.Timer(0.2, app.state.stop).start())
        else:
            running = executor.running()
            threading.Timer(0.2, app.state.stop).start()
        fetching = (jobs.current() or {}).get("state") == "running"
        return {"ok": True, "when_idle": body.when_idle, "restart": body.restart, "running": running,
                "fetching": fetching, "pid": os.getpid(), "running_runs": executor.running_all()}

    return app
