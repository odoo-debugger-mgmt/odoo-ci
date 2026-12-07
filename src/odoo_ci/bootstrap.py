"""odoo-ci bootstrap: runs INSIDE the project's venv in place of odoo-bin.

    python bootstrap.py --odoo-src DIR --events FILE -- <odoo-bin arguments>

Patches Odoo's test result class and adds a root logging handler, then runs Odoo's CLI.
Writes one JSON object per line to FILE:

  {"event": "start", "test": id, "ts": float}
  {"event": "result", "test": id, "module": str|null, "klass": str|null, "method": str|null,
   "status": "pass"|"fail"|"error"|"skip", "duration": float, "message": str|null,
   "traceback": str|null, "queries": int}   (`queries`: SQL queries the test ran, from startTest to
   stopTest; absent for errors with no startTest, such as a failing setUpClass)
  {"event": "log_error", "logger": str, "level": str, "message": str, "traceback": str|null,
   "test": id|null}   (ERROR/CRITICAL records, and records below WARNING with a traceback)
  {"event": "log_warning", "logger": str, "level": str, "message": str, "traceback": str|null,
   "test": id|null}   (WARNING records: runbot turns the build yellow on any)
  {"event": "stray", "traceback": str, "test": id|null}   (an exception that ended a thread, or that
   could not be raised, which Python would print: header line, then the traceback)
  {"event": "trace", "test": id, "functions": [[path, qualname], ...]}   (with ODOOCI_TRACE_ROOTS: the client
   functions the test reached, path relative to its root's parent; Python 3.12+)
  {"event": "notice", "message": str}   (something the run should say, e.g. why it cannot trace)
  {"event": "exit", "code": int}

Standard library only: this file must not import odoo_ci or any third-party package at
module level.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import threading
import time
import traceback
import unittest

RANK = {"pass": 0, "skip": 1, "fail": 2, "error": 3}
TEST_REPORT_FORMAT = "%s: %s\n%s"  # OdooTestResult.logError: already reported as a result
IGNORED_LOG_FORMATS = {  # Odoo's summaries of test results already reported one by one
    "%s when loading database %r",  # end of run
    "Module %s: %d failures, %d errors of %d tests",  # at_install, per module (16.0-19.0)
    "At least one test failed when loading the modules.",  # at_install, end of loading
}
MAX_MESSAGE = 4000  # chars of a logged message kept in an event
HOLDER = re.compile(r"^(?P<method>\w+) \((?P<path>[\w.]+)\)")

CURRENT: list = [None]  # id of the running test; Odoo runs tests one at a time


def parse_test_id(test_id: str) -> dict:
    holder = HOLDER.match(test_id)
    if holder:
        parts = holder["path"].split(".")
        module = parts[2] if len(parts) > 2 and parts[:2] == ["odoo", "addons"] else None
        return {"module": module, "klass": parts[-1], "method": holder["method"]}
    parts = test_id.split(" ")[0].split(".")
    if len(parts) >= 4 and parts[:2] == ["odoo", "addons"]:
        return {"module": parts[2], "klass": parts[-2], "method": parts[-1]}
    return {"module": None, "klass": None, "method": None}


class Emitter:
    def __init__(self, path: str):
        self._fh = open(path, "a", encoding="utf-8")  # noqa: SIM115 - closed in close()
        self._lock = threading.Lock()
        self.closed = False

    def emit(self, **event) -> bool:
        """Write one event; False once closed (a thread dying at interpreter shutdown)."""
        line = json.dumps(event, default=str)
        with self._lock:
            if self.closed:
                return False
            self._fh.write(line + "\n")
            self._fh.flush()
        return True

    def close(self) -> None:
        with self._lock:
            self.closed = True
            self._fh.close()


def _root_test(test):
    while getattr(test, "test_case", None) is not None:  # unittest _SubTest
        test = test.test_case
    return test


def _traceback(err) -> str:
    return "".join(traceback.format_exception(*err))


def _message(err) -> str:
    return traceback.format_exception_only(err[0], err[1])[-1].strip()


class Tracer:
    """Which client functions each test reaches (spec §8): a `sys.monitoring` PY_START/PY_RESUME
    callback that records code under `roots` and disables itself per code object, re-armed at each
    test start. Calls made outside any test (setUpClass) count toward the next test; threads (an
    HttpCase server) toward the running one. Unarmed (`armed=False`), it records nothing until
    `arm()`: the registry load before the first test suite is no test's."""
    TOOLS = (4, 3)  # 0-2 and 5 are named by sys.monitoring (debugger, coverage, profiler, optimizer)

    def __init__(self, roots: list[str], armed: bool = True):
        # Odoo resolves its addons paths (realpath): a root behind a symlink must match the real files
        self.roots = {os.path.realpath(r).rstrip(os.sep) + os.sep: os.path.dirname(os.path.realpath(r).rstrip(os.sep))
                      for r in roots}
        self.hits: set[tuple[str, str]] = set()
        self._lock = threading.Lock()
        self.armed = armed
        self.tool: int | None = None

    def install(self) -> bool:
        """Whether a monitoring tool id was free (another tool may hold them all)."""
        mon = sys.monitoring
        for tool in self.TOOLS:
            try:
                mon.use_tool_id(tool, "odoo-ci")
            except ValueError:
                continue
            self.tool = tool
            for event in (mon.events.PY_START, mon.events.PY_RESUME):
                mon.register_callback(tool, event, self._on_start)
            mon.set_events(tool, mon.events.PY_START | mon.events.PY_RESUME)
            return True
        return False

    def uninstall(self) -> None:
        if self.tool is None:
            return
        mon = sys.monitoring
        mon.set_events(self.tool, 0)
        for event in (mon.events.PY_START, mon.events.PY_RESUME):
            mon.register_callback(self.tool, event, None)
        mon.free_tool_id(self.tool)

    def disarm(self) -> None:
        """Between suites (at_install: the next module installs): record nothing."""
        with self._lock:
            self.armed, self.hits = False, set()

    def arm(self) -> None:
        """The tests start: record from now on (what ran before is forgotten, and runs again)."""
        if not self.armed:
            with self._lock:
                self.armed, self.hits = True, set()
            sys.monitoring.restart_events()

    def _on_start(self, code, offset):
        if not self.armed:
            return sys.monitoring.DISABLE  # re-enabled by arm()
        filename = code.co_filename
        for root, base in self.roots.items():
            if filename.startswith(root):
                with self._lock:
                    self.hits.add((os.path.relpath(filename, base), code.co_qualname))
                break
        return sys.monitoring.DISABLE

    def begin(self) -> None:
        sys.monitoring.restart_events()

    def end(self) -> list[list[str]]:
        with self._lock:
            hits, self.hits = sorted(self.hits), set()
        return [list(hit) for hit in hits]


def install_hooks(result_cls, emitter: Emitter, tracer: Tracer | None = None, queries=None) -> None:
    """`queries`: a callable returning Odoo's query counter; results then say how many the test ran."""
    state: dict[str, dict] = {}
    orig = {name: getattr(result_cls, name)
            for name in ("startTest", "stopTest", "addError", "addFailure", "addSkip")}

    def record(result, test, status, message, tb):
        test_id = _root_test(test).id()
        entry = state.get(test_id)
        if entry is None:
            if isinstance(test, unittest.TestCase):
                return  # a result that never started this test (see below)
            # setUpClass / tearDownClass / setUpModule (_ErrorHolder): no startTest for these
            emitter.emit(event="result", test=test_id, status=status, duration=0.0,
                         message=message, traceback=tb, **parse_test_id(test_id))
            return
        if entry["result"] is not result:
            # Odoo's metatests (base TestRunnerLogging*) feed deliberate errors to a throwaway
            # OdooTestResult while the real test runs: only the result that started it counts.
            return
        if entry["traceback"] and tb:
            tb = entry["traceback"] + "\n" + tb
        if RANK[status] >= RANK[entry["status"]]:
            entry.update(status=status, message=message)
        if tb:
            entry["traceback"] = tb

    def startTest(self, test):
        test_id = _root_test(test).id()
        state[test_id] = {"t0": time.time(), "status": "pass", "message": None, "traceback": None,
                          "result": self, "q0": queries() if queries is not None else None}
        CURRENT[0] = test_id
        emitter.emit(event="start", test=test_id, ts=time.time())
        if tracer is not None:
            tracer.begin()
        return orig["startTest"](self, test)

    def stopTest(self, test):
        test_id = _root_test(test).id()
        entry = state.pop(test_id, None)
        if entry is not None:
            counted = {} if queries is None else {"queries": queries() - entry["q0"]}
            emitter.emit(event="result", test=test_id, status=entry["status"],
                         duration=round(time.time() - entry["t0"], 3), message=entry["message"],
                         traceback=entry["traceback"], **parse_test_id(test_id), **counted)
            if tracer is not None:
                emitter.emit(event="trace", test=test_id, functions=tracer.end())
                tracer.begin()  # re-armed: what runs before the next test (setUpClass) counts for it
        CURRENT[0] = None
        return orig["stopTest"](self, test)

    def addError(self, test, err):
        record(self, test, "error", _message(err), _traceback(err))
        return orig["addError"](self, test, err)

    def addFailure(self, test, err):
        record(self, test, "fail", _message(err), _traceback(err))
        return orig["addFailure"](self, test, err)

    def addSkip(self, test, reason):
        record(self, test, "skip", str(reason), None)
        return orig["addSkip"](self, test, reason)

    for fn in (startTest, stopTest, addError, addFailure, addSkip):
        setattr(result_cls, fn.__name__, fn)


def shortened(message: str, limit: int = MAX_MESSAGE) -> str:
    """`message` within `limit` chars: its start and its end (a py.warnings stack ends with the
    client's call site), around a note that does not depend on the length (messages are fingerprinted)."""
    if len(message) <= limit:
        return message
    half = (limit - 20) // 2
    return f"{message[:half]}\n[… cut …]\n{message[-half:]}"


def install_stray_hooks(emitter: Emitter) -> None:
    """Report what Python prints without logging, an exception that ends a thread
    (`threading.excepthook`) or that cannot be raised (`sys.unraisablehook`: `__del__`, a callback),
    as `stray` events naming the running test, in the text Python's own hooks print. Runbot fails on
    these tracebacks in its output; printed, they could only be found in the output file, with no
    test. Once the emitter is closed (interpreter shutdown), Python's hooks print them again."""
    thread_hook, unraisable_hook = threading.excepthook, sys.unraisablehook

    def emitted(header: str, exc_type, exc_value, exc_tb) -> bool:
        try:
            block = header + "\n" + "".join(traceback.format_exception(exc_type, exc_value, exc_tb)).rstrip("\n")
            return emitter.emit(event="stray", traceback=block, test=CURRENT[0])
        except Exception:  # never lose the original exception to a failure of this hook: Python prints it
            return False

    def on_thread_exception(args) -> None:
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread is not None else threading.get_ident()
        if not emitted(f"Exception in thread {name}:", args.exc_type, args.exc_value, args.exc_traceback):
            thread_hook(args)

    def on_unraisable(args) -> None:
        header = args.err_msg or "Exception ignored in"
        if args.object is not None:
            try:
                shown = repr(args.object)
            except Exception:  # as CPython's own hook
                shown = "<object repr() failed>"
            header = f"{header}: {shown}"
        else:
            header = f"{header}:"
        if not emitted(header, args.exc_type, args.exc_value, args.exc_traceback):
            unraisable_hook(args)

    threading.excepthook = on_thread_exception
    sys.unraisablehook = on_unraisable


class ErrorLogHandler(logging.Handler):
    """Reports the log records runbot reacts to, except test results.
    - `log_error`: ERROR and CRITICAL records, and records below WARNING that carry a traceback
      (runbot fails on any `Traceback` line);
    - `log_warning`: WARNING records, with or without a traceback (runbot turns the build yellow
      and then skips its traceback check).
    Records Odoo lowered while retrying a test (`_ERROR`, `_WARNING`, see
    odoo.tools.misc.lower_logging) are ignored, as runbot does."""

    def __init__(self, emitter: Emitter):
        super().__init__(logging.INFO)
        self.emitter = emitter

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelname.startswith("_"):
            return
        has_traceback = bool(record.exc_info and record.exc_info[0] is not None)
        if record.levelno < logging.WARNING and not (has_traceback and record.exc_info[2] is not None):
            return  # below WARNING, only a printed `Traceback` (a raised exception) matters to runbot
        if record.msg in IGNORED_LOG_FORMATS:
            return
        if record.msg == TEST_REPORT_FORMAT and record.args and record.args[0] in ("FAIL", "ERROR"):
            return
        try:
            message = record.getMessage()
        except Exception:  # a broken log call must not break the run
            message = str(record.msg)
        tb = "".join(traceback.format_exception(*record.exc_info)) if has_traceback else None
        warning = logging.WARNING <= record.levelno < logging.ERROR
        self.emitter.emit(event="log_warning" if warning else "log_error", logger=record.name,
                          level=record.levelname, message=shortened(message), traceback=tb,
                          test=CURRENT[0])


def apply_oom_score_adj() -> None:
    """A background lane's process (ODOOCI_OOM_SCORE_ADJ=1000) is the first the kernel kills when memory runs
    out, before the user's runs and PostgreSQL; Chrome inherits it. Unprivileged users may raise it."""
    value = os.environ.get("ODOOCI_OOM_SCORE_ADJ")
    if not value:
        return
    try:
        with open("/proc/self/oom_score_adj", "w") as fh:
            fh.write(value)
    except OSError:  # not Linux, or not allowed: the memory gates still apply
        pass


def main(argv: list[str] | None = None) -> int:
    apply_oom_score_adj()
    parser = argparse.ArgumentParser(prog="odoo-ci-bootstrap")
    parser.add_argument("--odoo-src", required=True)
    parser.add_argument("--events", required=True)
    ns, rest = parser.parse_known_args(argv)
    if rest[:1] == ["--"]:
        rest = rest[1:]
    os.environ["TZ"] = "UTC"
    sys.path.insert(0, ns.odoo_src)
    emitter = Emitter(ns.events)
    code = 0
    try:
        import odoo  # noqa: F401
        import odoo.cli
        from odoo import sql_db
        from odoo.tests import result as odoo_result

        roots = [r for r in os.environ.get("ODOOCI_TRACE_ROOTS", "").split(os.pathsep) if r]
        tracer = Tracer(roots, armed=False) if roots and hasattr(sys, "monitoring") else None
        if roots and tracer is None:
            emitter.emit(event="notice", message=f"no impact map: Python {sys.version.split()[0]} has no "
                                                 "sys.monitoring (3.12+); `trace` needs a 3.12 venv")
        elif tracer is not None and not tracer.install():
            emitter.emit(event="notice", message="no impact map: every sys.monitoring tool id is taken "
                                                 "(another debugger or profiler)")
            tracer = None
        if tracer is not None:
            from odoo.tests import suite as odoo_suite

            suite_run = odoo_suite.TestSuite.run

            def run(self, result, *args, **kwargs):
                tracer.arm()  # a suite: setUpClass on; the registry load around suites (at_install: per module) off
                try:
                    return suite_run(self, result, *args, **kwargs)
                finally:
                    tracer.disarm()
            odoo_suite.TestSuite.run = run
        install_hooks(odoo_result.OdooTestResult, emitter, tracer, queries=lambda: sql_db.sql_counter)
        install_stray_hooks(emitter)
        logging.getLogger().addHandler(ErrorLogHandler(emitter))
        sys.argv = [os.path.join(ns.odoo_src, "odoo-bin"), *rest]
        odoo.cli.main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except BaseException:
        emitter.emit(event="log_error", logger="odoo-ci.bootstrap", level="CRITICAL",
                     message="Odoo crashed", traceback=traceback.format_exc(), test=CURRENT[0])
        code = 70
    emitter.emit(event="exit", code=code)
    emitter.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
