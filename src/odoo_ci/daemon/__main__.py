"""`python -m odoo_ci.daemon`: the background service the CLI talks to."""
from __future__ import annotations

import json
import logging
import os
import signal
import time
from datetime import datetime

import uvicorn

from ..client import spawn_daemon
from ..config import background_gate, load_config
from ..lanes import make_lanes
from ..memory import MemoryGuard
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

STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)  # `kill <pid>`, Ctrl-C


class Signalled(SystemExit):
    def __init__(self, signum: int):
        super().__init__(128 + signum)  # the shell's code, should it escape
        self.signum = signum


def _on_signal(signum: int, _frame) -> None:
    """uvicorn handles SIGTERM and SIGINT while it serves; once it has shut down it raises the signal
    again for the handler it found, this one: `main`'s `finally` then cleans up as after /shutdown.
    (Without it the default action would end the process there, skipping that cleanup.)"""
    raise Signalled(signum)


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
    executor = Executor(store, runner, on_finished=scheduler.after_run, lanes=make_lanes(cfg),
                        background_gate=lambda: background_gate(cfg, datetime.now(),
                                                                store.foreground_last_active(time.time())),
                        memory=MemoryGuard(cfg.background_min_available_gb, cfg.background_stop_available_gb))
    scheduler.wake = executor.wake
    state = cfg.data_dir / "daemon.json"
    for sig in STOP_SIGNALS:
        signal.signal(sig, _on_signal)
    signalled = None
    try:
        executor.start()
        Fetcher(cfg, store, sources, jobs, scheduler=scheduler).start()
        state.write_text(json.dumps({"pid": os.getpid(), "port": cfg.daemon_port}))
        app = create_app(cfg, store, executor, sources, jobs)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cfg.daemon_port, log_level="warning"))
        app.state.stop = lambda: setattr(server, "should_exit", True)  # /shutdown: no signal
        server.run()
    except Signalled as e:
        signalled = e.signum
    finally:  # one cleanup for /shutdown and a signal: Odoo, Chrome and git run in their own sessions
        for sig in STOP_SIGNALS:
            signal.signal(sig, signal.SIG_DFL)  # a signal during the cleanup ends the daemon at once
        jobs.stop()  # kills a running fetch: git and ssh
        executor.stop()  # cancels the running run: its Odoo process groups are killed
        state.unlink(missing_ok=True)
    if signalled is not None:
        logging.getLogger("odoo_ci").info("stopped by %s", signal.Signals(signalled).name)
        signal.raise_signal(signalled)  # the daemon ends the way that signal ends a process
    if app.state.restart:  # `odoo-ci daemon restart`: the port is free now
        logging.getLogger("odoo_ci").info("restarting")
        spawn_daemon(cfg.data_dir)


if __name__ == "__main__":
    main()
