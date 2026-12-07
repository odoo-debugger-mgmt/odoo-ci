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
otherwise quiet. `--phase beside` queues a background baseline itself, as the scheduler would (a row in
the daemon's store with `background: true`); the daemon's background lane picks it up within 5 s. Gates
(`background_hours`, `background_idle_minutes`) would hold it: leave them unset while you measure.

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


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    from odoo_ci.client import DaemonClient
    from odoo_ci.config import load_config
    from odoo_ci.gitutil import repo_root
    from odoo_ci.memory import available_gb
    from odoo_ci.store import Store

    cfg = load_config()
    client = DaemonClient(cfg)
    if not client.healthy():
        print("the daemon is not running: odoo-ci daemon start", file=sys.stderr)
        return 2
    health = client.call("GET", "/health")
    lanes = health.get("lanes")
    if not lanes:
        print("this daemon has one lane (an older odoo-ci): odoo-ci daemon restart --when-idle", file=sys.stderr)
        return 2
    root = repo_root(args.repo.resolve())
    store = Store(cfg.data_dir / "odoo-ci.sqlite")
    project = store.find_project(root)
    if project is None:
        print(f"the daemon does not know {args.repo} yet: run `odoo-ci run --full` there once first", file=sys.stderr)
        return 2

    baseline_id = None
    if args.phase == "beside":
        baseline_id = store.create_run(project["id"], "baseline", {
            "repo": project["root"], "mode": "baseline", "modules": [], "tags": None, "from_run": None,
            "committed": False, "reuse": False, "background": True})  # as the scheduler queues one
        print(f"queued background baseline run {baseline_id}; waiting for the background lane to start it")
        deadline = time.monotonic() + 600
        while client.call("GET", f"/runs/{baseline_id}")["status"] == "queued":
            if time.monotonic() > deadline:
                print(f"run {baseline_id} did not start in 10 min (a gate? odoo-ci status {baseline_id})",
                      file=sys.stderr)
                return 2
            time.sleep(2)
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
        if all(run["status"] in ("passed", "failed", "error", "cancelled", "aborted") for run in runs.values()):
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
