"""Two lanes against a real Odoo (spec 2026-11-11-two-lanes): a foreground run and a background baseline of
the fixture project at the same time, through one Runner and one TemplateManager."""
import dataclasses
import shutil
import threading
import time
from pathlib import Path

import pytest

from odoo_ci import runner as runner_module
from odoo_ci import templates as templates_module
from odoo_ci.lanes import make_lanes
from odoo_ci.pgdb import PgAdmin
from odoo_ci.runner import Runner
from odoo_ci.sources import SourceManager
from odoo_ci.store import Store
from odoo_ci.templates import TemplateManager
from tests.helpers import build_client_repo

pytestmark = [pytest.mark.odoo, pytest.mark.pg]


def niceness_of_processes_naming(needle: str) -> list[int]:
    """The nice value of every process whose command line holds `needle` (a run's database)."""
    found = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            if needle.encode() in (proc / "cmdline").read_bytes():
                found.append(int((proc / "stat").read_text().rsplit(")", 1)[1].split()[16]))
        except (OSError, IndexError, ValueError):
            continue
    return found


def test_a_foreground_and_a_background_run_at_the_same_time(odoo_cfg, tmp_path, monkeypatch):
    # its own ports: another real-Odoo suite may run on this machine (it uses make_config's 28069)
    cfg = dataclasses.replace(odoo_cfg, workers=2, background_workers=1, http_port_base=38069)
    lanes = make_lanes(cfg)
    version = next(iter(cfg.versions))
    repo = build_client_repo(tmp_path, Path(__file__).parent / "fixtures", version)
    store = Store(tmp_path / "s.sqlite")  # a fresh store: the template is built in this test
    pg = PgAdmin(cfg.postgres, cfg.data_dir / "odoo")
    sources = SourceManager(cfg)
    templates = TemplateManager(cfg, store, pg, sources)
    runner = Runner(cfg, store, sources, templates, pg)

    calls, builds = [], []
    real_run_odoo, real_template_odoo = runner_module.run_odoo, templates_module.run_odoo

    def spy(env, args, events, **kw):
        calls.append({"run": int(Path(events).parent.name), "args": args, "low_priority": kw.get("low_priority")})
        return real_run_odoo(env, args, events, **kw)

    def template_spy(env, args, events, **kw):
        build = {"run": int(Path(events).parent.name), "low_priority": kw.get("low_priority"), "result": None}
        builds.append(build)
        build["result"] = real_template_odoo(env, args, events, **kw)
        return build["result"]

    monkeypatch.setattr(runner_module, "run_odoo", spy)
    monkeypatch.setattr(templates_module, "run_odoo", template_spy)

    pid = store.upsert_project(repo, repo.name, version)
    payload = {"repo": str(repo), "modules": [], "tags": None, "from_run": None, "reuse": False}
    bg = store.create_run(pid, "baseline", {**payload, "mode": "baseline", "background": True})
    fg = store.create_run(pid, "module", {**payload, "mode": "module", "modules": ["odooci_fixture"]})
    for run_id in (bg, fg):  # run ids restart per store; the data dir is shared
        shutil.rmtree(cfg.data_dir / "runs" / str(run_id), ignore_errors=True)

    niceness: dict[int, set[int]] = {bg: set(), fg: set()}
    done = threading.Event()

    def watch() -> None:
        while not done.is_set():
            for run_id in (bg, fg):
                niceness[run_id].update(niceness_of_processes_naming(runner.run_db(run_id)))
            time.sleep(0.5)

    threading.Thread(target=watch, daemon=True).start()
    background = threading.Thread(target=runner.execute, args=(bg, threading.Event(), lanes["background"]))
    background.start()
    deadline = time.monotonic() + 600
    while not builds and time.monotonic() < deadline:  # the background run builds the template (niced) ...
        time.sleep(0.2)
    assert builds and builds[0]["run"] == bg and builds[0]["low_priority"] is True
    foreground = threading.Thread(target=runner.execute, args=(fg, threading.Event(), lanes["foreground"]))
    foreground.start()  # ... and the foreground run, which needs the same key, takes the build over
    foreground.join(3600)
    background.join(3600)
    done.set()

    try:
        runs = {run_id: store.get_run(run_id) for run_id in (bg, fg)}
        assert {run_id: r["status"] for run_id, r in runs.items()} == {bg: "failed", fg: "failed"}, runs  # fixtures fail
        assert runs[bg]["error"] is None and runs[fg]["error"] is None

        rows = store.list_templates()
        assert len(rows) == 1 and rows[0]["status"] == "ready"  # one key, one template
        finished = [b for b in builds if not b["result"].cancelled]
        assert len(finished) == 1 and finished[0]["result"].returncode == 0  # built once
        took_over = len(builds) == 2  # the foreground reached the key while the niced build ran (the usual case)
        if took_over:
            assert [(b["run"], b["low_priority"]) for b in builds] == [(bg, True), (fg, False)]
            assert builds[0]["result"].cancelled
        else:  # the niced build finished first: the foreground reused it
            assert [(b["run"], b["low_priority"]) for b in builds] == [(bg, True)]
        print(f"two lanes: take-over {'happened' if took_over else 'did not happen'}; "
              f"background niceness {sorted(niceness[bg])}, foreground {sorted(niceness[fg])}")

        for run_id in (bg, fg):
            for r in store.results(run_id):
                text = " ".join(str(r.get(k) or "") for k in ("message", "traceback", "log_tail"))
                assert "Address already in use" not in text, (run_id, r["test_id"])
        for run_id, lane in ((bg, lanes["background"]), (fg, lanes["foreground"])):
            ports = [int(c["args"][c["args"].index("--http-port") + 1]) for c in calls
                     if c["run"] == run_id and "--http-port" in c["args"]]
            assert ports and set(ports) <= set(lane.ports()), (run_id, ports, lane.ports())
        assert all(c["low_priority"] for c in calls if c["run"] == bg)
        assert not any(c["low_priority"] for c in calls if c["run"] == fg)
        assert niceness[bg] == {19} and niceness[fg] == {0}  # seen while they ran
        assert not templates._pins and not sources._pins  # both runs released what they pinned
    finally:
        for t in store.list_templates():
            pg.drop(t["dbname"])
