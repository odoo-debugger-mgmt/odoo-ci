"""`python -m odoo_ci.daemon`: the background service the CLI talks to."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime

import uvicorn

from ..client import spawn_daemon
from ..config import background_allowed, load_config
from ..pgdb import PgAdmin, namespace
from ..runner import Runner, code_key
from ..sources import SourceManager
from ..store import Store
from ..templates import TemplateManager
from .app import create_app
from .executor import Executor, startup_cleanup
from .fetcher import Fetcher
from .fetchjob import FetchJobs
from .scheduler import Scheduler


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    store = Store(cfg.data_dir / "odoo-ci.sqlite")
    jobs = FetchJobs(cfg, store)  # marks a stale running job before anything reads it
    pg = PgAdmin(cfg.postgres, cfg.data_dir / "odoo")
    logging.getLogger("odoo_ci").info("startup cleanup: %s", startup_cleanup(store, pg, namespace(cfg.data_dir)))
    sources = SourceManager(cfg)
    runner = Runner(cfg, store, sources, TemplateManager(cfg, store, pg, sources), pg)
    code_key()  # the code this daemon runs, hashed now: a reinstall while it runs must not relabel its results
    scheduler = Scheduler(cfg, store, sources)
    executor = Executor(store, runner, on_finished=scheduler.after_run,
                        may_run_background=lambda: background_allowed(cfg, datetime.now(),
                                                                       store.last_interactive_activity()))
    scheduler.wake = executor.wake
    executor.start()
    Fetcher(cfg, store, sources, jobs, scheduler=scheduler).start()
    state = cfg.data_dir / "daemon.json"
    state.write_text(json.dumps({"pid": os.getpid(), "port": cfg.daemon_port}))
    app = create_app(cfg, store, executor, sources, jobs)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cfg.daemon_port, log_level="warning"))
    app.state.stop = lambda: setattr(server, "should_exit", True)  # /shutdown: no signal, the code below runs
    try:
        server.run()
    finally:
        executor.stop()
        state.unlink(missing_ok=True)
    if app.state.restart:  # `odoo-ci daemon restart`: the port is free now
        logging.getLogger("odoo_ci").info("restarting")
        spawn_daemon(cfg.data_dir)


if __name__ == "__main__":
    main()
