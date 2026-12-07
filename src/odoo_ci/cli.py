"""odoo-ci command line. Every command takes --json; shapes are documented in docs/cli-json.md."""
from __future__ import annotations

import json
import re
import sys
import time
import tomllib
import webbrowser
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path
from typing import Optional

import typer
from rich.text import Text

from . import config as config_mod
from . import discovery
from . import layout
from .client import DaemonClient, WaitTimeout
from .config import load_config
from .doctor import check_config, check_remotes, check_version, is_client_repo, next_step, run_checks
from .errors import OdooCiError
from .gitutil import repo_root, rev_parse
from . import ui
from .follow import Detached, follow
from .hooks import decide, install_hook, read_push_refs, uninstall_hook
from .project import load_settings, resolve_project

HELP = {"help_option_names": ["-h", "--help"]}
EXAMPLES: dict[str, list[tuple[str, str]]] = {
    "run": [("odoo-ci run", "fast: the tests your change can affect, followed live"),
            ("odoo-ci run --full", "everything runbot runs; do this before asking for review"),
            ("odoo-ci run -m psae_x --detach", "one module's tests; return at once")],
    "watch": [("odoo-ci watch 42", "follow run 42 until it ends")],
    "status": [("odoo-ci status", "this repo's latest runs"),
               ("odoo-ci status 42", "one run: verdict, your failures, next step")],
    "results": [("odoo-ci results 42 --status fail,error", "failed and errored results only"),
                ("odoo-ci results 42 --status warn", "the WARNINGs that turn runbot's build yellow")],
    "failures": [("odoo-ci failures 42", "yours first; baseline failures counted"),
                 ("odoo-ci failures 42 --label baseline", "the ones also failing on the base branch")],
    "failure": [("odoo-ci failure 345", "message, traceback, log tail, screenshots")],
    "explain": [("odoo-ci explain 42", "why these tests, grouped by rule"),
                ("odoo-ci explain 42 --all", "every class with its reasons")],
    "rerun-failed": [("odoo-ci rerun-failed 42", "only the failures of run 42")],
    "cancel": [("odoo-ci cancel 42", "stop run 42")],
    "baseline status": [("odoo-ci baseline status", "the base-branch run used for the labels")],
    "baseline run": [("odoo-ci baseline run", "run the base branch's tests now (asks if a background one runs)"),
                     ("odoo-ci baseline run --replace", "cancel the running background baseline, run one now"),
                     ("odoo-ci baseline run --keep --follow", "let the running background baseline give the labels; follow it")],
    "sources status": [("odoo-ci sources status", "tracked Odoo commits and the last fetch")],
    "sources fetch": [("odoo-ci sources fetch", "git fetch the Odoo sources now"),
                      ("odoo-ci sources fetch --no-wait",
                       "start it in the background; `odoo-ci sources status` follows it")],
    "daemon start": [("odoo-ci daemon start", "start it (other commands do it for you)")],
    "daemon restart": [("odoo-ci daemon restart --when-idle", "after editing config.toml: restart once the running run is done")],
    "daemon stop": [("odoo-ci daemon stop", "stop it, e.g. after upgrading odoo-ci")],
    "daemon status": [("odoo-ci daemon status", "is it running?")],
    "config init": [("odoo-ci config init", "find odoo and enterprise checkouts by content under ~/odoo-dev, "
                                            "~/odoo, ~/Dev, ~/src, ~/work; ends with doctor's checks"),
                    ("odoo-ci config init --root ~/work", "look there instead of the default roots"),
                    ("odoo-ci config init --from ~/Dev/odools.toml", "import the version profiles of an odools.toml"),
                    ("odoo-ci config init --json", "what it found and wrote, for agents")],
    "config exclusions": [("odoo-ci config exclusions https://psrunbot12.odoo.com/runbot/static/build/"
                           "807576-18-0/logs/test_post_install.txt", "the build's excluded tests, for your config")],
    "hook install": [("odoo-ci hook install", "test each push of this repo (pre-push hook)")],
    "hook uninstall": [("odoo-ci hook uninstall", "remove odoo-ci's pre-push hook")],
    "hook run": [("odoo-ci hook run < refs", "what the hook runs; reads git's pushed refs on stdin")],
    "dashboard": [("odoo-ci dashboard", "open the runs, failures and details in your browser")],
    "doctor": [("odoo-ci doctor", "check the setup; every problem comes with its fix"),
               ("odoo-ci doctor --repo ~/Dev/custom/psae-acme", "also check a client repo")],
}
TOP_EPILOG = ("New here? odoo-ci doctor checks your setup, and docs/guide.md in the odoo-ci repo explains "
              "the daily loop.\n\n"
              "The daily loop: odoo-ci run, then odoo-ci failures N, fix, then odoo-ci rerun-failed N; "
              "odoo-ci run --full before asking for review.\n\n"
              "Agents: add --json to any command (docs/cli-json.md in the odoo-ci repo).")


def _examples(name: str) -> str:
    return "Examples:\n\n" + "\n\n".join(f"{command}   {what}" for command, what in EXAMPLES[name])


app = typer.Typer(no_args_is_help=True, context_settings=HELP, epilog=TOP_EPILOG,
                  help="Local, change-aware runbot for Odoo PS client repos.")
sources_app = typer.Typer(no_args_is_help=True, context_settings=HELP, help="Odoo/enterprise source snapshots.")
daemon_app = typer.Typer(no_args_is_help=True, context_settings=HELP, help="The background daemon.")
config_app = typer.Typer(no_args_is_help=True, context_settings=HELP, help="Configuration.")
app.add_typer(sources_app, name="sources")
app.add_typer(daemon_app, name="daemon")
app.add_typer(config_app, name="config")
baseline_app = typer.Typer(no_args_is_help=True, context_settings=HELP,
                           help="Full runs of the base branch; failures that also fail there are 'baseline'.")
app.add_typer(baseline_app, name="baseline")
hook_app = typer.Typer(no_args_is_help=True, context_settings=HELP,
                       help="The git pre-push hook: test the commit you push.")
app.add_typer(hook_app, name="hook")


def _print_version(value: bool) -> None:
    if value:
        from . import __version__
        typer.echo(f"odoo-ci {__version__}")
        raise typer.Exit()


@app.callback()
def _main(version: bool = typer.Option(False, "--version", callback=_print_version, is_eager=True,
                                       help="Print the odoo-ci build and exit.")) -> None:
    """Local, change-aware runbot for Odoo PS client repos."""

EXIT_BY_STATUS = {"passed": 0, "failed": 1}
FINISHED = ("passed", "failed", "error")
ON_BASE_MODES = ("baseline", "basecheck")  # runs of the base branch, not of your working tree
LABELS = ("new", "changed", "flaky", "baseline", "unlabelled")
ODOOLS = Path("~/Dev/odools.toml")


def _complete_run_ids(incomplete: str) -> list[str]:
    """Recent run ids of the repo in the current directory, if the daemon is up (never starts it)."""
    try:
        client = _client()
        if not client.healthy():
            return []
        runs = client.call("GET", "/runs", params={"repo": str(Path.cwd()), "limit": 20},
                           timeout=0.5)["runs"]
    except Exception:  # completion must never print a traceback into the user's shell
        return []
    return [str(r["id"]) for r in runs if str(r["id"]).startswith(incomplete)]


def _complete_labels(incomplete: str) -> list[str]:
    return [label for label in LABELS if label.startswith(incomplete)]


def _run_id_argument(help_text: str = "Run id."):
    return typer.Argument(..., help=help_text, autocompletion=_complete_run_ids)


def _json_option():
    return typer.Option(False, "--json", help="Machine-readable output (see docs/cli-json.md).")


def _client() -> DaemonClient:
    return DaemonClient(load_config())


def _fail(message: str, code: int = 2, hint: str | None = None):
    typer.echo(f"odoo-ci: {message}", err=True)
    if hint:
        typer.echo(f"  fix: {hint}", err=True)
    raise typer.Exit(code)


def _get_client(warn_stale: bool = True) -> DaemonClient:
    try:
        client = _client()
    except OdooCiError as e:
        _fail(str(e), hint=e.hint)
    if warn_stale and client.stale_daemon():
        typer.echo("odoo-ci: the daemon runs older odoo-ci code than this command\n"
                   "  fix: odoo-ci daemon stop (the next command starts the new one)", err=True)
    return client


def _call(client: DaemonClient, method: str, path: str, **kwargs) -> dict:
    try:
        return client.call(method, path, **kwargs)
    except OdooCiError as e:
        _fail(str(e), hint=e.hint)


def _emit(data: dict, as_json: bool, human: Callable[[dict], None]) -> None:
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
    else:
        human(data)


def _console():
    return ui.make_console()


def _show_run(client: DaemonClient, run: dict) -> None:
    """The run summary, with its failures when it has some."""
    counts = run.get("counts") or {}
    failures: list[dict] = []
    if counts.get("fail") or counts.get("error"):
        failures = _call(client, "GET", f"/runs/{run['id']}/results",
                         params={"status": "fail,error"})["results"]
    new_warnings: list[dict] = []
    if (run.get("log_warnings") or {}).get("new"):
        new_warnings = _call(client, "GET", f"/runs/{run['id']}/results",
                             params={"status": "warn", "label": "new"})["results"]
    ui.render_run(_console(), run, failures, now=time.time(), new_warnings=new_warnings)


def _follow_and_report(client: DaemonClient, run_id: int) -> None:
    """Follow a run live, then show its summary; exits with the run's exit code."""
    con = _console()
    try:
        run = follow(client, run_id, con)
    except Detached:
        con.print(f"detached: run {run_id} keeps going {ui.DOT} follow it: odoo-ci watch {run_id} "
                  f"{ui.DOT} stop it: odoo-ci cancel {run_id}")
        raise typer.Exit(130)
    except OdooCiError as e:
        _fail(str(e), hint=e.hint)
    con.print()
    _show_run(client, run)
    raise typer.Exit(EXIT_BY_STATUS.get(run["status"], 2))


def _wait_and_report(client: DaemonClient, run_id: int, timeout: int, as_json: bool) -> None:
    if not as_json and ui.interactive():
        _follow_and_report(client, run_id)

    def progress(run: dict) -> None:
        phase = f" / {run['phase']}" if run.get("phase") else ""
        typer.echo(f"run {run_id}: {run['status']}{phase}", err=True)

    try:
        run = client.wait(run_id, timeout, None if as_json else progress)
    except WaitTimeout as e:
        _emit(e.run, as_json, lambda r: _show_run(client, r))
        raise typer.Exit(3)
    except OdooCiError as e:
        _fail(str(e), hint=e.hint)
    _emit(run, as_json, lambda r: _show_run(client, r))
    raise typer.Exit(EXIT_BY_STATUS.get(run["status"], 2))


@app.command(epilog=_examples("run"))
def run(
    fast: bool = typer.Option(False, "--fast", help="Only the tests the change can affect (the default)."),
    full: bool = typer.Option(False, "--full", help="Every test of every installed module (= runbot)."),
    module: Optional[list[str]] = typer.Option(None, "--module", "-m", help="Tests of this module (repeatable)."),
    tags: Optional[str] = typer.Option(None, "--tags", help="Raw Odoo --test-tags spec."),
    failed: bool = typer.Option(False, "--failed", help="Rerun the failures of this repo's latest finished run."),
    committed: bool = typer.Option(False, "--committed", help="Test the last commit (HEAD) as runbot "
                                   "will, ignoring uncommitted and untracked files."),
    no_reuse: bool = typer.Option(False, "--no-reuse", help="Run even when an earlier run had the same "
                                  "tree, sources and tests (its results are reused otherwise)."),
    repo: Path = typer.Option(Path("."), "--repo", help="Any path inside the client repo."),
    wait: bool = typer.Option(False, "--wait", help="Block until the run finishes."),
    detach: bool = typer.Option(False, "--detach", help="Return at once instead of following the run."),
    timeout: int = typer.Option(3600, "--timeout", help="Seconds to wait with --wait."),
    as_json: bool = _json_option(),
):
    """Queue a test run. Default: the tests your change can affect (fast; see `odoo-ci explain`)."""
    chosen = [name for name, on in (("fast", fast), ("full", full), ("module", bool(module)),
                                    ("tags", tags is not None), ("failed", failed)) if on]
    if len(chosen) > 1:
        _fail("choose only one of --fast, --full, --module, --tags, --failed")
    mode = chosen[0] if chosen else "fast"
    client = _get_client()
    body = {"repo": str(repo.resolve()), "mode": mode, "modules": module or [], "tags": tags,
            "from_run": None, "committed": committed, "reuse": not no_reuse}
    if mode == "failed":
        runs = _call(client, "GET", "/runs", params={"repo": body["repo"], "limit": 50})["runs"]
        finished = [r for r in runs if r["status"] in FINISHED and r.get("mode") not in ON_BASE_MODES]
        if not finished:
            _fail("no finished run to take failures from", hint="start one with `odoo-ci run`")
        body["from_run"] = finished[0]["id"]
        body["committed"] = committed or bool((finished[0].get("args") or {}).get("committed"))
    run_id = _call(client, "POST", "/runs", json=body)["run_id"]
    if wait:
        _wait_and_report(client, run_id, timeout, as_json)
    if not as_json and not detach and ui.interactive():
        _follow_and_report(client, run_id)
    _emit({"run_id": run_id}, as_json,
          lambda d: _console().print(f"run {run_id} queued {ui.DOT} follow it: odoo-ci watch {run_id}"))


@app.command(epilog=_examples("watch"))
def watch(run_id: int = _run_id_argument("The run to follow.")):
    """Follow a run live until it ends, then show its summary (Ctrl-C detaches; the run goes on)."""
    _follow_and_report(_get_client(), run_id)


@app.command(epilog=_examples("status"))
def status(
    run_id: Optional[int] = typer.Argument(None, help="Run id; omit to list this repo's latest runs.",
                                           autocompletion=_complete_run_ids),
    repo: Path = typer.Option(Path("."), "--repo"),
    limit: int = typer.Option(10, "--limit"),
    as_json: bool = _json_option(),
):
    """Show one run, or the latest runs of this repo."""
    client = _get_client()
    if run_id is not None:
        _emit(_call(client, "GET", f"/runs/{run_id}"), as_json, lambda r: _show_run(client, r))
        return
    _emit(_call(client, "GET", "/runs", params={"repo": str(repo.resolve()), "limit": limit}),
          as_json, lambda d: ui.render_runs(_console(), d["runs"], now=time.time(),
                                            held=_held_texter(client, d["runs"])))


def _held_texter(client, runs: list[dict]) -> Callable[[dict], str] | None:
    """ui.held_text for these runs, with the daemon's memory reading and foreground activity; None when
    none of them is held (no /health call)."""
    if not any(r and r.get("held") for r in runs):
        return None
    cfg = client.cfg
    try:
        health = client.call("GET", "/health") or {}
    except OdooCiError:
        health = {}
    memory = health.get("memory") or {}
    foreground = (health.get("lanes") or {}).get("foreground") or {}
    busy = foreground.get("running") is not None or bool(foreground.get("queued"))
    kwargs = {"hours": getattr(cfg, "background_hours", None),
              "idle_minutes": getattr(cfg, "background_idle_minutes", 0),
              "min_gb": memory.get("min_gb", getattr(cfg, "background_min_available_gb", 6)),
              "available_gb": memory.get("available_gb"),
              "last_active": None if busy else foreground.get("last_active"), "now": time.time()}
    return lambda run: ui.held_text(run, **kwargs)


@app.command(epilog=_examples("results"))
def results(
    run_id: int = _run_id_argument(),
    status_filter: Optional[str] = typer.Option(None, "--status", help="e.g. fail,error or warn"),
    as_json: bool = _json_option(),
):
    """List the results of a run."""
    params = {"status": status_filter} if status_filter else {}
    _emit(_call(_get_client(), "GET", f"/runs/{run_id}/results", params=params), as_json,
          lambda d: ui.render_results(_console(), d["results"]))


@app.command(epilog=_examples("failures"))
def failures(
    run_id: int = _run_id_argument(),
    label: Optional[str] = typer.Option(None, "--label", help="new, changed, flaky, baseline or unlabelled.",
                                        autocompletion=_complete_labels),
    show_all: bool = typer.Option(False, "--all", help="Also list the baseline failures one by one."),
    as_json: bool = _json_option(),
):
    """List the failed and errored results of a run: yours first, not-yours collapsed."""
    params = {"status": "fail,error"}
    if label is not None:
        if label not in LABELS:
            _fail("--label must be new, changed, flaky, baseline or unlabelled")
        params["label"] = label
    client = _get_client()

    def human(d: dict) -> None:
        run = _call(client, "GET", f"/runs/{run_id}") or {}
        ui.render_failures(_console(), d["results"], run_id=run_id, show_baseline=show_all or label == "baseline",
                           on_base=run.get("mode") in ui.ON_BASE)

    _emit(_call(client, "GET", f"/runs/{run_id}/results", params=params), as_json, human)


@app.command(epilog=_examples("failure"))
def failure(result_id: int, as_json: bool = _json_option()):
    """Show one result: message, traceback, log tail, screenshots."""
    client = _get_client()

    def human(r: dict) -> None:
        run = _call(client, "GET", f"/runs/{r['run_id']}") or {}
        yellow = bool((run.get("counts") or {}).get("warn")) and ui.hidden_by_yellow(r)
        if yellow:  # unless another failure turns runbot's build red
            yellow = ui.runbot_yellow(_call(client, "GET", f"/runs/{r['run_id']}/results",
                                            params={"status": "fail,error"})["results"])
        ui.render_failure(_console(), r, root=run.get("project_root"), on_base=run.get("mode") in ui.ON_BASE,
                          yellow=yellow)

    _emit(_call(client, "GET", f"/results/{result_id}"), as_json, human)


@app.command(epilog=_examples("explain"))
def explain(run_id: int = _run_id_argument(),
            show_all: bool = typer.Option(False, "--all", help="Every selected class with its reasons."),
            as_json: bool = _json_option()):
    """Why each test of a fast run was selected, grouped by rule."""
    run = _call(_get_client(), "GET", f"/runs/{run_id}")
    data = {"run_id": run_id, "mode": run["mode"], "tags_spec": run.get("tags_spec"),
            "selection": run.get("selection")}
    _emit(data, as_json, lambda d: ui.render_explain(_console(), d, show_all=show_all))


@baseline_app.command("status", epilog=_examples("baseline status"))
def baseline_status(repo: Path = typer.Option(Path("."), "--repo"), as_json: bool = _json_option()):
    """The baseline for the current sources and base commit, and any pending one."""
    client = _get_client()
    data = _call(client, "GET", "/baseline", params={"repo": str(repo.resolve())})
    _emit(data, as_json, lambda d: ui.render_baseline(_console(), d, now=time.time(),
                                                      held=_held_texter(client, [d.get("pending")])))


KEEP_HINT = "odoo-ci baseline run --replace starts one in the foreground now"


@baseline_app.command("run", epilog=_examples("baseline run"))
def baseline_run(
    repo: Path = typer.Option(Path("."), "--repo"),
    replace: bool = typer.Option(False, "--replace", help="If the project's background baseline is running, "
                                 "cancel it and run this one in the foreground now."),
    keep: bool = typer.Option(False, "--keep", help="If the project's background baseline is running, let it "
                              "give the labels: queue nothing (the default without a terminal)."),
    follow_run: bool = typer.Option(False, "--follow", help="Follow the new (or kept) baseline."),
    wait: bool = typer.Option(False, "--wait"),
    timeout: int = typer.Option(14400, "--timeout"),
    as_json: bool = _json_option(),
):
    """Run the base branch's tests now, in the foreground lane with all workers. If the project's background
    baseline is already running, keep it (it gives the labels) or replace it: asked in a terminal."""
    if replace and keep:
        _fail("--replace and --keep exclude each other")
    client = _get_client()
    root = str(repo.resolve())
    on_running = "replace" if replace else "keep" if keep else _ask_on_running(client, root, as_json)
    body = {"repo": root, "mode": "baseline", "modules": [], "tags": None, "from_run": None,
            "on_running": on_running}
    reply = _call(client, "POST", "/runs", json=body)
    run_id = reply["run_id"]
    kept = reply.get("kept") is not None
    data = {**reply, "next": KEEP_HINT} if kept else reply

    def human(_d: dict) -> None:
        if kept:
            run = _call(client, "GET", f"/runs/{run_id}")
            _console().print(f"baseline run {run_id} is running in the background ({ui.progress_text(run)}) "
                             f"and will label your runs; {KEEP_HINT}")
            return
        replaced = "".join(f" {ui.DOT} run {old} was cancelled" for old in reply.get("replaced") or [])
        _console().print(f"baseline run {run_id} queued{replaced} {ui.DOT} follow it: odoo-ci watch {run_id}")

    if wait or follow_run:  # the kept or the new run
        if not as_json:
            human(data)
        _wait_and_report(client, run_id, timeout, as_json)
    _emit(data, as_json, human)


def _ask_on_running(client, root: str, as_json: bool) -> str | None:
    """With no flag: "replace" or "keep" when the project's background baseline is running (asked in a
    terminal, keep otherwise), else None (nothing to decide)."""
    pending = (_call(client, "GET", "/baseline", params={"repo": root}) or {}).get("pending")
    if not (pending and pending["status"] == "running"
            and (pending.get("lane") == "background" or (pending.get("args") or {}).get("background"))):
        return None
    if as_json or not ui.interactive():
        return "keep"
    runs = (_call(client, "GET", "/runs", params={"repo": root, "limit": 50}) or {}).get("runs") or []
    reference = next((r for r in runs if r["mode"] == "baseline" and r["id"] != pending["id"]
                      and r["status"] in ("passed", "failed")), None)
    left = ui.remaining_text(pending, reference, time.time())
    con = _console()
    con.print(f"baseline run {pending['id']} is running in the background ({ui.progress_text(pending)}"
              f"{f' {ui.DOT} {left}' if left else ''}): replace it with one in the foreground now (all "
              "workers; its work so far is lost), or keep it (it gives the labels)?")
    answer = typer.prompt("r replace / k keep", default="k").strip().lower()
    return "replace" if answer.startswith("r") else "keep"


@app.command("rerun-failed", epilog=_examples("rerun-failed"))
def rerun_failed(
    run_id: int = _run_id_argument(),
    wait: bool = typer.Option(False, "--wait"),
    detach: bool = typer.Option(False, "--detach", help="Return at once instead of following the run."),
    timeout: int = typer.Option(3600, "--timeout"),
    as_json: bool = _json_option(),
):
    """Queue a run of only the failures of RUN_ID."""
    client = _get_client()
    new_id = _call(client, "POST", f"/runs/{run_id}/rerun-failed")["run_id"]
    if wait:
        _wait_and_report(client, new_id, timeout, as_json)
    if not as_json and not detach and ui.interactive():
        _follow_and_report(client, new_id)
    _emit({"run_id": new_id}, as_json,
          lambda d: _console().print(f"run {new_id} queued {ui.DOT} follow it: odoo-ci watch {new_id}"))


@app.command(epilog=_examples("cancel"))
def cancel(run_id: int = _run_id_argument(), as_json: bool = _json_option()):
    """Cancel a queued or running run."""
    data = _call(_get_client(), "POST", f"/runs/{run_id}/cancel")
    _emit(data, as_json, lambda d: typer.echo("cancelled" if d["cancelled"] else "nothing to cancel"))


@sources_app.command("status", epilog=_examples("sources status"))
def sources_status(as_json: bool = _json_option()):
    """Tracked Odoo/enterprise commits per version, and the last daily fetch."""
    _emit(_call(_get_client(), "GET", "/sources"), as_json,
          lambda d: ui.render_sources(_console(), d, now=time.time()))


@sources_app.command("fetch", epilog=_examples("sources fetch"))
def sources_fetch(no_wait: bool = typer.Option(False, "--no-wait",
                                               help="Start the fetch and return; `odoo-ci sources status` follows it."),
                  as_json: bool = _json_option()):
    """git fetch every configured source now, and follow it until it ends."""
    client = _get_client()
    started = _call(client, "POST", "/sources/fetch")
    if "fetch" not in started:
        _fail("the daemon runs older odoo-ci code than this command",
              hint="odoo-ci daemon stop (the next command starts the new one)")
    job = started["fetch"]
    if no_wait:
        _emit({**job, "started": started.get("started", True)}, as_json, lambda d: typer.echo(f"fetch {d['state']}: odoo-ci sources status follows it"))
        return
    con = _console()
    printed: set[str] = set()

    def show_done(current: dict) -> None:
        for key, source in current["sources"].items():
            if key not in printed and source["state"] in ui.FETCH_DONE:
                printed.add(key)
                ui.render_fetch_source(con, key, source)

    if not as_json:
        count = len(job["sources"])
        if started.get("started", True):
            parallel = min(count, client.cfg.fetch_parallel)
            con.print(f"fetching {ui.plural(count, 'source')} ({parallel} at a time)")
        else:
            con.print(f"joined the fetch started {ui.ago(job['started_at'], time.time())}")
    try:
        final = client.wait_fetch(job["id"], on_change=None if as_json else show_done)
    except KeyboardInterrupt:
        typer.echo("stopped waiting; the fetch goes on: odoo-ci sources status")
        raise typer.Exit(130)
    except OdooCiError as e:
        _fail(str(e), hint=e.hint)
    if not as_json:
        show_done(final)
        for key, source in final["sources"].items():
            if key not in printed:
                printed.add(key)
                con.print(f"{key:<24}{source['state']}")
        ui.render_fetch_summary(con, final)
    else:
        typer.echo(json.dumps(final, indent=2, default=str))
    if final["state"] != "finished" or any(s["state"] != "ok" for s in final["sources"].values()):
        raise typer.Exit(1)


@daemon_app.command("start", epilog=_examples("daemon start"))
def daemon_start():
    """Start the daemon (other commands start it automatically)."""
    client = _get_client()
    try:
        client.ensure_running()
    except OdooCiError as e:
        _fail(str(e), hint=e.hint)
    typer.echo(f"daemon running (pid {_call(client, 'GET', '/health')['pid']})")


WHEN_IDLE_HELP = ("Wait until the running run (and a running fetch) finishes; no queued run starts "
                  "meanwhile. Without it a running run is cancelled.")


@daemon_app.command("stop", epilog=_examples("daemon stop"))
def daemon_stop(when_idle: bool = typer.Option(False, "--when-idle", help=WHEN_IDLE_HELP)):
    """Stop the daemon; a running run is cancelled (unless --when-idle). Queued runs wait for the next start."""
    client = _get_client(warn_stale=False)  # stopping it is the fix the warning would suggest
    if not client.healthy():
        typer.echo("daemon not running")
        return
    body = _call(client, "POST", "/shutdown", json={"when_idle": when_idle, "restart": False})
    if _older_daemon(client, body):
        return
    if when_idle:
        typer.echo(_shutdown_text("stops", body))
        return
    _wait_gone(client, body)
    typer.echo(f"daemon stopped{_cancelled_text(body)}")


@daemon_app.command("restart", epilog=_examples("daemon restart"))
def daemon_restart(when_idle: bool = typer.Option(False, "--when-idle", help=WHEN_IDLE_HELP)):
    """Restart the daemon: it reads config.toml again and runs the installed odoo-ci code."""
    client = _get_client(warn_stale=False)
    if not client.healthy():
        daemon_start()
        return
    body = _call(client, "POST", "/shutdown", json={"when_idle": when_idle, "restart": True})
    if _older_daemon(client, body):
        daemon_start()
        return
    if when_idle:
        typer.echo(_shutdown_text("restarts", body))
        return
    _wait_gone(client, body)
    pid = client.wait_started(body.get("pid"))
    if pid is None:
        _fail("the daemon stopped but no new one answers",
              hint=f"`odoo-ci daemon start`; its log: {client.cfg.data_dir / 'daemon.log'}")
    typer.echo(f"daemon restarted (pid {pid}){_cancelled_text(body)}")


def _older_daemon(client, body: dict) -> bool:
    """A daemon from before `--when-idle` (its reply has no `when_idle`) stopped at once, cancelling a
    running run, and does not restart itself: say so once it is gone."""
    if "when_idle" in body:
        return False
    _wait_gone(client, body)
    typer.echo("the daemon was an older odoo-ci: it stopped at once (no --when-idle, no restart; "
               "`odoo-ci status` shows a run it cancelled)")
    return True


def _wait_gone(client, body: dict) -> None:
    """Return once the old daemon exited: a command started right after must not find it half gone."""
    if not client.wait_gone(body.get("pid")):
        pid = body.get("pid")
        _fail(f"the daemon (pid {pid or '?'}) is still running a minute after the stop request",
              hint=f"`kill {pid}`" if pid else "`pkill -f odoo_ci.daemon`")


def _running_runs(body: dict) -> list[int]:
    """Every run in progress (`running_runs`, since 2026-12-07), else the one `running`."""
    if body.get("running_runs") is not None:
        return list(body["running_runs"])
    return [body["running"]] if body.get("running") is not None else []


def _runs_words(ids: list[int]) -> str:
    return f"run {ids[0]}" if len(ids) == 1 else f"runs {', '.join(map(str, ids[:-1]))} and {ids[-1]}"


def _cancelled_text(body: dict) -> str:
    ids = _running_runs(body)
    if not ids:
        return ""
    return f"; {_runs_words(ids)} {'was' if len(ids) == 1 else 'were'} cancelled"


def _shutdown_text(verb: str, body: dict) -> str:
    running = _running_runs(body)
    if body.get("when_idle") and running:
        return (f"daemon {verb} when {_runs_words(running)} finish{'es' if len(running) == 1 else ''} "
                "(queued runs wait for the next daemon)")
    if body.get("fetching"):
        return f"daemon {verb} when the running fetch finishes"
    return f"daemon {verb} now (nothing is running)"


@daemon_app.command("status", epilog=_examples("daemon status"))
def daemon_status(as_json: bool = _json_option()):
    """Is the daemon running?"""
    client = _get_client()
    if not client.healthy():
        _emit({"ok": False}, as_json, lambda d: typer.echo("daemon not running"))
        raise typer.Exit(1)
    _emit(_call(client, "GET", "/health"), as_json, lambda d: typer.echo(_daemon_line(client, d)))


def _daemon_line(client, health: dict) -> str:
    """`daemon running (pid …, version …)`, then each lane's run and queue (a daemon with two lanes)."""
    line = f"daemon running (pid {health['pid']}, version {health['version']})"
    lanes = health.get("lanes")
    if not lanes:
        return line
    for name in ("foreground", "background"):
        lane = lanes.get(name) or {}
        parts = []
        if lane.get("running") is not None:
            run = _call(client, "GET", f"/runs/{lane['running']}") or {}
            what = run.get("phase") or run.get("status") or "running"
            workers = f", {lane['workers']} workers" if name == "background" and lane.get("workers") else ""
            parts.append(f"run {lane['running']} ({what}{workers})")
        if lane.get("queued"):
            parts.append(f"{lane['queued']} queued")
        if name == "background" and lane.get("held"):
            parts.append(f"waiting for {lane['held'].replace('_', ' ')}")
        line += f" {ui.DOT} {name}: {', '.join(parts) or 'idle'}"
    return line


def _git_repo_or_none(path: Path) -> Path | None:
    try:
        return repo_root(path)
    except OdooCiError:
        return None


@app.command("dashboard", epilog=_examples("dashboard"))
def dashboard(no_open: bool = typer.Option(False, "--no-open", help="Only print the address.")):
    """The local dashboard: every project's runs, a run's failures by label, one failure."""
    client = _get_client()
    _call(client, "GET", "/health")  # starts the daemon when it is not running
    url = f"http://127.0.0.1:{client.cfg.daemon_port}/"
    typer.echo(url)
    if not no_open:
        webbrowser.open(url)


@app.command("doctor", epilog=_examples("doctor"))
def doctor_command(
    repo: Optional[Path] = typer.Option(None, "--repo", help="Also check this client repo (default: the "
                                                             "current directory, when it is a git repo)."),
    as_json: bool = _json_option(),
):
    """Check the setup and say how to fix each problem: config, PostgreSQL, sources, venvs, Chrome, daemon, repo."""
    target = repo if repo is not None else _git_repo_or_none(Path.cwd())
    results = run_checks(config_mod.CONFIG_PATH, target, explicit=repo is not None)
    checks = [asdict(c) for c in results]
    ok = all(c["status"] != "fail" for c in checks)
    checked = target if repo is not None or (target is not None and is_client_repo(target)) else None
    step = next_step(results, checked, Path.cwd())

    def human(d: dict) -> None:
        con = _console()
        ui.render_checks(con, d["checks"])
        con.print(Text(f"next: {step}", style="bold"))

    _emit({"ok": ok, "checks": checks, "next": step}, as_json, human)
    raise typer.Exit(0 if ok else 1)


def _repo_root(repo: Path) -> Path:
    try:
        return repo_root(repo.resolve())
    except OdooCiError as e:
        _fail(str(e), hint=e.hint)


@hook_app.command("install", epilog=_examples("hook install"))
def hook_install(
    repo: Path = typer.Option(Path("."), "--repo", help="Any path inside the client repo."),
    force: bool = typer.Option(False, "--force", help="Replace another pre-push hook (a copy is kept)."),
):
    """Install the pre-push hook: each push runs the tests of the pushed commit. Whether `new`
    failures block the push or only warn: `hook = "block"` or `"warn"` (default) in the repo's
    .odoo-ci.toml or in config.toml's [general]."""
    root = _repo_root(repo)
    try:
        path = install_hook(root, force=force)
    except OdooCiError as e:
        _fail(str(e), hint=e.hint)
    try:
        mode = load_settings(root).hook
    except OdooCiError as e:  # installed anyway: say what it will do until the settings are fixed
        typer.echo(f"installed {path}, but {e}: the hook skips pushes until it is fixed")
        return
    if mode is None:
        try:
            mode = load_config().hook
        except OdooCiError as e:
            typer.echo(f"installed {path}, but {e}: the hook skips pushes until it is fixed")
            return
    what = ("blocks a push with failures of yours" if mode == "block"
            else "warns about failures of yours; the push goes on")
    typer.echo(f"installed {path} {ui.DOT} it {what} (hook = \"{mode}\") {ui.DOT} skip it once: git push --no-verify")


@hook_app.command("run", epilog=_examples("hook run"))
def hook_run(
    repo: Path = typer.Option(Path("."), "--repo", help="Any path inside the client repo."),
    as_json: bool = _json_option(),
):
    """What the pre-push hook runs: a fast run of HEAD, then pass, warn or block. Reads the pushed
    refs on stdin. Only failures that are yours block (with `hook = "block"`): odoo-ci being
    unable to run, a timeout or a push of another branch than HEAD never do."""
    run_id = None

    def finish(decision: str, reason: str) -> None:
        _emit({"run_id": run_id, "decision": decision, "reason": reason}, as_json,
              lambda d: typer.echo(f"odoo-ci pre-push: {decision}: {reason}", err=True))
        raise typer.Exit(1 if decision == "block" else 0)

    try:
        root = repo_root(repo.resolve())
        refs = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
        run_it, note = read_push_refs(refs, rev_parse(root, "HEAD") or "")
        if not run_it:
            finish("skip", "no pushed refs on stdin (git gives them to a pre-push hook)" if not refs.strip()
                   else "nothing to test: only deletions or tags are pushed")
        if note:
            typer.echo(f"odoo-ci pre-push: {note}", err=True)
        client = _client()
        cfg = client.cfg
        try:
            resolve_project(root, cfg)
        except OdooCiError as e:
            finish("skip", f"not an odoo-ci project ({e})")
        mode = load_settings(root).hook or cfg.hook
        body = {"repo": str(root), "mode": "fast", "modules": [], "tags": None, "from_run": None,
                "committed": True}
        run_id = client.call("POST", "/runs", json=body)["run_id"]
        typer.echo(f"odoo-ci pre-push: testing HEAD in run {run_id} {ui.DOT} skip: git push --no-verify",
                   err=True)
        deadline = time.monotonic() + cfg.hook_timeout

        def progress(current: dict) -> None:
            phase = current.get("phase")
            if current["status"] == "running" and phase:
                what = "running the tests" if phase == "tests" else ui.PHASES.get(phase, phase)
                typer.echo(f"odoo-ci pre-push: run {run_id}: {what}", err=True)

        run = client.wait(run_id, cfg.hook_timeout, on_change=progress)
        held = None
        while ui.labels_pending(run) and time.monotonic() < deadline:
            held = _baseline_held(client, cfg, root, run, deadline - time.monotonic())
            if held:
                break
            time.sleep(5)
            run = client.call("GET", f"/runs/{run_id}")
        if not as_json and run["status"] != "passed":
            try:
                _show_run(client, run)
            except (Exception, typer.Exit):  # the summary is a courtesy: never a reason to refuse a push
                pass
        if held:
            finish("warn", f"run {run_id}: its labels wait for the background baseline, which waits for "
                           f"{held}: odoo-ci baseline run starts it now")
        if ui.labels_pending(run):
            finish("warn", f"run {run_id} is still being labelled after the hook's timeout: odoo-ci status {run_id}")
        decision, reason = decide(run, mode)
        if decision == "block" and note:
            decision, reason = "warn", f"{reason} (HEAD, not the commit you push)"
        finish(decision, reason)
    except typer.Exit:
        raise
    except WaitTimeout:
        finish("warn", f"run {run_id} is still running after the hook's timeout: odoo-ci watch {run_id}")
    except Exception as e:  # odoo-ci being unable to test a push never blocks it
        hint = f" (fix: {e.hint})" if isinstance(e, OdooCiError) and e.hint else ""
        finish("warn", f"odoo-ci could not test this push: {e}{hint}; the push goes on")


def _baseline_held(client, cfg, root: Path, run: dict, remaining: float) -> str | None:
    """Why the run's labels wait only for a background baseline that cannot start within the hook's
    `remaining` seconds (the pending baseline's `held`: background_hours, memory, or
    background_idle_minutes after this very run), and not for a basecheck of its failures; else None."""
    try:
        pending = (client.call("GET", "/baseline", params={"repo": str(root)}) or {}).get("pending")
        if not (pending and pending["status"] == "queued" and (pending.get("args") or {}).get("background")):
            return None
        sources = {run["id"], run.get("reused_from")}
        runs = (client.call("GET", "/runs", params={"repo": str(root), "limit": 50}) or {}).get("runs") or []
    except OdooCiError:  # only a reason to stop waiting early: when unsure, keep waiting
        return None
    if any(r["mode"] == "basecheck" and r["status"] in ("queued", "running")
           and (r.get("args") or {}).get("from_run") in sources for r in runs):
        return None  # a basecheck labels the run first
    if "held" not in pending:  # a daemon from before two lanes: the gates as this config sets them
        from datetime import datetime

        held = config_mod.background_gate(cfg, datetime.now(), None)  # noqa: DTZ005 - the hours are local
        held = held or ("background_idle_minutes" if cfg.background_idle_minutes else None)
    else:
        held = pending.get("held")
    if held in ("background_hours", "memory"):
        return held
    if held == "background_idle_minutes":
        idle_until = (run.get("finished_at") or time.time()) + cfg.background_idle_minutes * 60
        return held if idle_until > time.time() + remaining else None
    return None


@hook_app.command("uninstall", epilog=_examples("hook uninstall"))
def hook_uninstall(repo: Path = typer.Option(Path("."), "--repo", help="Any path inside the client repo.")):
    """Remove odoo-ci's pre-push hook (another hook is left alone)."""
    removed = uninstall_hook(_repo_root(repo))
    typer.echo("removed the pre-push hook" if removed else "no odoo-ci pre-push hook here")


BUILD_NAME = re.compile(r"(?:^|/)\d+-(\d+)-(\d+)(?=[/_]|$)")  # runbot's build folders: 807576-18-0


@config_app.command("exclusions", epilog=_examples("config exclusions"))
def config_exclusions(
    source: str = typer.Argument(..., help="A runbot build's log (URL or file), e.g. its test_post_install.txt."),
    version: Optional[str] = typer.Option(None, "--version", help="The Odoo version (default: from the "
                                                                  "build name, e.g. 807576-18-0)."),
):
    """Print the excluded tests of a runbot build as `exclude_tests` for your config."""
    import httpx

    try:
        if source.startswith(("http://", "https://")):
            text = httpx.get(source, timeout=60, follow_redirects=True).raise_for_status().text
        else:
            text = Path(source).expanduser().read_text(errors="replace")
    except (OSError, httpx.HTTPError, httpx.InvalidURL, ValueError) as e:
        _fail(f"cannot read {source}: {e}", hint="pass a build log URL (https://psrunbotNN.odoo.com/runbot/static/"
                                                  "build/<id>-<v>/logs/test_post_install.txt) or a downloaded file")
    exclusions = config_mod.exclusions_from_log(text)
    if exclusions is None:
        _fail(f"{source} has no Odoo command line (--test-tags)",
              hint="use a test step's log: test_at_install.txt or test_post_install.txt")
    found = BUILD_NAME.search(source)
    version = version or (f"{found[1]}.{found[2]}" if found else None)
    if version is None:
        _fail("cannot tell the Odoo version from the source name", hint="pass --version 18.0")
    print(config_mod.exclusions_toml(version, exclusions))


NOTHING_WRITTEN_NEXT = "run the commands in versions.*.notes, then odoo-ci config init"
NOTHING_FOUND_NEXT = "pass --root PATH where your odoo checkouts live (or --from odools.toml), then odoo-ci config init"


@config_app.command("init", epilog=_examples("config init"))
def config_init(
    from_: Optional[Path] = typer.Option(None, "--from", help="odools.toml whose version profiles are the "
                                                              "checkouts to use, instead of looking for them."),
    root: Optional[list[Path]] = typer.Option(None, "--root", help="Where to look for Odoo checkouts "
                                              "(repeatable; default: ~/odoo-dev, ~/odoo, ~/Dev, ~/src, ~/work). "
                                              "It finds odoo, enterprise and design-themes by their content, "
                                              "whatever the folders are called."),
    force: bool = typer.Option(False, "--force", help="Rewrite the config instead of adding the versions "
                                                      "it lacks."),
    as_json: bool = _json_option(),
):
    """Write the odoo-ci config from the Odoo checkouts and venvs it finds, then run doctor's checks on it."""
    target = config_mod.CONFIG_PATH
    con = _console()
    if from_ is not None and root:
        _fail("pass --from or --root, not both", hint="--from imports odools profiles; --root walks folders")
    odools = (from_ or ODOOLS).expanduser()
    if from_ is not None and not odools.exists():
        _fail(f"{odools} not found", hint="pass the right --from PATH, or omit --from to look for your folders")
    try:
        found = discovery.discover(root or layout.DEFAULT_ROOTS, odools, from_odools=from_ is not None)
    except (OSError, tomllib.TOMLDecodeError, KeyError, TypeError, AttributeError) as e:
        if from_ is None:
            raise  # only reading the --from file is blamed on odools.toml
        _fail(f"cannot read {odools}: {e}", hint="fix the file, or omit --from to look for your folders")
    if not as_json:
        ui.render_discovery(con, found)
    versions = {v: plan.config_entry() for v, plan in found.versions.items() if plan.written}
    origin = f"the version profiles of {odools}" if from_ is not None else "the Odoo checkouts it found"
    if not versions:
        if as_json:  # the notes hold the commands; print them before failing
            step = NOTHING_WRITTEN_NEXT if any(p.notes for p in found.versions.values()) else NOTHING_FOUND_NEXT
            _emit(_init_json(target, "none", [], found, [], step), True, lambda _: None)
        _fail("found no odoo checkout with a working venv",
              hint="pass --root PATH where they live (repeatable), or --from odools.toml; "
                   "the commands above create what is missing")
    if target.exists() and not force:
        try:
            written = config_mod.append_versions(target, versions)
        except OdooCiError as e:
            _fail(str(e), hint=e.hint)
        action = "added" if written else "unchanged"
        if not as_json:
            con.print(f"{target}: added {', '.join(written)}" if written
                      else f"{target} already has every version found; --force rewrites it")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(config_mod.config_text(versions, origin))
        written, action = list(versions), "wrote"
        if not as_json:
            con.print(f"wrote {target} from {origin}")
    check, cfg = check_config(target)
    checks = [check]
    if cfg is not None:
        mine = replace(cfg, versions={v: vc for v, vc in cfg.versions.items() if v in found.versions})
        for vc in mine.versions.values():
            checks += check_version(vc)
        checks += check_remotes(mine)
    rows = [asdict(c) for c in checks]
    here = _git_repo_or_none(Path.cwd())
    step = "odoo-ci doctor" if here is not None and is_client_repo(here) else "odoo-ci doctor --repo <a client repo>"
    _emit(_init_json(target, action, written, found, rows, step), as_json, lambda _: (
        ui.render_checks(con, rows),
        con.print(Text(f"next: {step}", style="bold"))))


def _init_json(target: Path, action: str, written: list[str], found, checks: list[dict], step: str) -> dict:
    def source(choice) -> dict:
        s = choice.source
        return {"path": str(s.path), "branch": s.branch, "official": s.official, "fetched": s.fetched}

    return {"config": str(target), "action": action, "written": written,
            "versions": {v: {"written": v in written,
                             "venv": str(p.venv) if p.venv else None,
                             "sources": {k: source(c) for k, c in (("odoo", p.odoo), ("enterprise", p.enterprise))
                                         if c is not None},
                             "design_themes": ({"path": str(p.design_themes.source.path)}
                                               if p.design_themes else None),
                             "notes": [{"text": t, "warn": w} for t, w in p.notes]}
                         for v, p in found.versions.items()},
            "skipped": [{"kind": k.kind, "path": str(k.path), "reason": k.reason, "unsupported": k.unsupported}
                        for k in found.skipped],
            "checks": checks, "next": step}
