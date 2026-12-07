"""Measure what a background baseline costs a foreground run (two-lanes spec, Q1). For the user to run.

The spec sets `background_workers = 2` by default and asks for one measurement on a real client repo: the
same full run alone, then beside a 2-worker baseline, then beside a 1-worker baseline. If the foreground
run is more than 15% slower beside a 2-worker baseline, the default becomes 1.

Each invocation measures one phase against the running daemon (your config, your data) and appends one
row to a Markdown table (default: docs/measurements/two-lanes.md of this repo):

    uv run python scripts/measure_two_lanes.py --repo ~/Dev/custom/psae-acme --phase alone
    # background_workers = 2 in config.toml, then: odoo-ci daemon restart --when-idle
    uv run python scripts/measure_two_lanes.py --repo ~/Dev/custom/psae-acme --phase beside
    # background_workers = 1, restart again
    uv run python scripts/measure_two_lanes.py --repo ~/Dev/custom/psae-acme --phase beside

Before the first phase: run `odoo-ci run --full` once in that repo, so the template exists and no phase
pays for a build. Each phase takes as long as a full run (and a baseline): run it when the machine is
otherwise quiet. `--phase beside` asks the daemon to queue a background baseline, as the scheduler would
(`POST /runs` with `"background": true`, an internal field), and starts the full run only once that
baseline runs its tests (its template build and prepare are not what is measured). Gates
(`background_hours`, `background_idle_minutes`) would hold it: leave them unset while you measure.

The script only talks to the daemon over its API (it never opens the daemon's store), and refuses to run
when the daemon's version differs from this checkout's (`odoo-ci daemon restart --when-idle` after
`uv tool install`), or when a baseline is already queued or running for the project.

Sampled every --interval seconds: the load average (1 min), MemAvailable and the number of PostgreSQL
connections (pg_stat_activity). Recorded per phase: the wall time of the full run (and of the baseline),
the highest load, the lowest MemAvailable, the peak of connections, and the baseline's failing and flaky
tests (browser tests starved of CPU fail, or pass only on the retry).
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "docs" / "measurements" / "two-lanes.md"
HEADER = ("| date | phase | fg workers | bg workers | full run | baseline | max load | min MemAvailable | "
          "peak pg conns | baseline fail+error | baseline flaky |\n"
          "|---|---|---|---|---|---|---|---|---|---|---|\n")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, required=True, help="the client repo (a checkout the daemon knows)")
    parser.add_argument("--phase", choices=("alone", "beside"), required=True,
                        help="alone: the full run only; beside: the full run beside a background baseline")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"Markdown table to append to ({DEFAULT_OUT})")
    parser.add_argument("--interval", type=float, default=5.0, help="seconds between two samples (5)")
    parser.add_argument("--timeout", type=float, default=6 * 3600, help="give up after this many seconds")
    return parser.parse_args(argv)


def pg_connections(cfg) -> int | None:
    import psycopg

    try:
        with psycopg.connect(cfg.postgres.conninfo("postgres"), autocommit=True) as conn:
            return conn.execute("SELECT count(*) FROM pg_stat_activity").fetchone()[0]
    except psycopg.Error:
        return None


def took(run: dict | None) -> str:
    from odoo_ci.ui import duration

    if not run or not run.get("started_at") or not run.get("finished_at"):
        return "-"
    return duration(run["finished_at"] - run["started_at"])


FINISHED = ("passed", "failed", "error", "cancelled", "aborted")


def preflight(client, root: Path, local_version: str) -> tuple[dict | None, dict | None, str | None]:
    """(the daemon's /health, the project, None), or a reason not to measure. Only the daemon's API is used."""
    health = client.call("GET", "/health")
    if health.get("version") != local_version:
        return None, None, (f"the daemon runs odoo-ci {health.get('version')}, this checkout is {local_version}: "
                            "install this checkout (uv tool install) and `odoo-ci daemon restart --when-idle`")
    if not health.get("lanes"):
        return None, None, "this daemon has one lane (an older odoo-ci): odoo-ci daemon restart --when-idle"
    project = next((p for p in client.call("GET", "/projects")["projects"] if Path(p["root"]) == root), None)
    if project is None:
        return None, None, f"the daemon does not know {root} yet: run `odoo-ci run --full` there once first"
    pending = [r for r in client.call("GET", "/runs", params={"repo": str(root), "limit": 50})["runs"]
               if r["mode"] == "baseline" and r["status"] in ("queued", "running")]
    if pending:
        return None, None, (f"a baseline is already {pending[0]['status']} for {root.name} (run {pending[0]['id']}): "
                            "wait for it or `odoo-ci cancel` it, then measure")
    return health, project, None


def wait_for_tests(client, run_id: int, timeout: float, poll: float = 5.0) -> str | None:
    """None once run `run_id` runs its tests; else why the measurement cannot go on."""
    deadline = time.monotonic() + timeout
    while True:
        run = client.call("GET", f"/runs/{run_id}")
        if run["status"] == "running" and run.get("phase") == "tests":
            return None
        if run["status"] in FINISHED:
            return f"baseline run {run_id} ended ({run['status']}) before its tests: odoo-ci status {run_id}"
        if time.monotonic() > deadline:
            return f"baseline run {run_id} did not reach its tests in time (a gate? odoo-ci status {run_id})"
        time.sleep(poll)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    from odoo_ci import __version__
    from odoo_ci.client import DaemonClient
    from odoo_ci.config import load_config
    from odoo_ci.gitutil import repo_root
    from odoo_ci.memory import available_gb

    cfg = load_config()
    client = DaemonClient(cfg)
    if not client.healthy():
        print("the daemon is not running: odoo-ci daemon start", file=sys.stderr)
        return 2
    root = repo_root(args.repo.resolve())
    health, project, refused = preflight(client, root, __version__)
    if refused:
        print(refused, file=sys.stderr)
        return 2
    lanes = health["lanes"]

    baseline_id = None
    if args.phase == "beside":
        baseline_id = client.call("POST", "/runs", json={"repo": project["root"], "mode": "baseline",
                                                         "background": True})["run_id"]
        print(f"queued background baseline run {baseline_id}; the full run starts once it runs its tests")
        why = wait_for_tests(client, baseline_id, args.timeout)
        if why:
            print(why, file=sys.stderr)
            return 2
    full_id = client.call("POST", "/runs", json={"repo": project["root"], "mode": "full", "modules": [],
                                                  "tags": None, "from_run": None, "reuse": False})["run_id"]
    print(f"full run {full_id} queued; sampling every {args.interval:g} s")

    loads, memory, conns = [], [], []
    watched = [r for r in (full_id, baseline_id) if r is not None]
    deadline = time.monotonic() + args.timeout
    while True:
        loads.append(os.getloadavg()[0])
        reading = available_gb()
        if reading is not None:
            memory.append(reading)
        count = pg_connections(cfg)
        if count is not None:
            conns.append(count)
        runs = {r: client.call("GET", f"/runs/{r}") for r in watched}
        if all(run["status"] in FINISHED for run in runs.values()):
            break
        if time.monotonic() > deadline:
            print("timed out; the runs go on (odoo-ci status)", file=sys.stderr)
            return 3
        time.sleep(args.interval)

    full, baseline = runs[full_id], runs.get(baseline_id)
    counts = (baseline or {}).get("counts") or {}
    flaky = ((baseline or {}).get("labels") or {}).get("flaky", 0)
    row = (f"| {time.strftime('%Y-%m-%d %H:%M')} | {args.phase} ({root.name}) | {lanes['foreground']['workers']} | "
           f"{lanes['background']['workers'] if baseline else '-'} | {took(full)} ({full['status']}) | "
           f"{took(baseline) + ' (' + baseline['status'] + ')' if baseline else '-'} | "
           f"{max(loads):.1f} | {min(memory):.1f} GB | {max(conns) if conns else '?'} | "
           f"{counts.get('fail', 0) + counts.get('error', 0) if baseline else '-'} | "
           f"{flaky if baseline else '-'} |\n")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if not args.out.exists():
        args.out.write_text("# Two lanes: what a background baseline costs a foreground run\n\n"
                            "Written by scripts/measure_two_lanes.py (two-lanes spec, Q1).\n\n" + HEADER)
    with args.out.open("a") as out:
        out.write(row)
    print(row, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
