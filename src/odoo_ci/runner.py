"""Executes one run end to end: resolve → sources → template → prepare → tests."""
from __future__ import annotations

import contextlib
import functools
import hashlib
import io
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import tarfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .bootstrap import parse_test_id
from .changes import analyse_changes
from .config import Config
from .errors import OdooCiError, RunCancelled, RunError, ScopeError
from .fingerprint import last_line, result_fingerprint
from .gitutil import (changed_paths, content_key, export_tree, is_dirty, merge_base, rev_parse, show_file,
                      upstream_status)
from .index import ModuleIndex, index_cache_dir, load_index, model_members, orm_members
from .lanes import Lane, make_lanes
from .manifest import ModuleInfo, scan_addons
from .odoo_cmd import OdooEnv, build_odoo_env, odoo_args
from .pgdb import PgAdmin, namespace
from .project import Project, resolve_project
from .scope import (client_modules, compute_scope, dependents, explain_missing, missing_dependencies,
                    modules_to_install, scope_added)
from .selector import drop_specs, select_tests
from .sharding import plan_shards
from .sources import Snapshot, SourceManager
from .store import FOREGROUND, RESULTS_VERSION, Store
from .templates import HeadTemplate, TemplateManager, tree_key
from .testspec import (at_install_specs, at_install_tags, changed_modules, spec_modules, specs_for_failures,
                       specs_for_modules, specs_within, specs_without_modules, runbot_invalid_tags,
                       untaggable, worker_tags)
from .uncommitted import find_uncommitted, stored_json, uncommitted_warning
from .venvcheck import probe, requirement_files, venv_warning
from .worker import run_odoo, stray_blocks, tail_lines

_logger = logging.getLogger(__name__)

MODES = ("fast", "full", "changed", "module", "tags", "failed", "baseline", "basecheck")
ON_BASE_MODES = ("baseline", "basecheck")   # test the base-branch export, not the working tree
COMMITTED_TREE = "committed"  # in the run's directory: the HEAD export of a --committed run
FULL_MODES = ("full", "baseline")           # all modules + the at_install part
EXACT_MODES = ("tags", "failed", "basecheck")  # exact specs: never filter out at_install tests
LOGGER_MODULE = re.compile(r"^odoo\.addons\.(\w+)")
CHROME_BINARIES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")


@dataclass(frozen=True)
class AtInstall:
    """A fresh database for at_install tests, like runbot's at_install build: Odoo runs them
    while installing `install`; `specs` say which (None: every at_install test).
    `client_modules`: `install` is every client module, as on runbot."""
    install: list[str]
    specs: list[str] | None
    client_modules: bool = False

    def failure(self, returncode: int) -> tuple[str, str]:
        """The `install` result's message and the run's problem when the install failed."""
        what = "the client modules" if self.client_modules else ", ".join(self.install)
        problem = f"at_install part: installing {what} on a fresh database failed; see the 'install' result"
        if self.client_modules:
            message = (f"installing {what} on a fresh database failed (exit {returncode}); "
                       "runbot's at_install build fails the same way")
        else:
            message = (f"installing {what} (and their dependencies) on a fresh database failed "
                       f"(exit {returncode}); runbot installs every client module together: check "
                       "their depends, or compare with `odoo-ci run --full`")
        return message, problem


def at_install_plan(mode: str, specs: list[str], *, roots: list[str], to_install: list[str],
                    to_update: list[str], may_install: list[str], skipped: set[str],
                    tests: dict[str, ModuleIndex], source_mode: str | None = None,
                    available: set[str] | None = None) -> AtInstall | None:
    """Where this run's at_install tests run: never on the prepared database, where modules
    loaded after the tested one already have their columns (a NOT NULL one breaks its INSERTs).

    - full/baseline: every client module, every at_install test;
    - tags/failed/basecheck: the modules the specs name, those specs (a raw tag, or a rerun of
      a full/baseline run (`source_mode`): every client module, as that run had); never a module
      the project does not have (`available`): installing it would test something runbot never does;
    - module/changed/fast: the modules the run installs or updates, and the auto_install ones
      Odoo added with them on the prepared database; their at_install tests.
    None when the static index says nothing selected is at_install."""
    if mode in FULL_MODES:
        return AtInstall(roots, None, client_modules=True)
    if mode in EXACT_MODES:
        if available is not None:
            specs, _ = specs_within(specs, available)
            if not specs:
                return None
        kept = at_install_specs(specs, tests)
        if kept is None:
            return AtInstall(roots, specs, client_modules=True)
        if not kept:
            return None
        if source_mode in FULL_MODES:
            return AtInstall(roots, kept, client_modules=True)
        return AtInstall(sorted(spec_modules(kept)), kept)
    # Odoo installed may_install - skipped beside every client module: name them, or a closure
    # without their other dependencies would leave them out
    install = sorted(set(to_install) | set(to_update) | (set(may_install) - skipped))
    tested = sorted((set(to_install) | set(may_install) | set(to_update)) - skipped)
    kept = at_install_specs(specs_for_modules(tested), tests)
    return AtInstall(install, kept) if kept and install else None


PRECOMMIT_CONFIG = ".pre-commit-config.yaml"
PRECOMMIT_TIMEOUT = 1800
PRECOMMIT_MODES = ("fast", "changed", "module", "tags", "full")  # runs of the branch (not base, not reruns)


def run_precommit(root: Path, head: str, workdir: Path, data_dir: Path, which=shutil.which,
                  cancel: threading.Event | None = None, dirty: bool = False) -> dict | str | None:
    """psxrunbot's `precommit` build (gap 13): `pre-commit run --all-files` on a `git archive` export of
    `head` (no submodule content, as runbot's export) when it has a .pre-commit-config.yaml, never in the
    checkout (hooks rewrite files). An `error` result when a hook fails (exit 1); a warning text when
    pre-commit is missing or could not run (no network for its hook repos, exit 3); else None."""
    if show_file(root, head, PRECOMMIT_CONFIG) is None:
        return None
    tool = which("pre-commit")
    if tool is None:
        return (f"{PRECOMMIT_CONFIG}: psxrunbot runs `pre-commit run --all-files` on this repo; install pre-commit "
                "(`pipx install pre-commit`) to check it here")
    shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True)
    out = workdir.with_name(workdir.name + ".out")
    try:
        archive = subprocess.run(["git", "-C", str(root), "archive", "--format=tar", head], capture_output=True,
                                 check=True)
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(workdir, filter="data")
        for args in (["init", "-q"], ["add", "-A", "-f"]):  # pre-commit needs a git repository: a throwaway one
            subprocess.run(["git", "-C", str(workdir), *args], check=True, capture_output=True)
        with out.open("wb") as fh:
            proc = subprocess.Popen([tool, "run", "--all-files", "--color", "never"], cwd=workdir, stdout=fh,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True,
                                    env={**os.environ, "PRE_COMMIT_HOME": str(data_dir / "pre-commit")})
            deadline = time.monotonic() + PRECOMMIT_TIMEOUT
            while proc.poll() is None:
                if (cancel is not None and cancel.is_set()) or time.monotonic() > deadline:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)  # its hooks (pylint, eslint) too
                    proc.wait()
                    if cancel is not None and cancel.is_set():
                        raise RunCancelled()
                    return f"pre-commit run --all-files timed out after {PRECOMMIT_TIMEOUT}s: not checked"
                time.sleep(0.2)
        output = out.read_text(errors="replace").strip()
    except subprocess.CalledProcessError as e:
        return f"could not run pre-commit on an export of {head[:12]}: {(e.stderr or b'').decode(errors='replace').strip() or e}"
    except (OSError, tarfile.TarError) as e:
        return f"could not run pre-commit on an export of {head[:12]}: {e}"
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        out.unlink(missing_ok=True)
    tail = "\n".join(output.splitlines()[-60:])
    if proc.returncode == 0:
        return None
    if proc.returncode != 1:  # pre-commit itself failed (fetching its hook repos, installing them)
        return f"could not run pre-commit (exit {proc.returncode}): {tail[-500:]}"
    unchecked = "; uncommitted changes are not checked" if dirty else ""
    return {"test_id": "precommit", "module": None, "klass": None, "method": None, "status": "error",
            "message": f"pre-commit run --all-files failed on {head[:12]}{unchecked}: psxrunbot's precommit "
                       "build fails the same way", "log_tail": tail}


# warnings about a run itself, not about its inputs: a reused run does not take them over
RUN_NOTES = ("results reused from run", ".pre-commit-config.yaml:", "could not run pre-commit",
             "pre-commit run --all-files timed out", "could not check the failures on the base branch",
             "the base-branch check (run", "failure could not be rerun", "failures could not be rerun",
             "preempted by an interactive run")


def root_mode(store: Store, run: dict) -> str | None:
    """The mode of the run a `failed`/`basecheck` run's failures come from, through reruns of reruns."""
    seen: set[int] = set()
    current = run
    while current["mode"] in ("failed", "basecheck") and current["args"].get("from_run") not in (None, *seen):
        seen.add(current["id"])
        source = store.get_run(current["args"]["from_run"])
        if source is None:
            return None
        current = source
    return current["mode"] if current is not run else None


def index_modules(mode: str, specs: list[str], *, to_install: list[str], may_install: list[str],
                  to_update: list[str]) -> set[str]:
    """The modules whose static test index `at_install_plan` reads: none for full/baseline, the
    modules the specs name for exact modes, what the run installs or updates otherwise."""
    if mode in FULL_MODES:
        return set()
    if mode in EXACT_MODES:
        return spec_modules(specs)
    return set(to_install) | set(may_install) | set(to_update)


REUSABLE_MODES = ("fast", "changed", "module", "tags", "full")  # not failed/basecheck/baseline


@functools.cache
def code_key() -> str:
    """odoo-ci's own code: a new version never reuses results the old one produced."""
    digest = hashlib.sha256()
    for path in sorted(Path(__file__).parent.rglob("*.py")):
        digest.update(path.name.encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:16]


def inputs_key(*, mode: str, tree_key: str, base_sha: str, snapshot: dict, specs: list[str],
               exclude: tuple[str, ...], python: str, demo: bool | None, packages: dict[str, str],
               chrome: bool) -> str:
    """What a run's results depend on (runbot's build fingerprint): a run with the same key would
    get the same results. `full` prepares its database apart (fresh install), every other mode alike.
    `tags` plans its at_install part apart (the spec's own tests). The at_install plan follows from
    the rest (tree, base commit and sources decide what is installed). `packages`: the venv's
    installed versions; `chrome`: whether tours can run at all."""
    family = "full" if mode == "full" else "exact" if mode == "tags" else "base"
    data = {"family": family, "tree": tree_key, "base": base_sha, "snapshot": snapshot, "specs": sorted(specs),
            "exclude": list(exclude), "python": python, "demo": demo, "packages": sorted(packages.items()),
            "chrome": chrome, "results_version": RESULTS_VERSION, "code": code_key()}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


MAX_RETRIED = 10  # more failed browser tests than this: a shared cause (assets, a broken view), no retry


def retry_candidates(results: list[dict], test_index: dict[str, ModuleIndex], workers: int,
                     limit: int | None = MAX_RETRIED) -> list[str]:
    """Specs of the failed post_install browser tests (tours, JS suites) to retry once: worker
    results (not the at_install part, `worker == workers`) of classes the index marks `browser`.
    None when more than MAX_RETRIED failed."""
    specs: list[str] = []
    for r in results:
        if (r["status"] not in ("fail", "error") or r["test_id"].startswith(("log:", "stderr"))
                or r.get("worker") is None or r["worker"] >= workers or not r.get("klass") or not r.get("method")):
            continue
        entry = test_index.get(r["module"])
        if entry and any(t.klass == r["klass"] and t.browser for t in entry.tests):
            spec = f"/{r['module']}:{r['klass']}.{r['method']}"
            if spec not in specs:
                specs.append(spec)
    return specs if limit is None or len(specs) <= limit else []


def retry_statuses(events: list[dict]) -> dict[str, str]:
    """"module:Class.method" → status of each retried test; an error logged while it ran fails it,
    as everywhere else (runbot fails on any ERROR line)."""
    statuses: dict[str, str] = {}
    for event in events:
        if event["event"] == "result":
            statuses.setdefault(f"{event.get('module')}:{event.get('klass')}.{event.get('method')}", event["status"])
    for event in events:
        if event["event"] == "log_error" and event.get("test"):
            parsed = parse_test_id(event["test"])
            key = f"{parsed['module']}:{parsed['klass']}.{parsed['method']}"
            if key in statuses:
                statuses[key] = "error"
    return statuses


def flaky_ids(results: list[dict], retried: dict[str, str]) -> list[int]:
    """Results to label `flaky`: failures of a test that passed on its retry (`retried`:
    "module:Class.method" → status), and the errors logged while it ran."""
    passed = {key for key, status in retried.items() if status == "pass"}
    return [r["id"] for r in results if r["status"] in ("fail", "error") and r.get("klass") and r.get("method")
            and f"{r['module']}:{r['klass']}.{r['method']}" in passed]


def result_from_event(event: dict, worker: int | None, logfile: Path, *, queries: bool = True) -> dict:
    """`queries=False`: the at_install part, whose counts are not compared (it installs fewer modules than the
    baseline's)."""
    failed = event["status"] in ("fail", "error")
    return {"test_id": event["test"], "module": event.get("module"), "klass": event.get("klass"),
            "method": event.get("method"), "status": event["status"], "duration": event.get("duration"),
            "message": event.get("message"), "traceback": event.get("traceback"),
            "log_tail": tail_lines(logfile, 40) if failed else None, "worker": worker,
            "logfile": str(logfile), "queries": event.get("queries") if queries else None}


TAG_SELECTOR = "log:odoo.tests.tag_selector"  # Odoo's `Invalid tag` error (testspec.runbot_invalid_tags)


def log_error_result(event: dict, worker: int | None, logfile: Path) -> dict:
    """A log record runbot fails on (ERROR, or a traceback logged below WARNING) outside an
    assertion; klass/method name the test running at the time."""
    during = parse_test_id(event["test"]) if event.get("test") else {"module": None, "klass": None,
                                                                         "method": None}
    by_logger = LOGGER_MODULE.match(event["logger"])
    module = during["module"] or (by_logger.group(1) if by_logger else None)
    test_id = f"log:{event['logger']}"
    return {"test_id": test_id, "module": module,
            "klass": during["klass"], "method": during["method"], "status": "error", "duration": None,
            "message": event["message"], "traceback": event.get("traceback"),
            "log_tail": tail_lines(logfile, 40), "worker": worker, "logfile": str(logfile),
            "fingerprint": result_fingerprint(test_id, event["message"], event.get("traceback")),
            "level": event.get("level")}


def log_warning_result(event: dict, worker: int | None, logfile: Path) -> dict:
    """A WARNING record: runbot turns the build yellow (`warn`) on any, without failing it."""
    return {**log_error_result(event, worker, logfile), "status": "warn", "occurrences": 1}


class WarningCollector:
    """A run's WARNING records, one result per distinct warning (logger and cleaned message) with
    how often it was logged: every process repeats the warnings of a registry load. Shared by the
    prepare step, the workers and the at_install part; stored once they are done."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._found: dict[tuple[str, str], dict] = {}

    def add(self, event: dict, worker: int | None, logfile: Path) -> None:
        test_id = f"log:{event['logger']}"
        key = (test_id, result_fingerprint(test_id, event["message"], event.get("traceback")))
        with self._lock:
            known = self._found.get(key)
            if known is not None:
                known["occurrences"] += 1
            else:
                self._found[key] = log_warning_result(event, worker, logfile)

    def results(self) -> list[dict]:
        with self._lock:
            return list(self._found.values())


def stray_traceback_results(out: Path, worker: int | None) -> list[dict]:
    """Tracebacks Odoo printed without logging them (see worker.stray_blocks): one `stderr`
    error per distinct fingerprint, saying how many times it was printed."""
    return stray_results(stray_blocks(out), worker, out)


def stray_results(blocks: list[str | tuple[str, str | None]], worker: int | None, logfile: Path) -> list[dict]:
    """`stderr` results for printed traceback `blocks` read from `logfile`: a block, or a (block, test
    id) pair when bootstrap knew the test that was running. That test is said in the message, never
    set as module/klass/method: which test runs when a thread dies or `__del__` runs is timing, and
    labels and reruns key on those."""
    found: dict[str, dict] = {}
    counts: dict[str, int] = {}
    for entry in blocks:
        block, test = (entry, None) if isinstance(entry, str) else entry
        exception = last_line(block)
        fp = result_fingerprint("stderr", None, block)
        counts[fp] = counts.get(fp, 0) + 1
        during = parse_test_id(test) if test else None
        if during and during["klass"]:
            exception += f" (during {during['module']}:{during['klass']}.{during['method']})"
        found.setdefault(fp, {"test_id": "stderr", "module": None, "klass": None, "method": None,
                              "status": "error", "duration": None, "message": exception,
                              "traceback": block, "log_tail": None, "worker": worker,
                              "logfile": str(logfile), "fingerprint": fp})
    for fp, result in found.items():
        if counts[fp] > 1:
            result["message"] += f" (printed {counts[fp]} times)"
    return list(found.values())


def install_traceback(errors: list[dict]) -> str | None:
    """The traceback of an `install` result: the last ERROR/CRITICAL record's that has one; an INFO
    traceback (mail's "Failed to render template", which rarely says why) only when nothing was
    logged at ERROR."""
    serious = [e for e in errors if e.get("level") in ("ERROR", "CRITICAL")]
    candidates = serious if serious else errors
    with_tb = [e for e in candidates if e.get("traceback")]
    return with_tb[-1]["traceback"] if with_tb else None


def without_known(results: list[dict], known: list[dict]) -> list[dict]:
    """`results` but those `known` already has (same test id and fingerprint): the at_install part of
    a `--full` run installs the same tree as its head template and logs the same install errors."""
    keys = {(r["test_id"], r.get("fingerprint")) for r in known}
    return [r for r in results if (r["test_id"], r.get("fingerprint")) not in keys]


def head_results(events: dict, found: WarningCollector) -> list[dict]:
    """What the fresh install of the head tree (`--full`) logged and printed, as this run's results:
    runbot's install build fails on errors and printed tracebacks and turns yellow on warnings.
    Every run using that install reports them, the one that built it and the later ones."""
    log = Path(events["log"])
    for event in events["events"]:
        if event["event"] == "log_warning":
            found.add(event, None, log)
    return ([log_error_result(e, None, log) for e in events["events"] if e["event"] == "log_error"]
            + stray_results(events["strays"], None, log.with_name("template.out")))


def screenshots_for(cfg: Config, result: dict) -> list[str]:
    # the run folder of its log: a reused result keeps the run that took the screenshots
    folder = Path(result["logfile"]).parent if result.get("logfile") else cfg.data_dir / "runs" / str(result["run_id"])
    shots = folder / "screenshots"
    if not shots.is_dir() or not result.get("method"):
        return []
    return sorted(str(p) for p in shots.rglob("*.png") if result["method"] in p.name)


class RunPins:
    """What a run holds against the gcs a run in the other lane may start: its source exports (until it
    ends) and its template database (until it has cloned it)."""

    def __init__(self, sources, templates):
        self._sources, self._templates = sources, templates
        self.paths: list[Path] = []
        self.template: str | None = None

    def add_paths(self, paths) -> None:
        self.paths.extend(paths)

    def set_template(self, dbname: str | None) -> None:
        self.template = dbname

    def release_template(self) -> None:
        if self.template is not None:
            dbname, self.template = self.template, None
            self._templates.unpin(dbname)

    def release(self) -> None:
        self.release_template()
        if self.paths:
            paths, self.paths = self.paths, []
            self._sources.unpin(paths)


class Runner:
    def __init__(self, cfg: Config, store: Store, sources: SourceManager,
                 templates: TemplateManager, pg: PgAdmin):
        self.cfg = cfg
        self.store = store
        self.sources = sources
        self.templates = templates
        self.pg = pg

    def run_db(self, run_id: int) -> str:
        """The run's prepared database; its workers' databases take a suffix."""
        return f"odooci_run_{namespace(self.cfg.data_dir)}_{run_id}"

    def lane(self, lane: Lane | None) -> Lane:
        """`lane`, or the foreground lane of this config (a run started outside the daemon's executor)."""
        return lane if lane is not None else make_lanes(self.cfg)[FOREGROUND]

    def execute(self, run_id: int, cancel: threading.Event, lane: Lane | None = None) -> None:
        """Run `run_id` with `lane`'s workers, ports, priority and holds (lanes.Lane)."""
        lane = self.lane(lane)
        run = self.store.get_run(run_id)
        if run is None or run["status"] != "queued":
            return
        self.store.update_run(run_id, status="running", phase="resolve", started_at=time.time(), held=None)
        dbs: list[str] = []
        pins = RunPins(self.sources, self.templates)
        try:
            status = self._execute(run, cancel, dbs, lane, pins)
            self.store.update_run(run_id, status=status, phase=None, finished_at=time.time())
        except RunCancelled:
            self.store.update_run(run_id, status="cancelled", phase=None, finished_at=time.time())
        except OdooCiError as e:
            self.store.update_run(run_id, status="error", phase=None, error=str(e), finished_at=time.time())
        except Exception as e:  # keep the daemon alive; the crash is recorded on the run
            _logger.exception("run %s crashed", run_id)
            self.store.update_run(run_id, status="error", phase=None, error=f"internal error: {e!r}",
                                  finished_at=time.time())
        finally:
            try:
                pins.release()
            except Exception:
                _logger.exception("could not release the pins of run %s", run_id)
            for db in dbs:
                try:
                    self.pg.drop(db)
                except Exception:
                    _logger.exception("could not drop %s", db)
            shutil.rmtree(self.cfg.data_dir / "runs" / str(run_id) / COMMITTED_TREE, ignore_errors=True)

    @staticmethod
    def _check(cancel: threading.Event) -> None:
        if cancel.is_set():
            raise RunCancelled()

    def _execute(self, run: dict, cancel: threading.Event, dbs: list[str], lane: Lane, pins: RunPins) -> str:
        """The run; the warnings its Odoo processes logged are stored however it ends (an install
        that failed, nothing left to run, a cancel): runbot turns those builds yellow too."""
        found = WarningCollector()
        try:
            return self._execute_run(run, cancel, dbs, found, lane, pins)
        finally:
            for result in found.results():  # one per distinct warning: install, prepare, workers, at_install
                self.store.add_result(run["id"], result)

    def _execute_run(self, run: dict, cancel: threading.Event, dbs: list[str], found: WarningCollector,
                     lane: Lane, pins: RunPins) -> str:
        run_id, args, mode = run["id"], run["args"], run["mode"]
        rdir = self.cfg.data_dir / "runs" / str(run_id)
        rdir.mkdir(parents=True, exist_ok=True)
        project = resolve_project(Path(run["project_root"]), self.cfg)
        root, settings = project.root, project.settings
        base = merge_base(root, "HEAD", project.base_ref)
        on_base = mode in ON_BASE_MODES
        committed = bool(args.get("committed")) and not on_base  # test the HEAD export, as runbot
        head = rev_parse(root, "HEAD")
        self.store.update_run(run_id, head_sha=base if on_base else head, base_sha=base,
                              dirty=0 if on_base else int(is_dirty(root)),
                              upstream=None if on_base else upstream_status(root), phase="sources")
        snapshot = self.sources.current(project.version, low_priority=lane.niced, pin=True)
        pins.add_paths(rev.path for rev in snapshot.revs.values())
        base_tree, warnings = self.sources.export_client_tree(project, base, low_priority=lane.niced, pin=True)
        pins.add_paths([base_tree])
        self.store.update_run(run_id, snapshot=snapshot.shas())
        for warning in warnings:
            self.store.add_warning(run_id, warning)
        self._check(cancel)

        tree = base_tree if on_base else root
        if committed:
            tree = rdir / COMMITTED_TREE
            shutil.rmtree(tree, ignore_errors=True)
            for warning in export_tree(root, head, tree, low_priority=lane.niced):
                self.store.add_warning(run_id, warning)
        exclude = self.cfg.versions[project.version].exclude_tests
        env = build_odoo_env(self.cfg, project, snapshot, tree)
        index = scan_addons(env.scan_dirs())
        roots = client_modules(tree, settings.modules, settings.exclude_modules)
        if not on_base and not committed:
            self._report_uncommitted(run_id, root, roots, index)
        self._precommit(run_id, run, root, head, rdir, cancel)  # whatever the run tests, before any reuse
        missing = missing_dependencies(roots, tree, index, root, base if on_base else head)
        if missing:
            raise ScopeError("\n".join(explain_missing(m, repo_root=root, submodules_on=settings.submodules,
                                                       addons_path=env.addons_path)[0] for m in missing))

        scope = compute_scope(roots, index)
        diff_head = head if committed else None
        changed = [] if on_base else changed_modules(changed_paths(root, base, head=diff_head), tree, index)
        if mode == "full" or (mode == "failed" and root_mode(self.store, run) == "full"):
            # as runbot: the post_install tests run on a fresh install of this tree (a rerun of a
            # `--full` run too: `-u` on the base template would keep what a fresh install changes)
            fresh = self.templates.ensure_head(
                project_id=run["project_id"], env=env, snapshot=snapshot, tree=tree, roots=roots,
                scope=scope, index=index, logdir=rdir, cancel=cancel, lane=lane, pin=True,
                on_build=lambda: self.store.update_run(run_id, phase="template"))  # only when building
            pins.set_template(fresh.dbname)
            self._check(cancel)
            if fresh.dbname is None:
                return self._head_install_failed(run_id, fresh, roots, found)
            source_db, base_scope = fresh.dbname, scope
            installed, may_install, to_install, to_update = set(fresh.installed), [], [], []
        else:
            base_env = build_odoo_env(self.cfg, project, snapshot, base_tree)
            base_roots = client_modules(base_tree, settings.modules, settings.exclude_modules)
            base_scope = compute_scope(base_roots, scan_addons(base_env.scan_dirs()))
            template = self.templates.ensure(
                project_id=run["project_id"], env=base_env, snapshot=snapshot,
                content_key=content_key(root, base), tree=base_tree, roots=base_roots,
                scope=base_scope,
                logdir=rdir, cancel=cancel, lane=lane, pin=True,
                on_build=lambda: self.store.update_run(run_id, phase="template"))  # only when building
            pins.set_template(template.dbname)
            for warning in template.warnings:
                self.store.add_warning(run_id, warning)
            self._check(cancel)
            fresh, source_db = None, template.dbname
            installed = set(template.installed)
            may_install = scope_added(scope, base_scope, installed)  # with auto_install modules Odoo may skip
            to_install = modules_to_install(roots, index, installed)
            to_update = sorted(m for m in changed if m in installed)
        available = installed | set(may_install) | set(to_install)

        if mode == "fast":
            specs = self._select(run_id, project, snapshot, root, tree, diff_head, base, scope, roots, index,
                                 available,
                                 base_scope)
        else:
            specs = self._specs(run_id, mode, args, available=available, roots=roots,
                                changed=changed, index=index)
        for message in runbot_invalid_tags(project.version, roots):  # red on runbot whatever the run tests
            self.store.add_result(run_id, {
                "test_id": TAG_SELECTOR, "module": None, "klass": None, "method": None, "status": "error",
                "duration": None, "message": message, "traceback": None, "log_tail": None, "worker": None,
                "logfile": None, "fingerprint": result_fingerprint(TAG_SELECTOR, message, None), "level": "ERROR"})
        self.store.update_run(run_id, tags_spec=",".join(specs))
        if not specs:
            return self._status_so_far(run_id)
        warning = venv_warning(env.python, requirement_files(snapshot, tree), project.version)
        if warning:
            self.store.add_warning(run_id, warning)
        packages = self._packages(env.python) if mode in REUSABLE_MODES else None
        if packages is not None:
            in_tree = sorted(m for m in set(roots) | set(scope) if m in index and index[m].path.is_relative_to(tree))
            key = inputs_key(mode=mode, tree_key=tree_key(tree, in_tree, index), base_sha=base,
                             snapshot=snapshot.shas(), specs=specs, exclude=exclude, python=str(env.python),
                             demo=env.demo, packages=packages,
                             chrome=any(shutil.which(b) for b in CHROME_BINARIES))
            self.store.update_run(run_id, inputs_key=key)
            source = self.store.find_reusable(run["project_id"], key, before=run_id) if args.get("reuse", True) \
                else None
            if source is not None:
                return self._reuse(run_id, source)

        self.store.update_run(run_id, phase="prepare")
        prepared = self.run_db(run_id)
        dbs.append(prepared)
        self.pg.clone(source_db, prepared, low_priority=lane.niced)
        pins.release_template()  # the run reads its own copy now
        known = head_results(fresh.events, found) if fresh is not None else []
        for result in known:
            self.store.add_result(run_id, result)
        if (to_install or to_update) and not self._prepare(run_id, env, prepared, to_install,
                                                            to_update, rdir, cancel, found, lane):
            return "error"
        self._check(cancel)
        skipped = set(may_install) - set(self.pg.installed_modules(prepared)) if may_install else set()
        if skipped:  # auto_install modules Odoo did not install (e.g. another country's l10n_*)
            kept = specs_without_modules(specs, skipped)
            selection = self.store.get_run(run_id)["selection"]
            if selection:
                self.store.update_run(run_id, selection=drop_specs(
                    selection, [s for s in specs if s not in kept], "Odoo did not install its module (auto_install)"))
            specs = kept
            self.store.update_run(run_id, tags_spec=",".join(specs))
            if not specs:
                self.store.add_warning(run_id, "Odoo did not install the selected modules (their "
                                               "auto_install conditions are not met, as on runbot); "
                                               "nothing to run")
                return self._status_so_far(run_id)
        needed = index_modules(mode, specs, to_install=to_install, may_install=may_install, to_update=to_update)
        tests = self._test_index(needed, index, project, snapshot, tree) if needed else {}
        source_mode = root_mode(self.store, run) if mode in ("failed", "basecheck") else None
        installed_now = available - skipped
        if mode in EXACT_MODES:
            for module in sorted(specs_within(specs, installed_now)[1]):
                self.store.add_warning(run_id, f"{module}: not installed in this project; its at_install "
                                               "tests are not run")
        at_install = at_install_plan(mode, specs, roots=roots, to_install=to_install,
                                     to_update=to_update, may_install=may_install, skipped=skipped,
                                     tests=tests, source_mode=source_mode, available=installed_now)

        self.store.update_run(run_id, phase="tests")
        shards = self._shards(run, specs, index,
                              lambda modules: self._test_index(modules, index, project, snapshot, tree),
                              workers=lane.workers)
        traced = mode == "baseline" and self.cfg.trace
        status = self._run_tests(run_id, env, prepared, shards, rdir, cancel, dbs,
                                 exclude=exclude, at_install=at_install, found=found, known=known,
                                 test_index=lambda modules: self._test_index(modules, index, project, snapshot, tree),
                                 trace_roots=[str(index[m].path) for m in roots if m in index] if traced else None,
                                 lane=lane)
        if traced and status in ("passed", "failed"):
            self.store.prune_impact(run["project_id"], keep=run_id)
        return status

    @staticmethod
    def _packages(python: Path) -> dict[str, str] | None:
        """The venv's installed versions, for the inputs key; None (no reuse) when they cannot be read."""
        try:
            return probe(python).packages
        except OdooCiError:
            return None

    def _status_so_far(self, run_id: int) -> str:
        """A run that ends before its tests: failed when it already has a failure (pre-commit)."""
        counts = self.store.get_run(run_id)["counts"]
        return "failed" if counts.get("fail") or counts.get("error") else "passed"

    def _precommit(self, run_id: int, run: dict, root: Path, head: str, rdir: Path, cancel: threading.Event) -> None:
        """Pre-commit on HEAD (run_precommit), for the runs of the branch, and for a rerun of a run that failed
        it. The outcome of a commit and config is kept: the same HEAD is not checked twice."""
        mode, args = run["mode"], run["args"]
        if mode == "failed":
            if not any(r["test_id"] == "precommit" for r in self.store.results(args["from_run"], ["error"])):
                return
        elif mode not in PRECOMMIT_MODES:
            return
        config = show_file(root, head, PRECOMMIT_CONFIG)
        if config is None:
            return
        key = "precommit:" + hashlib.sha256(f"{head}\0{config}".encode()).hexdigest()[:20]
        cached = self.store.get_meta(key)
        if cached is not None:
            outcome = json.loads(cached)
        else:
            self.store.update_run(run_id, phase="precommit")
            outcome = run_precommit(root, head, rdir / "precommit", self.cfg.data_dir, cancel=cancel)
            if not isinstance(outcome, str):  # a hook verdict is the commit's; a warning is this machine's
                self.store.set_meta(key, json.dumps(outcome))
        if isinstance(outcome, str):
            self.store.add_warning(run_id, outcome)
        elif outcome is not None:
            if is_dirty(root):
                outcome = {**outcome, "message": outcome["message"].replace(
                    ": psxrunbot", "; uncommitted changes are not checked: psxrunbot", 1)}
            self.store.add_result(run_id, outcome)

    def _reuse(self, run_id: int, source: dict) -> str:
        """Same inputs as `source`: its results, unlabelled (the scheduler labels them as usual); not its
        pre-commit result, which this run checked itself."""
        self.store.copy_results(source["id"], run_id, skip=("precommit", TAG_SELECTOR))  # added before the reuse
        # the run the results come from: a reuse of a reuse names the first (its basecheck labels them)
        self.store.update_run(run_id, reused_from=source.get("reused_from") or source["id"], workers=source["workers"])
        own = set(self.store.get_run(run_id)["warnings"] or [])
        for warning in source.get("warnings") or []:  # what the source said ("nothing to run", …), once
            if warning not in own and not warning.startswith(RUN_NOTES):
                self.store.add_warning(run_id, warning)
        self.store.add_warning(run_id, f"results reused from run {source['id']} (same tree, sources, base commit "
                                       "and tests; odoo-ci run --no-reuse to run again)")
        return source["status"]

    def _head_install_failed(self, run_id: int, fresh: HeadTemplate, roots: list[str],
                             found: WarningCollector) -> str:
        """The fresh install of the head tree failed: what it logged and printed, and an `install`
        result, as when `_prepare` fails (runbot's install build is red)."""
        for result in head_results(fresh.events, found):
            self.store.add_result(run_id, result)
        errors = [e for e in fresh.events["events"] if e["event"] == "log_error"]
        log = Path(fresh.events["log"])
        reason = "timed out" if fresh.timed_out else f"exit {fresh.returncode}"
        self.store.add_result(run_id, {
            "test_id": "install", "module": None, "klass": None, "method": None, "status": "error",
            "duration": None, "message": f"installing {', '.join(roots)} failed ({reason})",
            "traceback": install_traceback(errors),
            "log_tail": tail_lines(log, 60), "worker": None, "logfile": str(log)})
        self.store.update_run(run_id, error="module install/update failed; see the 'install' result")
        return "error"

    def _report_uncommitted(self, run_id: int, root: Path, roots: list[str],
                            index: dict[str, ModuleInfo]) -> None:
        """Files in the module folders runbot will not see (it tests the pushed commit)."""
        try:
            found = find_uncommitted(root, roots, index)
        except OdooCiError as e:
            self.store.add_warning(run_id, f"could not list the files runbot will not see: {e}")
            return
        self.store.update_run(run_id, uncommitted_files=stored_json(found))
        warning = uncommitted_warning(found)
        if warning:
            self.store.add_warning(run_id, warning)

    def _specs(self, run_id: int, mode: str, args: dict, *, available: set[str], roots: list[str],
               changed: list[str], index: dict[str, ModuleInfo]) -> list[str]:
        def warn_untaggable(modules) -> None:
            for module in untaggable(modules, index)[1]:
                self.store.add_warning(run_id, f"{module}: Odoo cannot name it in --test-tags (only letters, "
                                               "digits and _ in a module name): odoo-ci does not run its "
                                               "post_install tests")

        if mode in ("full", "baseline"):
            warn_untaggable(available)
        if mode == "module" and untaggable(args["modules"], index)[0]:
            raise RunError(f"Odoo cannot name {', '.join(untaggable(args['modules'], index)[0])} in "
                           "--test-tags (only letters, digits and _ in a module name)")
        if mode == "full":
            return specs_for_modules(sorted(available))
        if mode == "changed":
            targets = (dependents(set(changed), roots, index) | set(changed)) & available
            warn_untaggable(targets)
            if not targets:
                self.store.add_warning(run_id, "no module changed compared to the base branch; "
                                               "nothing to run")
            return specs_for_modules(sorted(targets))
        if mode == "module":
            unknown = [m for m in args["modules"] if m not in available]
            if unknown:
                raise RunError(f"not installed in this project: {', '.join(unknown)}")
            return specs_for_modules(args["modules"])
        if mode == "tags":
            return [args["tags"]]
        if mode == "failed":
            specs, warnings = specs_for_failures(self.store.results(args["from_run"], ["fail", "error"]))
            for warning in warnings:
                self.store.add_warning(run_id, warning)
            if not specs:
                self.store.add_warning(run_id, f"run {args['from_run']} has no failures to rerun")
            return specs
        if mode == "baseline":
            return specs_for_modules(sorted(available))
        if mode == "basecheck":
            specs, warnings = specs_for_failures(self.store.results(args["from_run"], ["fail", "error"]))
            for warning in warnings:
                self.store.add_warning(run_id, warning)
            return specs
        raise RunError(f"unknown mode {mode!r}")

    def _select(self, run_id: int, project: Project, snapshot: Snapshot, repo: Path, tree: Path,
                head: str | None, base: str,
                scope: list[str], roots: list[str], index: dict[str, ModuleInfo],
                available: set[str], base_scope: list[str]) -> list[str]:
        """Fast mode: the tests the change can affect (spec §5), each with its reasons."""
        modules = {m: index[m] for m in scope if m in index}
        tests = load_index(modules, index_cache_dir(self.cfg.data_dir, project.version, snapshot.shas()),
                           cacheable=lambda info: not info.path.is_relative_to(tree))
        known = {model for entry in tests.values() for model in entry.models}
        members = model_members(tests, orm_members(snapshot.odoo_src))
        changes = analyse_changes(repo, base, changed_paths(repo, base, head=head), index, known,
                                  members=members, tree=tree, head=head,
                                  view_models={xmlid: model for entry in tests.values() for xmlid, model in entry.views})
        baseline = self.store.find_baseline(self.store.get_run(run_id)["project_id"], snapshot.shas(), base)
        impact = None
        if baseline is not None and self.store.has_impact(baseline["id"]):  # a traced baseline (trace = true)
            impact = functools.partial(self.store.impact_tests, baseline["id"])
        selection = select_tests(changes, tests, scope, roots, index, project.version,
                                 base_scope=base_scope, impact=impact)
        kept = [s for s in selection.specs if s.lstrip("/").split(":")[0] in available]
        self.store.update_run(run_id, selection=drop_specs(
            selection.to_json(), [s for s in selection.specs if s not in kept], "its module is not installed"))
        for note in changes.notes:
            self.store.add_warning(run_id, note)
        if not selection.specs:
            self.store.add_warning(run_id, "no module changed compared to the base branch; nothing to run")
        elif selection.coverage > self.cfg.fast_threshold:
            self.store.add_warning(
                run_id, f"the selection covers {selection.coverage:.0%} of the scope's test classes: "
                        "`odoo-ci run --full` takes about as long and matches runbot exactly")
        return kept

    def _shards(self, run: dict, specs: list[str], index: dict[str, ModuleInfo],
                test_index=None, workers: int | None = None) -> list[list[str]]:
        """`test_index(modules)`: the static test index, for the weights of modules without history;
        `workers`: the lane's (cfg.workers by default)."""
        if run["mode"] == "tags":  # a raw tags spec cannot be split safely
            return [specs]
        history = self.store.module_durations(run["project_id"])
        unknown = {spec.lstrip("/").split(":")[0] for spec in specs} - set(history)
        return plan_shards(specs, workers or self.cfg.workers, history, index,
                           self.store.test_durations(run["project_id"]),
                           test_index(unknown) if test_index is not None and unknown else None)

    def _test_index(self, modules: set[str], index: dict[str, ModuleInfo], project: Project,
                    snapshot: Snapshot, tree: Path) -> dict[str, ModuleIndex]:
        """The static test index of `modules`: which of their test classes are at_install."""
        known = {m: index[m] for m in sorted(modules) if m in index}
        return load_index(known, index_cache_dir(self.cfg.data_dir, project.version, snapshot.shas()),
                          cacheable=lambda info: not info.path.is_relative_to(tree))

    def _prepare(self, run_id: int, env: OdooEnv, db: str, to_install: list[str],
                 to_update: list[str], rdir: Path, cancel: threading.Event,
                 found: WarningCollector, lane: Lane | None = None) -> bool:
        """Install the new modules and update the changed ones, running no test: at_install
        tests run on a fresh database (at_install_plan), post_install ones in the workers."""
        lane = self.lane(lane)
        log = rdir / "prepare.log"
        errors: list[dict] = []

        def on_event(event: dict) -> None:
            if event["event"] == "log_error":
                errors.append(event)
            elif event["event"] == "log_warning":
                found.add(event, None, log)

        lane.wait(run_id, cancel, "process")
        self._check(cancel)
        result = run_odoo(env, odoo_args(env, db=db, logfile=log, install=to_install, update=to_update,
                                         http_port=lane.port(0),
                                         screenshots=rdir / "screenshots"),
                          rdir / "prepare.events", on_event=on_event,
                          cancel=cancel, timeout=lane.timeout(self.cfg.run_timeout), stdout=rdir / "prepare.out",
                          low_priority=lane.niced)
        if result.cancelled:
            raise RunCancelled()
        for event in errors:
            self.store.add_result(run_id, log_error_result(event, None, log))
        for stray in stray_traceback_results(rdir / "prepare.out", None):
            self.store.add_result(run_id, stray)
        if result.timed_out or result.returncode not in (0, 1):  # 1: installed, some test failed
            modules = ", ".join(to_install + to_update)
            self.store.add_result(run_id, {
                "test_id": "install", "module": None, "klass": None, "method": None, "status": "error",
                "duration": None,
                "message": f"installing/updating {modules} failed (exit {result.returncode})",
                "traceback": install_traceback(errors),
                "log_tail": tail_lines(log, 60), "worker": None, "logfile": str(log)})
            self.store.update_run(run_id, error="module install/update failed; see the 'install' result")
            return False
        return True

    def _run_tests(self, run_id: int, env: OdooEnv, prepared: str, shards: list[list[str]],
                   rdir: Path, cancel: threading.Event, dbs: list[str], *,
                   exclude: tuple[str, ...] = (), at_install: AtInstall | None = None,
                   found: WarningCollector, known: list[dict] = (), test_index=None,
                   trace_roots: list[str] | None = None, lane: Lane | None = None) -> str:
        """`known`: install errors and printed tracebacks the run already has (the head install of a
        `--full` run), which its at_install part, installing the same tree, would report again."""
        lane = self.lane(lane)
        timeout = lane.timeout(self.cfg.run_timeout)
        self.store.update_run(run_id, workers=len(shards))
        if not any(shutil.which(b) for b in CHROME_BINARIES):
            self.store.add_warning(run_id, "Chrome not found: browser tours are skipped here, "
                                           "but runbot runs them")
        problems: list[str] = []
        notices: set[str] = set()  # one warning per distinct notice, whichever process says it
        notices_lock = threading.Lock()

        def notice(event: dict) -> None:
            with notices_lock:
                if event["message"] in notices:
                    return
                notices.add(event["message"])
            self.store.add_warning(run_id, event["message"])

        def work(i: int, specs: list[str]) -> None:
            db = f"{prepared}_w{i}"  # a clone even for one worker: `prepared` stays fresh for retries
            dbs.append(db)
            port = lane.port(i)
            if cancel.is_set():
                return
            self._clone_for_tests(prepared, db, port, lane.niced)
            log = rdir / f"worker-{i}.log"

            def on_event(event: dict) -> None:
                if event["event"] == "result":
                    self.store.add_result(run_id, result_from_event(event, i, log))
                elif event["event"] == "log_error":
                    self.store.add_result(run_id, log_error_result(event, i, log))
                elif event["event"] == "log_warning":
                    found.add(event, i, log)
                elif event["event"] == "trace":
                    self.store.add_trace(run_id, event["test"], event["functions"])
                elif event["event"] == "notice":
                    notice(event)

            tags = worker_tags(specs, exclude)
            result = run_odoo(env, odoo_args(env, db=db, logfile=log, test_tags=tags,
                                             http_port=port, screenshots=rdir / "screenshots"),
                              rdir / f"worker-{i}.events", on_event=on_event, cancel=cancel,
                              timeout=timeout, stdout=rdir / f"worker-{i}.out", low_priority=lane.niced,
                              extra_env={"ODOOCI_TRACE_ROOTS": os.pathsep.join(trace_roots)} if trace_roots else None)
            if result.cancelled:
                return
            for stray in stray_traceback_results(rdir / f"worker-{i}.out", i):
                self.store.add_result(run_id, stray)
            reason = "the worker timed out" if result.timed_out else "the worker stopped during this test"
            for test_id in result.unfinished:
                self.store.add_result(run_id, {"test_id": test_id, **parse_test_id(test_id),
                                               "status": "error", "message": reason,
                                               "log_tail": tail_lines(log, 60), "worker": i,
                                               "logfile": str(log)})
            if result.timed_out:
                problems.append(f"worker {i} timed out after {timeout}s")
            elif result.returncode not in (0, 1):
                problems.append(f"worker {i} exited with code {result.returncode}; see {log}")

        jobs = [(work, (i, s), f"odoo-ci-worker-{i}") for i, s in enumerate(shards)]
        if at_install is not None:
            jobs.append((self._at_install_part,
                         (run_id, env, at_install, exclude, len(shards), rdir, cancel, dbs, problems, found,
                          list(known), trace_roots, notice, lane),
                         "odoo-ci-at-install"))
        # one start gate for the whole step (workers and at_install part start together): each process
        # checking it would pass on the same reading (spec Q2 sizes the 6 GB gate for such a step)
        lane.wait(run_id, cancel, "process")
        self._check(cancel)
        if len(jobs) == 1:
            target, job_args, _ = jobs[0]
            target(*job_args)
        else:
            threads = [threading.Thread(target=t, args=a, name=n) for t, a, n in jobs]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self._check(cancel)
        if not problems and test_index is not None:
            self._retry_browser_failures(run_id, env, prepared, len(shards), rdir, cancel, dbs, exclude, test_index,
                                         lane)
        self._check(cancel)
        if problems:
            self.store.update_run(run_id, error="; ".join(problems))
            return "error"
        counts = self.store.get_run(run_id)["counts"]
        return "failed" if counts.get("fail") or counts.get("error") else "passed"

    def _clone_for_tests(self, prepared: str, db: str, port: int, low_priority: bool = False) -> None:
        """Clone `prepared` for an Odoo testing on `port`, with the base URL runbot's database has
        relative to its port (pgdb.set_base_url_port). `low_priority`: the filestore is copied niced."""
        self.pg.clone(prepared, db, low_priority=low_priority)
        self.pg.set_base_url_port(db, port)

    def _retry_browser_failures(self, run_id: int, env: OdooEnv, prepared: str, workers: int, rdir: Path,
                                cancel: threading.Event, dbs: list[str], exclude: tuple[str, ...],
                                test_index, lane: Lane | None = None) -> None:
        """Retry the failed browser tests once, in one process on a fresh clone of the prepared
        database (spec "Tours"): a test that passes then is labelled `flaky`, with what it logged.
        The retry's own results are not stored. A run that ran beside a foreground run (lane.contended)
        retries however many failed: their shared cause is known (CPU), not one to give up on."""
        lane = self.lane(lane)
        results = self.store.results(run_id, ["fail", "error"])
        modules = {r["module"] for r in results if r.get("module")}
        if not modules:
            return
        specs = retry_candidates(results, test_index(modules), workers, limit=None)
        if len(specs) > MAX_RETRIED and not lane.is_contended(run_id):
            self.store.add_warning(run_id, f"{len(specs)} browser tests failed: not retried (more than "
                                           f"{MAX_RETRIED} points to a shared cause, not flakiness)")
            return
        if not specs:
            return
        lane.wait(run_id, cancel, "retry")  # background: once the foreground lane is idle (two-lanes spec)
        lane.wait(run_id, cancel, "process")
        if cancel.is_set():
            return
        db = f"{prepared}_retry"
        dbs.append(db)
        port = lane.port(workers + 1)
        self._clone_for_tests(prepared, db, port, lane.niced)
        events: list[dict] = []
        run_odoo(env, odoo_args(env, db=db, logfile=rdir / "retry.log", test_tags=worker_tags(specs, exclude),
                                http_port=port, screenshots=rdir / "screenshots"),
                 rdir / "retry.events", on_event=events.append, cancel=cancel,
                 timeout=lane.timeout(self.cfg.run_timeout), stdout=rdir / "retry.out", low_priority=lane.niced)
        retried = retry_statuses(events)
        ids = flaky_ids(results, retried)
        if ids:
            self.store.set_labels({result_id: "flaky" for result_id in ids})
            passed = sum(1 for status in retried.values() if status == "pass")
            self.store.add_warning(run_id, f"{passed} of {len(specs)} failed browser tests passed on a retry "
                                           "on a fresh database: labelled flaky")

    def _at_install_part(self, run_id: int, env: OdooEnv, plan: AtInstall, exclude: tuple[str, ...],
                         worker: int, rdir: Path, cancel: threading.Event, dbs: list[str],
                         problems: list[str], found: WarningCollector, known: list[dict] = (),
                         trace_roots: list[str] | None = None, notice=lambda event: None,
                         lane: Lane | None = None) -> None:
        """Mirror runbot's at_install build: install `plan.install` on a fresh DB, running the
        planned at_install tests in install order."""
        lane = self.lane(lane)
        if cancel.is_set():
            return
        db = f"{self.run_db(run_id)}_ati"
        dbs.append(db)
        self.pg.drop(db)
        log = rdir / "at_install.log"
        errors: list[dict] = []

        def on_event(event: dict) -> None:
            if event["event"] == "result":
                self.store.add_result(run_id, result_from_event(event, worker, log, queries=False))
            elif event["event"] == "log_error":
                errors.append(event)
                for logged in without_known([log_error_result(event, worker, log)], known):
                    self.store.add_result(run_id, logged)
            elif event["event"] == "log_warning":
                found.add(event, worker, log)
            elif event["event"] == "trace":
                self.store.add_trace(run_id, event["test"], event["functions"])
            elif event["event"] == "notice":
                notice(event)

        result = run_odoo(env, odoo_args(env, db=db, logfile=log, install=plan.install,
                                         test_tags=at_install_tags(plan.specs, exclude),
                                         http_port=lane.port(worker),
                                         screenshots=rdir / "screenshots"),
                          rdir / "at_install.events", on_event=on_event, cancel=cancel,
                          timeout=lane.timeout(self.cfg.run_timeout), stdout=rdir / "at_install.out",
                          low_priority=lane.niced,
                          extra_env={"ODOOCI_TRACE_ROOTS": os.pathsep.join(trace_roots)} if trace_roots else None)
        if result.cancelled:
            return
        for stray in without_known(stray_traceback_results(rdir / "at_install.out", worker), known):
            self.store.add_result(run_id, stray)
        for test_id in result.unfinished:
            self.store.add_result(run_id, {"test_id": test_id, **parse_test_id(test_id),
                                           "status": "error", "message": "the at_install part stopped "
                                                                         "during this test",
                                           "log_tail": tail_lines(log, 60), "worker": worker,
                                           "logfile": str(log)})
        if result.timed_out or result.returncode not in (0, 1):
            message, problem = plan.failure(result.returncode)
            self.store.add_result(run_id, {
                "test_id": "install", "module": None, "klass": None, "method": None, "status": "error",
                "duration": None, "message": message,
                "traceback": install_traceback(errors),
                "log_tail": tail_lines(log, 60), "worker": worker, "logfile": str(log)})
            problems.append(problem)
