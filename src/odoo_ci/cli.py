"""odoo-ci command line. Every command takes --json; shapes are documented in docs/cli-json.md."""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Optional

import typer

from . import config as config_mod
from .client import DaemonClient, WaitTimeout
from .config import config_from_odools, load_config
from .errors import OdooCiError

app = typer.Typer(no_args_is_help=True, add_completion=False,
                  help="Local, change-aware runbot for Odoo PS client repos.")
sources_app = typer.Typer(no_args_is_help=True, help="Odoo/enterprise source snapshots.")
daemon_app = typer.Typer(no_args_is_help=True, help="The background daemon.")
config_app = typer.Typer(no_args_is_help=True, help="Configuration.")
app.add_typer(sources_app, name="sources")
app.add_typer(daemon_app, name="daemon")
app.add_typer(config_app, name="config")
baseline_app = typer.Typer(no_args_is_help=True,
                           help="Full runs of the base branch; failures that also fail there are 'baseline'.")
app.add_typer(baseline_app, name="baseline")

EXIT_BY_STATUS = {"passed": 0, "failed": 1}
FINISHED = ("passed", "failed", "error")
ON_BASE_MODES = ("baseline", "basecheck")  # runs of the base branch, not of your working tree
LABELS = ("new", "baseline", "unlabelled")


def _json_option():
    return typer.Option(False, "--json", help="Machine-readable output (see docs/cli-json.md).")


def _client() -> DaemonClient:
    return DaemonClient(load_config())


def _fail(message: str, code: int = 2):
    typer.echo(f"odoo-ci: {message}", err=True)
    raise typer.Exit(code)


def _get_client() -> DaemonClient:
    try:
        return _client()
    except OdooCiError as e:
        _fail(str(e))


def _call(client: DaemonClient, method: str, path: str, **kwargs) -> dict:
    try:
        return client.call(method, path, **kwargs)
    except OdooCiError as e:
        _fail(str(e))


def _emit(data: dict, as_json: bool, human: Callable[[dict], None]) -> None:
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
    else:
        human(data)


def _first_line(text: str | None) -> str:
    return text.splitlines()[0] if text else ""


def _print_run(run: dict) -> None:
    counts = run.get("counts") or {}
    summary = ", ".join(f"{n} {status}" for status, n in sorted(counts.items())) or "no results yet"
    typer.echo(f"run {run['id']} {run['status']}  [{run['mode']}] "
               f"{run.get('project_name', '')} {run.get('version', '')}".rstrip())
    typer.echo(f"  results: {summary}")
    if run.get("phase"):
        typer.echo(f"  phase: {run['phase']}")
    if run.get("error"):
        typer.echo(f"  error: {run['error']}")
    for warning in run.get("warnings") or []:
        typer.echo(f"  warning: {warning}")
    labels = run.get("labels") or {}
    if labels:
        parts = [f"{labels['new']} new" if labels.get("new") else "",
                 f"{labels['baseline']} baseline (not yours)" if labels.get("baseline") else "",
                 f"{labels['unlabelled']} unlabelled" if labels.get("unlabelled") else ""]
        typer.echo(f"  failures: {', '.join(p for p in parts if p)}")
    if labels.get("new"):
        typer.echo(f"  next: odoo-ci failures {run['id']} --label new")
    elif counts.get("fail") or counts.get("error"):
        typer.echo(f"  next: odoo-ci failures {run['id']}")


def _print_runs(data: dict) -> None:
    if not data["runs"]:
        typer.echo("no runs yet")
    for run in data["runs"]:
        _print_run(run)


def _name(r: dict) -> str:
    if r["test_id"].startswith("log:"):
        return r["test_id"] + (f" (during {r['klass']}.{r['method']})" if r.get("klass") else "")
    return f"{r['module']}:{r['klass']}.{r['method']}" if r.get("klass") else r["test_id"]


def _print_results(data: dict) -> None:
    if not data["results"]:
        typer.echo("no results")
    for r in data["results"]:
        name = _name(r)
        duration = f"{r['duration']:.1f}s" if r.get("duration") is not None else "-"
        label = r.get("label") or "-"
        typer.echo(f"{r['id']:>7}  {r['status']:<5}  {label:<9}  {name}  {duration}  "
                   f"{_first_line(r.get('message'))}")


def _print_failure(r: dict) -> None:
    typer.echo(f"result {r['id']} (run {r['run_id']}): {r['status']}  {_name(r)}")
    if r.get("message"):
        typer.echo(f"\n{r['message']}")
    if r.get("traceback"):
        typer.echo(f"\n{r['traceback']}")
    if r.get("log_tail"):
        typer.echo(f"\n--- log tail ({r.get('logfile')}) ---\n{r['log_tail']}")
    for shot in r.get("screenshots") or []:
        typer.echo(f"screenshot: {shot}")


def _wait_and_report(client: DaemonClient, run_id: int, timeout: int, as_json: bool) -> None:
    def progress(run: dict) -> None:
        phase = f" / {run['phase']}" if run.get("phase") else ""
        typer.echo(f"run {run_id}: {run['status']}{phase}", err=True)

    try:
        run = client.wait(run_id, timeout, None if as_json else progress)
    except WaitTimeout as e:
        _emit(e.run, as_json, _print_run)
        raise typer.Exit(3)
    except OdooCiError as e:
        _fail(str(e))
    _emit(run, as_json, _print_run)
    raise typer.Exit(EXIT_BY_STATUS.get(run["status"], 2))


@app.command()
def run(
    fast: bool = typer.Option(False, "--fast", help="Only the tests the change can affect (the default)."),
    full: bool = typer.Option(False, "--full", help="Every test of every installed module (= runbot)."),
    module: Optional[list[str]] = typer.Option(None, "--module", "-m", help="Tests of this module (repeatable)."),
    tags: Optional[str] = typer.Option(None, "--tags", help="Raw Odoo --test-tags spec."),
    failed: bool = typer.Option(False, "--failed", help="Rerun the failures of this repo's latest finished run."),
    repo: Path = typer.Option(Path("."), "--repo", help="Any path inside the client repo."),
    wait: bool = typer.Option(False, "--wait", help="Block until the run finishes."),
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
            "from_run": None}
    if mode == "failed":
        runs = _call(client, "GET", "/runs", params={"repo": body["repo"], "limit": 50})["runs"]
        finished = [r for r in runs if r["status"] in FINISHED and r.get("mode") not in ON_BASE_MODES]
        if not finished:
            _fail("no finished run to take failures from")
        body["from_run"] = finished[0]["id"]
    run_id = _call(client, "POST", "/runs", json=body)["run_id"]
    if wait:
        _wait_and_report(client, run_id, timeout, as_json)
    _emit({"run_id": run_id}, as_json,
          lambda d: typer.echo(f"run {run_id} queued; follow it with `odoo-ci status {run_id}`"))


@app.command()
def status(
    run_id: Optional[int] = typer.Argument(None, help="Run id; omit to list this repo's latest runs."),
    repo: Path = typer.Option(Path("."), "--repo"),
    limit: int = typer.Option(10, "--limit"),
    as_json: bool = _json_option(),
):
    """Show one run, or the latest runs of this repo."""
    client = _get_client()
    if run_id is not None:
        _emit(_call(client, "GET", f"/runs/{run_id}"), as_json, _print_run)
        return
    _emit(_call(client, "GET", "/runs", params={"repo": str(repo.resolve()), "limit": limit}),
          as_json, _print_runs)


@app.command()
def results(
    run_id: int,
    status_filter: Optional[str] = typer.Option(None, "--status", help="e.g. fail,error"),
    as_json: bool = _json_option(),
):
    """List the results of a run."""
    params = {"status": status_filter} if status_filter else {}
    _emit(_call(_get_client(), "GET", f"/runs/{run_id}/results", params=params), as_json, _print_results)


@app.command()
def failures(
    run_id: int,
    label: Optional[str] = typer.Option(None, "--label", help="new, baseline or unlabelled."),
    as_json: bool = _json_option(),
):
    """List the failed and errored results of a run (labelled new / baseline when known)."""
    params = {"status": "fail,error"}
    if label is not None:
        if label not in LABELS:
            _fail("--label must be new, baseline or unlabelled")
        params["label"] = label
    _emit(_call(_get_client(), "GET", f"/runs/{run_id}/results", params=params), as_json, _print_results)


@app.command()
def failure(result_id: int, as_json: bool = _json_option()):
    """Show one result: message, traceback, log tail, screenshots."""
    _emit(_call(_get_client(), "GET", f"/results/{result_id}"), as_json, _print_failure)


@app.command()
def explain(run_id: int, as_json: bool = _json_option()):
    """Why each test of a fast run was selected."""
    run = _call(_get_client(), "GET", f"/runs/{run_id}")
    data = {"run_id": run_id, "mode": run["mode"], "tags_spec": run.get("tags_spec"),
            "selection": run.get("selection")}

    def human(d: dict) -> None:
        selection = d["selection"]
        if not selection:
            typer.echo(f"run {run_id} is a {d['mode']} run: no selection; it ran {d['tags_spec'] or 'nothing yet'}")
            return
        typer.echo(f"run {run_id}: {len(selection['specs'])} specs, {selection['selected_classes']}/"
                   f"{selection['total_classes']} test classes ({selection['coverage']:.0%})")
        for spec in selection["specs"]:
            typer.echo(f"  {spec}")
            for reason in selection["reasons"].get(spec, []):
                typer.echo(f"      ← {reason}")
        additive = selection.get("additive") or {}
        if additive:
            typer.echo("  not selected: changes no other module can reach")
            for model, reasons in additive.items():
                typer.echo(f"  {model}")
                for reason in reasons:
                    typer.echo(f"      ← {reason}")

    _emit(data, as_json, human)


@baseline_app.command("status")
def baseline_status(repo: Path = typer.Option(Path("."), "--repo"), as_json: bool = _json_option()):
    """The baseline for the current sources and base commit, and any pending one."""
    data = _call(_get_client(), "GET", "/baseline", params={"repo": str(repo.resolve())})

    def human(d: dict) -> None:
        typer.echo(f"{d['project']}: base {d['base_ref']} @ {d['base_sha'][:12]}")
        baseline, pending = d["baseline"], d["pending"]
        if baseline:
            failing = baseline["counts"].get("fail", 0) + baseline["counts"].get("error", 0)
            typer.echo(f"  baseline: run {baseline['id']} {baseline['status']}, {failing} failing tests")
        else:
            typer.echo("  baseline: none for the current sources yet")
        if pending:
            typer.echo(f"  pending: run {pending['id']} {pending['status']}")

    _emit(data, as_json, human)


@baseline_app.command("run")
def baseline_run(
    repo: Path = typer.Option(Path("."), "--repo"),
    wait: bool = typer.Option(False, "--wait"),
    timeout: int = typer.Option(14400, "--timeout"),
    as_json: bool = _json_option(),
):
    """Queue a full run of the base branch (it runs after interactive runs)."""
    client = _get_client()
    body = {"repo": str(repo.resolve()), "mode": "baseline", "modules": [], "tags": None, "from_run": None}
    run_id = _call(client, "POST", "/runs", json=body)["run_id"]
    if wait:
        _wait_and_report(client, run_id, timeout, as_json)
    _emit({"run_id": run_id}, as_json, lambda d: typer.echo(f"baseline run {run_id} queued"))


@app.command("rerun-failed")
def rerun_failed(
    run_id: int,
    wait: bool = typer.Option(False, "--wait"),
    timeout: int = typer.Option(3600, "--timeout"),
    as_json: bool = _json_option(),
):
    """Queue a run of only the failures of RUN_ID."""
    client = _get_client()
    new_id = _call(client, "POST", f"/runs/{run_id}/rerun-failed")["run_id"]
    if wait:
        _wait_and_report(client, new_id, timeout, as_json)
    _emit({"run_id": new_id}, as_json, lambda d: typer.echo(f"run {new_id} queued"))


@app.command()
def cancel(run_id: int, as_json: bool = _json_option()):
    """Cancel a queued or running run."""
    data = _call(_get_client(), "POST", f"/runs/{run_id}/cancel")
    _emit(data, as_json, lambda d: typer.echo("cancelled" if d["cancelled"] else "nothing to cancel"))


@sources_app.command("status")
def sources_status(as_json: bool = _json_option()):
    """Tracked Odoo/enterprise commits per version, and the last daily fetch."""
    def human(d: dict) -> None:
        for version, repos in d["versions"].items():
            for name, info in repos.items():
                sha = (info["sha"] or "MISSING")[:12]
                typer.echo(f"{version:<6} {name:<14} {info['branch']:<14} {sha}  {info['path']}")
        typer.echo(f"last fetch: {d['last_fetch'] or 'never'}")

    _emit(_call(_get_client(), "GET", "/sources"), as_json, human)


@sources_app.command("fetch")
def sources_fetch(as_json: bool = _json_option()):
    """git fetch every configured source now."""
    _emit(_call(_get_client(), "POST", "/sources/fetch"), as_json,
          lambda d: [typer.echo(f"{k}: {v}") for k, v in d["results"].items()])


@daemon_app.command("start")
def daemon_start():
    """Start the daemon (other commands start it automatically)."""
    client = _get_client()
    try:
        client.ensure_running()
    except OdooCiError as e:
        _fail(str(e))
    typer.echo(f"daemon running (pid {_call(client, 'GET', '/health')['pid']})")


@daemon_app.command("stop")
def daemon_stop():
    """Stop the daemon; a running run is cancelled."""
    client = _get_client()
    if not client.healthy():
        typer.echo("daemon not running")
        return
    _call(client, "POST", "/shutdown")
    typer.echo("daemon stopping")


@daemon_app.command("status")
def daemon_status(as_json: bool = _json_option()):
    """Is the daemon running?"""
    client = _get_client()
    if not client.healthy():
        _emit({"ok": False}, as_json, lambda d: typer.echo("daemon not running"))
        raise typer.Exit(1)
    _emit(_call(client, "GET", "/health"), as_json,
          lambda d: typer.echo(f"daemon running (pid {d['pid']}, version {d['version']})"))


@config_app.command("init")
def config_init(
    from_: Path = typer.Option(Path("~/Dev/odools.toml"), "--from", help="odools.toml to import version profiles from."),
    force: bool = typer.Option(False, "--force", help="Overwrite an existing config."),
):
    """Write ~/.config/odoo-ci/config.toml from your odools.toml version profiles."""
    target = config_mod.CONFIG_PATH
    source = from_.expanduser()
    if target.exists() and not force:
        _fail(f"{target} exists; use --force to overwrite")
    if not source.exists():
        _fail(f"{source} not found; pass --from PATH")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(config_from_odools(source))
    typer.echo(f"wrote {target}; review it, then run `odoo-ci sources status`")
