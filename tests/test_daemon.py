import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from odoo_ci.client import DaemonClient, DaemonError, WaitTimeout
from odoo_ci.config import SourceRepo, VersionConfig
from odoo_ci.daemon.app import create_app
from odoo_ci.daemon.executor import Executor, startup_cleanup
from odoo_ci.daemon.fetcher import Fetcher
from odoo_ci.daemon.fetchjob import FetchJobs
from odoo_ci.store import Store
from tests.helpers import add_origin, fake_ssh, make_config, make_repo, manifest, ssh_clone, with_ssh


class FakeRunner:
    def __init__(self, store):
        self.store = store
        self.block = False
        self.started = threading.Event()
        self.saw_cancel = None

    def execute(self, run_id, cancel, lane=None):
        self.store.update_run(run_id, status="running")
        self.started.set()
        if self.block:
            cancel.wait(10)
            self.saw_cancel = cancel.is_set()
            self.store.update_run(run_id, status="cancelled", finished_at=time.time())
            return
        self.store.add_result(run_id, {"test_id": "odoo.addons.m.tests.t.C.test_x", "module": "m",
                                       "klass": "C", "method": "test_x", "status": "fail",
                                       "message": "boom", "traceback": "TB"})
        self.store.update_run(run_id, status="failed", finished_at=time.time())


class FakeSources:
    def status(self):
        return {"18.0": {"odoo": {"path": "/o", "branch": "origin/18.0", "sha": "abc"}}}

    exports = 0

    def current(self, version, **kwargs):
        FakeSources.exports += 1  # the real one exports the sources (git archive)
        return SimpleNamespace(shas=lambda: {"odoo": "abc"})

    def current_shas(self, version):
        return {"odoo": "abc"}


@pytest.fixture
def api(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"a/__manifest__.py": manifest()}, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    store = Store(tmp_path / "s.sqlite")
    runner = FakeRunner(store)
    executor = Executor(store, runner)
    executor.start()
    fetched = []
    jobs = FetchJobs(cfg, store, fetch=lambda path, ref, timeout=None: fetched.append((path, ref)))
    http = TestClient(create_app(cfg, store, executor, FakeSources(), jobs))
    yield SimpleNamespace(http=http, store=store, runner=runner, repo=repo, executor=executor, jobs=jobs,
                          fetched=fetched, client=DaemonClient(cfg, http=http))
    executor.stop()


def wait_for(api, run_id, statuses, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = api.http.get(f"/runs/{run_id}").json()
        if run["status"] in statuses:
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} never reached {statuses}")


def create(api, **body):
    payload = {"repo": str(api.repo / "a"), "mode": "full"}
    payload.update(body)
    return api.http.post("/runs", json=payload)


def test_run_is_executed_and_results_are_served(api):
    run_id = create(api).json()["run_id"]
    run = wait_for(api, run_id, {"failed"})

    assert run["project_name"] == "psae-acme" and run["counts"] == {"fail": 1}
    assert run["args"]["repo"] == str(api.repo)  # normalized to the repo root
    listed = api.http.get(f"/runs/{run_id}/results", params={"status": "fail,error"}).json()["results"]
    assert len(listed) == 1 and "traceback" not in listed[0]
    detail = api.http.get(f"/results/{listed[0]['id']}").json()
    assert detail["traceback"] == "TB" and detail["screenshots"] == []
    assert api.http.get("/runs", params={"repo": str(api.repo)}).json()["runs"][0]["id"] == run_id


@pytest.mark.parametrize("body,reason", [
    ({"repo": "/"}, "not inside a git repository"),
    ({"mode": "bogus"}, "mode must be one of"),
    ({"mode": "module"}, "needs at least one module"),
    ({"mode": "tags"}, "needs tags"),
    ({"mode": "failed", "from_run": 999}, "existing from_run"),
    ({"mode": "baseline", "committed": True}, "--committed does not apply"),
])
def test_bad_requests_are_400_with_a_reason(api, body, reason):
    response = create(api, **body)
    assert response.status_code == 400 and reason in response.json()["detail"]


def test_unknown_ids_are_404(api):
    assert api.http.get("/runs/999").status_code == 404
    assert api.http.get("/results/999").status_code == 404
    assert api.http.post("/runs/999/rerun-failed").status_code == 404


def test_rerun_failed_queues_a_failed_mode_run(api):
    first = create(api).json()["run_id"]
    wait_for(api, first, {"failed"})
    second = api.http.post(f"/runs/{first}/rerun-failed").json()["run_id"]
    run = api.http.get(f"/runs/{second}").json()
    assert run["mode"] == "failed" and run["args"]["from_run"] == first


def test_committed_flag_is_kept_and_inherited_by_rerun_failed(api):
    first = create(api, committed=True).json()["run_id"]
    wait_for(api, first, {"failed"})
    assert api.http.get(f"/runs/{first}").json()["args"]["committed"] is True
    second = api.http.post(f"/runs/{first}/rerun-failed").json()["run_id"]
    assert api.http.get(f"/runs/{second}").json()["args"]["committed"] is True


def test_cancel_running_and_queued_runs(api):
    api.runner.block = True
    running = create(api).json()["run_id"]
    assert api.runner.started.wait(5)
    queued = create(api).json()["run_id"]

    assert api.http.post(f"/runs/{queued}/cancel").json() == {"cancelled": True}
    assert api.http.get(f"/runs/{queued}").json()["status"] == "cancelled"
    assert api.http.post(f"/runs/{running}/cancel").json() == {"cancelled": True}
    wait_for(api, running, {"cancelled"})
    assert api.runner.saw_cancel is True


def wait_for_fetch(api, job_id, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = api.http.get("/sources/fetch").json()["fetch"]
        if job["id"] == job_id and job["state"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("the fetch job did not finish")


def test_sources_fetch_starts_a_job_and_returns_at_once(api):
    data = api.http.get("/sources").json()
    assert data["versions"]["18.0"]["odoo"]["sha"] == "abc" and data["last_fetch"] is None and data["fetch"] is None
    assert api.http.get("/sources/fetch").json() == {"fetch": None}
    body = api.http.post("/sources/fetch").json()
    job = body["fetch"]
    assert body["started"] is True and job["id"] == 1 and job["state"] in ("running", "finished")
    assert "18.0/odoo" in job["sources"]
    done = wait_for_fetch(api, job["id"])
    assert done["results"] == {"18.0/odoo": "ok"}
    status = api.http.get("/sources").json()
    assert status["fetch"]["id"] == 1 and status["last_fetch"] is not None
    assert status["last_fetch_results"] == {"18.0/odoo": "ok"}


def test_client_surfaces_errors_and_waits(api):
    with pytest.raises(DaemonError, match="mode must be one of"):
        api.client.call("POST", "/runs", json={"repo": str(api.repo), "mode": "bogus"})
    run_id = api.client.call("POST", "/runs", json={"repo": str(api.repo), "mode": "full"})["run_id"]
    seen = []
    assert api.client.wait(run_id, 10, seen.append)["status"] == "failed"
    assert seen[-1]["status"] == "failed"

    api.runner.block = True
    blocked = api.client.call("POST", "/runs", json={"repo": str(api.repo), "mode": "full"})["run_id"]
    with pytest.raises(WaitTimeout) as info:
        api.client.wait(blocked, 0.5)
    assert info.value.run["id"] == blocked
    api.http.post(f"/runs/{blocked}/cancel")


class FakePg:
    def __init__(self, names):
        self.names, self.dropped = names, []

    def list(self, prefix="odooci_"):
        return [n for n in self.names if n.startswith(prefix)]

    def drop(self, name):
        self.dropped.append(name)


def test_startup_cleanup_aborts_running_runs_and_drops_leftover_databases(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path, "r", "18.0")
    running = store.create_run(pid, "full", {})
    store.update_run(running, status="running")
    pg = FakePg(["odooci_run_ab12cd34_5", "odooci_run_ab12cd34_5_w1", "odooci_tmp_ab12cd34_0123456789abcdef",
                 "odooci_tpl_ab12cd34_keep"])

    report = startup_cleanup(store, pg, "ab12cd34")

    assert report == {"aborted": 1, "dropped": ["odooci_run_ab12cd34_5", "odooci_run_ab12cd34_5_w1",
                                                "odooci_tmp_ab12cd34_0123456789abcdef"]}
    assert pg.dropped == report["dropped"]
    assert store.get_run(running)["status"] == "aborted"


def test_startup_cleanup_leaves_another_data_dirs_databases_alone(tmp_path):
    """Another odoo-ci on the same PostgreSQL (a second config, or the test suite while the
    developer's daemon restarts) keeps its running databases."""
    others = ["odooci_run_99999999_1", "odooci_run_99999999_1_w0", "odooci_run_12345678_1_ati",
              "odooci_tmp_99999999_0123456789abcdef", "odooci_tpl_0123456789abcdef"]
    legacy = ["odooci_run_1", "odooci_run_1_w0", "odooci_run_1_ati", "odooci_run_1_retry",
              "odooci_tmp_0123456789abcdef"]  # names of odoo-ci before 2026-11-03
    pg = FakePg(others + legacy)

    report = startup_cleanup(Store(tmp_path / "s.sqlite"), pg, "ab12cd34")

    assert report["dropped"] == legacy


def test_fetcher_runs_once_per_interval(tmp_path):
    cfg = make_config(tmp_path / "data", fetch_interval_hours=24)
    store = Store(tmp_path / "s.sqlite")
    fetcher = Fetcher(cfg, store, FakeSources(), FetchJobs(cfg, store, fetch=lambda *a, **k: None))
    now = 1_000_000.0
    assert fetcher.tick(now) is True
    assert fetcher.tick(now + 60) is False
    assert fetcher.tick(now + 25 * 3600) is True
    assert store.get_meta("last_fetch") == str(now + 25 * 3600)


def test_baseline_status_reports_the_current_key(api):
    run_id = create(api, mode="baseline").json()["run_id"]
    wait_for(api, run_id, {"failed"})
    body = api.http.get("/baseline", params={"repo": str(api.repo)}).json()
    assert body["project"] == "psae-acme" and body["snapshot"] == {"odoo": "abc"}
    assert body["base_ref"] == "origin/staging" and len(body["base_sha"]) == 40
    assert body["pending"] is None
    assert body["baseline"] is None  # the fake runner does not record snapshot/base on the run


def test_basecheck_needs_a_source_run(api):
    assert create(api, mode="basecheck").status_code == 400


def test_finished_runs_are_reported_to_the_hook(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path, "p", "18.0")
    seen = []
    executor = Executor(store, FakeRunner(store), on_finished=seen.append)
    executor.start()
    run_id = store.create_run(pid, "full", {})
    executor.wake()
    deadline = time.monotonic() + 5
    while not seen and time.monotonic() < deadline:
        time.sleep(0.05)
    executor.stop()
    assert seen == [run_id]


def test_fetcher_ensures_a_baseline_for_each_active_project(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"a/__manifest__.py": manifest()}, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(repo, "psae-acme", "18.0")
    calls = []
    scheduler = SimpleNamespace(ensure_baseline=lambda *a: calls.append(a))

    Fetcher(cfg, store, FakeSources(), FetchJobs(cfg, store, fetch=lambda *a, **k: None), scheduler=scheduler).tick(1_000_000.0)

    [(project_id, root, snapshot, base, version)] = calls
    assert (project_id, root, snapshot, version) == (pid, str(repo), {"odoo": "abc"}, "18.0") and len(base) == 40


def test_the_daily_fetch_exports_at_low_priority(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"a/__manifest__.py": manifest()}, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    store = Store(tmp_path / "s.sqlite")
    store.upsert_project(repo, "psae-acme", "18.0")
    exports = []

    class Sources(FakeSources):
        def current(self, version, **kwargs):
            exports.append(kwargs)
            return super().current(version)

    scheduler = SimpleNamespace(ensure_baseline=lambda *a: None)
    Fetcher(cfg, store, Sources(), FetchJobs(cfg, store, fetch=lambda *a, **k: None), scheduler=scheduler).tick(1e6)

    assert exports == [{"low_priority": True}]  # a run of either lane may be going on


def test_results_can_be_filtered_by_label(api):
    run_id = create(api).json()["run_id"]
    wait_for(api, run_id, {"failed"})
    [result] = api.store.results(run_id)
    api.store.set_labels({result["id"]: "baseline"})

    def listed(label):
        return api.http.get(f"/runs/{run_id}/results", params={"status": "fail,error", "label": label}).json()

    assert [r["id"] for r in listed("baseline")["results"]] == [result["id"]]
    assert listed("new")["results"] == []
    assert api.http.get(f"/runs/{run_id}").json()["labels"] == {"baseline": 1}


def test_health_reports_when_the_daemon_started(api):
    health = api.http.get("/health").json()
    assert 0 < health["started_at"] <= time.time()


def test_daemon_errors_carry_a_hint(api):
    with pytest.raises(DaemonError, match="not inside a git repository") as caught:
        api.client.call("POST", "/runs", json={"repo": "/", "mode": "full"})
    assert "--repo" in caught.value.hint


def test_a_daemon_started_before_the_code_changed_is_stale(api, monkeypatch):
    from odoo_ci import client as client_mod
    started = api.http.get("/health").json()["started_at"]
    monkeypatch.setattr(client_mod, "code_mtime", lambda: started - 1)
    assert not api.client.stale_daemon()
    monkeypatch.setattr(client_mod, "code_mtime", lambda: started + 1)
    assert api.client.stale_daemon()


def test_dashboard_page_is_served(api):
    page = api.http.get("/")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert "<title>odoo-ci</title>" in page.text and "/runs" in page.text


def test_projects_are_listed(api):
    create(api)
    projects = api.http.get("/projects").json()["projects"]
    assert [(p["name"], p["root"]) for p in projects] == [("psae-acme", str(api.repo))]
    assert {"id", "version", "last_used_at"} <= set(projects[0])


def test_cancelling_a_queued_run_says_the_user_did(api):
    from odoo_ci.daemon.scheduler import USER_CANCELLED
    api.runner.block = True
    blocker = create(api).json()["run_id"]
    wait_for(api, blocker, {"running"})
    queued_id = create(api).json()["run_id"]

    api.http.post(f"/runs/{queued_id}/cancel")

    run = api.http.get(f"/runs/{queued_id}").json()
    assert run["status"] == "cancelled" and run["error"] == USER_CANCELLED
    api.http.post(f"/runs/{blocker}/cancel")


def test_runs_of_a_project_whose_folder_is_gone_can_still_be_listed(api, tmp_path):
    gone = tmp_path / "deleted-worktree"
    pid = api.store.upsert_project(gone, "deleted-worktree", "18.0")
    api.store.create_run(pid, "fast", {})

    response = api.http.get("/runs", params={"repo": str(gone)})

    assert response.status_code == 200 and len(response.json()["runs"]) == 1


def test_executor_leaves_a_baseline_queued_outside_its_hours(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path, "p", "18.0")
    seen = []
    executor = Executor(store, FakeRunner(store), on_finished=seen.append, background_gate=lambda: "background_hours")
    executor.start()
    baseline = store.create_run(pid, "baseline", {"background": True})  # queued by the scheduler
    asked = store.create_run(pid, "baseline", {})  # `odoo-ci baseline run`: the user wants it now
    fast = store.create_run(pid, "fast", {})
    executor.wake()
    deadline = time.monotonic() + 5
    while not {fast, asked} <= set(seen) and time.monotonic() < deadline:
        time.sleep(0.05)
    executor.stop()
    assert seen == [asked, fast]  # the user's runs, in the order they were asked for
    assert store.get_run(baseline)["status"] == "queued" and store.get_run(baseline)["held"] == "background_hours"


class OrderRunner(FakeRunner):
    def __init__(self, store, on_execute=None):
        super().__init__(store)
        self.order = []
        self.on_execute = on_execute

    def execute(self, run_id, cancel, lane=None):
        self.order.append(run_id)
        if self.on_execute:
            self.on_execute(run_id, cancel)
        super().execute(run_id, cancel, lane)


def run_until(executor, seen, wanted, timeout=5):
    executor.start()
    executor.wake()
    deadline = time.monotonic() + timeout
    while not set(wanted) <= set(seen) and time.monotonic() < deadline:
        time.sleep(0.05)
    executor.stop()


def test_baseline_status_does_not_touch_the_project_or_export_sources(api):
    exports = FakeSources.exports
    body = api.http.get("/baseline", params={"repo": str(api.repo)}).json()
    assert body["project"] == "psae-acme" and body["baseline"] is None and body["pending"] is None
    assert api.store.list_projects() == []  # never run: not created
    run_id = create(api, mode="baseline").json()["run_id"]
    wait_for(api, run_id, {"failed"})
    used = api.store.list_projects()[0]["last_used_at"]
    api.http.get("/baseline", params={"repo": str(api.repo)})
    assert api.store.list_projects()[0]["last_used_at"] == used
    assert FakeSources.exports == exports


def test_a_baseline_error_does_not_hide_the_fetch_result_or_stop_the_tick(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"a/__manifest__.py": manifest()}, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    store = Store(tmp_path / "s.sqlite")
    store.upsert_project(repo, "psae-acme", "18.0")

    def broken(*args):
        raise RuntimeError("store locked")

    Fetcher(cfg, store, FakeSources(), FetchJobs(cfg, store, fetch=lambda *a, **k: None),
            scheduler=SimpleNamespace(ensure_baseline=broken)).tick(1_000_000.0)

    results = json.loads(store.get_meta("last_fetch_results"))
    assert results["project/psae-acme"] == "ok"
    assert "store locked" in results["baseline/psae-acme"]
    assert store.get_meta("last_fetch") == str(1_000_000.0)


def test_the_daily_tick_skips_the_sources_while_a_job_runs(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"a/__manifest__.py": manifest()}, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    odoo_path = tmp_path / "odoo"
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", odoo_path, "origin/18.0")})})
    store = Store(tmp_path / "s.sqlite")
    store.upsert_project(repo, "psae-acme", "18.0")
    release, entered, fetched_paths = threading.Event(), threading.Event(), []

    def blocking_fetch(path, ref, timeout=None):
        fetched_paths.append(path)
        entered.set()
        release.wait(10)

    jobs = FetchJobs(cfg, store, fetch=blocking_fetch)
    jobs.start()
    assert entered.wait(10)

    assert Fetcher(cfg, store, FakeSources(), jobs).tick(1_000_000.0) is True

    assert fetched_paths == [odoo_path]  # the tick fetched no source itself
    assert json.loads(store.get_meta("last_fetch_results"))["project/psae-acme"] == "ok"
    assert store.get_meta("last_fetch") == str(1_000_000.0)
    release.set()  # the job then records its sources; the project's entry is kept
    deadline = time.monotonic() + 10
    while jobs.current()["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
    assert set(json.loads(store.get_meta("last_fetch_results"))) == {"18.0/odoo", "project/psae-acme"}


def test_runs_filter_normalizes_a_known_projects_path(api, tmp_path):
    gone = tmp_path / "deleted-worktree"
    pid = api.store.upsert_project(gone, "deleted-worktree", "18.0")  # its folder no longer exists
    run_id = api.store.create_run(pid, "fast", {})
    for spelling in (f"{gone}/", f"{tmp_path}/./deleted-worktree", f"{tmp_path}//deleted-worktree/"):
        listed = api.http.get("/runs", params={"repo": spelling}).json()
        assert [r["id"] for r in listed["runs"]] == [run_id], spelling


def mock_client(cfg, handler):
    return DaemonClient(cfg, http=httpx.Client(transport=httpx.MockTransport(handler), base_url="http://d"))


def test_a_timeout_on_a_live_daemon_says_busy(tmp_path):
    def handler(request):
        if request.url.path == "/health":
            return httpx.Response(200, json={})
        raise httpx.ReadTimeout("slow", request=request)

    client = mock_client(make_config(tmp_path / "data", {}), handler)
    with pytest.raises(DaemonError, match=r"the daemon is busy: GET /sources took over 30 s") as info:
        client.call("GET", "/sources")
    assert "odoo-ci daemon status" in info.value.hint


def test_a_timeout_on_a_hung_daemon_names_its_pid_and_log(tmp_path):
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    cfg = make_config(tmp_path / "data", {})
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    (cfg.data_dir / "daemon.json").write_text(json.dumps({"pid": 4242, "port": 1}))
    with pytest.raises(DaemonError, match=r"the daemon \(pid 4242 from daemon.json\) is not responding") as info:
        mock_client(cfg, handler).call("GET", "/sources")
    assert info.value.hint == (f"its log: {cfg.data_dir / 'daemon.log'}; stop it with `kill 4242`, which "
                               "cancels a running run like `odoo-ci daemon stop` (the next odoo-ci command "
                               "starts a new one)")


def test_a_hung_daemon_without_daemon_json_says_pid_unknown(tmp_path):
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(DaemonError, match=r"the daemon \(pid \? from daemon.json\) is not responding") as info:
        mock_client(make_config(tmp_path / "data", {}), handler).call("GET", "/sources")
    assert "stop it with `pkill -f odoo_ci.daemon`" in info.value.hint


def test_a_refused_connection_keeps_the_cannot_reach_message(tmp_path):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(DaemonError, match="cannot reach the odoo-ci daemon"):
        mock_client(make_config(tmp_path / "data", {}), handler).call("GET", "/sources")


def test_wait_fetch_reports_progress_and_returns_the_finished_job(tmp_path):
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})})
    store = Store(tmp_path / "s.sqlite")
    seen_one = threading.Event()
    jobs = FetchJobs(cfg, store, fetch=lambda path, ref, timeout=None: seen_one.wait(10))
    executor = Executor(store, FakeRunner(store))
    client = DaemonClient(cfg, http=TestClient(create_app(cfg, store, executor, FakeSources(), jobs)))
    job = client.call("POST", "/sources/fetch")["fetch"]
    seen = []

    def on_change(j):
        seen.append(j)
        seen_one.set()  # the fake fetch finishes only after the first report

    done = client.wait_fetch(job["id"], on_change, interval=0.05)
    assert done["state"] == "finished" and done["results"] == {"18.0/odoo": "ok"}
    assert seen and seen[-1]["sources"]["18.0/odoo"]["state"] == "ok"


def test_wait_fetch_stops_when_the_daemon_lost_the_job(tmp_path):
    def job(id_):
        return {"id": id_, "state": "running", "sources": {"18.0/odoo": {"state": "fetching"}}, "results": {}}

    answers = [{"fetch": job(7)}, {"fetch": job(8)}]
    handler = lambda request: httpx.Response(200, json=answers.pop(0) if len(answers) > 1 else answers[0])
    seen = []
    done = mock_client(make_config(tmp_path / "data", {}), handler).wait_fetch(7, seen.append, interval=0.01)
    assert done["state"] == "interrupted" and done["id"] == 7
    assert len(seen) == 1


def test_wait_fetch_stops_when_the_daemon_has_no_job(tmp_path):
    handler = lambda request: httpx.Response(200, json={"fetch": None})
    done = mock_client(make_config(tmp_path / "data", {}), handler).wait_fetch(7, interval=0.01)
    assert done == {"id": 7, "state": "interrupted", "sources": {}, "results": {}}


def test_health_says_whether_the_daemon_has_an_ssh_agent(api, monkeypatch):
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agent")
    assert api.http.get("/health").json()["ssh_agent"] is True
    monkeypatch.delenv("SSH_AUTH_SOCK")
    assert api.http.get("/health").json()["ssh_agent"] is False


def test_a_baseline_the_user_asks_for_replaces_a_queued_background_one(api):
    api.executor.background_gate = lambda: "background_hours"  # it stays queued
    api.runner.block = True
    blocker = create(api, mode="full").json()["run_id"]
    assert api.runner.started.wait(5)
    pid = api.store.get_run(blocker)["project_id"]
    background = api.store.create_run(pid, "baseline", {"background": True})  # the scheduler's

    manual = create(api, mode="baseline").json()["run_id"]

    run = api.store.get_run(background)
    assert run["status"] == "cancelled"
    assert run["warnings"] == [f"replaced by run {manual} (odoo-ci baseline run)"]
    api.runner.block = False


def test_stop_when_idle_waits_for_the_running_run_and_starts_no_other(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path, "p", "18.0")
    runner = FakeRunner(store)
    runner.block = True
    executor = Executor(store, runner)
    executor.start()
    first = store.create_run(pid, "full", {})
    executor.wake()
    assert runner.started.wait(5)
    second = store.create_run(pid, "full", {})
    done = threading.Event()

    executor.stop_when_idle(lambda: True, done.set)

    assert not done.wait(0.5)  # the running run is not cancelled
    executor.cancel(first)  # ... it ends
    assert done.wait(5)
    assert store.get_run(second)["status"] == "queued"  # left for the next daemon
    executor.stop()


def test_stop_when_idle_also_waits_until_ready(tmp_path):
    executor = Executor(Store(tmp_path / "s.sqlite"), FakeRunner(None))
    executor.start()
    ready, done = threading.Event(), threading.Event()

    executor.stop_when_idle(ready.is_set, done.set)  # e.g. a fetch is running

    assert not done.wait(0.5)
    ready.set()
    assert done.wait(5)
    executor.stop()


def test_shutdown_when_idle_and_restart(api, monkeypatch):
    terminated = threading.Event()
    api.http.app.state.stop = terminated.set

    body = api.http.post("/shutdown", json={"when_idle": True, "restart": True}).json()

    assert body == {"ok": True, "when_idle": True, "restart": True, "running": None, "fetching": False,
                    "pid": os.getpid(), "running_runs": []}
    assert terminated.wait(5)
    assert api.http.app.state.restart is True


def test_wait_gone_waits_until_the_port_is_closed_and_the_process_exited(tmp_path, monkeypatch):
    from odoo_ci import client as client_module
    answers = iter([True, True])  # the server still answers twice, then its port is closed

    def handler(request):
        if next(answers, False):
            return httpx.Response(200, json={"ok": True, "pid": 42})
        raise httpx.ConnectError("refused")

    alive = iter([True, True, False])  # ... and the process runs its cleanup a little longer
    monkeypatch.setattr(client_module, "pid_alive", lambda pid: pid == 42 and next(alive, False))
    client = mock_client(make_config(tmp_path), handler)

    assert client.wait_gone(42, timeout=5, interval=0.01)
    assert next(alive, "done") == "done"


def test_wait_gone_gives_up_after_its_timeout(tmp_path, monkeypatch):
    from odoo_ci import client as client_module
    monkeypatch.setattr(client_module, "pid_alive", lambda pid: True)
    client = mock_client(make_config(tmp_path), lambda request: httpx.Response(200, json={"pid": 42}))
    assert not client.wait_gone(42, timeout=0.1, interval=0.01)


def test_wait_started_waits_for_another_daemon(tmp_path):
    pids = iter([None, 42, 43])  # down, still the old one, the new one

    def handler(request):
        pid = next(pids)
        if pid is None:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"pid": pid})

    assert mock_client(make_config(tmp_path), handler).wait_started(42, timeout=5, interval=0.01) == 43


def test_shutdown_says_which_process_stops(api):
    api.http.app.state.stop = lambda: None
    import os
    assert api.http.post("/shutdown").json()["pid"] == os.getpid()


# A daemon in its own process; its run's "Odoo" (and that one's "Chrome" child) stop only when cancelled.
SIGNAL_LAUNCHER = r'''
import sys, time
from pathlib import Path
import odoo_ci.daemon.__main__ as daemon
from odoo_ci.config import PostgresConfig
from odoo_ci.odoo_cmd import OdooEnv
from odoo_ci.worker import run_odoo

TMP = Path(sys.argv[1])


class HangingRunner:
    def __init__(self, cfg, store, *args):
        self.store = store

    def execute(self, run_id, cancel, lane=None):  # as Runner.execute: a cancel ends the run "cancelled"
        self.store.update_run(run_id, status="running", phase="tests")
        env = OdooEnv(python=Path(sys.executable), odoo_src=TMP, addons_path=[], data_dir=TMP,
                      pg=PostgresConfig(), version="18.0", demo=None)
        result = run_odoo(env, [], TMP / "events", on_event=lambda e: None, cancel=cancel, timeout=600,
                          stdout=TMP / "odoo.out", bootstrap=TMP / "odoo.py")
        self.store.update_run(run_id, status="cancelled" if result.cancelled else "error", phase=None,
                              finished_at=time.time())


daemon.Runner = HangingRunner
daemon.main()
'''

SIGNAL_ODOO = r'''
import os, subprocess, sys, time
from pathlib import Path
chrome = subprocess.Popen(["sleep", "600"])
Path(sys.argv[sys.argv.index("--odoo-src") + 1], "odoo.pids").write_text(f"{os.getpid()} {chrome.pid}")
time.sleep(600)
'''


def _gone(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except FileNotFoundError:
        return True


def _until(check, timeout, what):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, what
        time.sleep(0.1)


@pytest.mark.pg
@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT, None])  # None: `odoo-ci daemon stop`
def test_a_signal_stops_the_daemon_like_shutdown(tmp_path, sig):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    clone = ssh_clone(tmp_path)  # the daily fetch of this source hangs in ssh until killed
    ssh = fake_ssh(tmp_path, f"echo $$ > {tmp_path}/ssh.pid; sleep 60")
    data = tmp_path / "data"
    config = tmp_path / "config.toml"
    config.write_text(f'[general]\ndata_dir = "{data}"\ndaemon_port = {port}\n'
                      f'[versions."18.0"]\nvenv = "{tmp_path / "venv"}"\n'
                      f'[versions."18.0".sources.odoo]\npath = "{clone}"\nbranch = "origin/main"\n')
    data.mkdir()
    store = Store(data / "odoo-ci.sqlite")
    run_id = store.create_run(store.upsert_project(tmp_path / "repo", "repo", "18.0"), "full", {})
    (tmp_path / "launch.py").write_text(SIGNAL_LAUNCHER)
    (tmp_path / "odoo.py").write_text(SIGNAL_ODOO)
    with (tmp_path / "daemon.log").open("wb") as log:
        proc = subprocess.Popen([sys.executable, str(tmp_path / "launch.py"), str(tmp_path)],
                                env={**with_ssh(ssh), "ODOOCI_CONFIG": str(config)},
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        def serving():
            try:
                return httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200
            except httpx.HTTPError:
                return False

        _until(lambda: serving() and (tmp_path / "odoo.pids").exists() and (tmp_path / "ssh.pid").exists(),
               30, "the daemon, its run or its fetch never started")
        odoo, chrome = map(int, (tmp_path / "odoo.pids").read_text().split())
        ssh_pid = int((tmp_path / "ssh.pid").read_text())

        if sig is None:
            assert httpx.post(f"http://127.0.0.1:{port}/shutdown", json={}).json()["fetching"] is True
        else:
            proc.send_signal(sig)
        proc.wait(30)
    finally:
        if proc.poll() is None:
            proc.kill()
        log_text = (tmp_path / "daemon.log").read_text()

    assert proc.returncode == (-sig if sig else 0), log_text  # it still ends the way the signal ends a process
    assert not (data / "daemon.json").exists(), log_text
    assert store.get_run(run_id)["status"] == "cancelled", log_text  # as with /shutdown
    _until(lambda: all(map(_gone, (odoo, chrome, ssh_pid))), 10, "Odoo, Chrome or git's ssh outlived the daemon")


# --- two lanes (spec 2026-11-11-two-lanes) ---------------------------------------------------------------


class LaneRunner:
    """A runner whose runs block until released or cancelled. `steps[run_id]`: the holds the run asks for
    first (lane.wait), as the real runner does before its Odoo processes and its browser retry."""

    def __init__(self, store, steps=None):
        self.store = store
        self.steps = steps if steps is not None else {}
        self.lanes, self.cancelled, self.contended, self.held_during = {}, set(), {}, {}
        self.release: dict[int, threading.Event] = {}
        self.started: dict[int, threading.Event] = {}
        self.holds_done: dict[int, threading.Event] = {}
        self._lock = threading.Lock()

    def _event(self, table, run_id):
        with self._lock:
            return table.setdefault(run_id, threading.Event())

    def wait_started(self, run_id, timeout=5):
        assert self._event(self.started, run_id).wait(timeout), f"run {run_id} never started"

    def finish(self, run_id):
        self._event(self.release, run_id).set()

    def execute(self, run_id, cancel, lane=None):
        self.lanes[run_id] = lane.name
        self.store.update_run(run_id, status="running", held=None)
        self._event(self.started, run_id).set()
        for step in self.steps.get(run_id, ()):
            lane.wait(run_id, cancel, step)
        self._event(self.holds_done, run_id).set()
        release = self._event(self.release, run_id)
        while not release.is_set() and not cancel.is_set():
            cancel.wait(0.02)
        self.contended[run_id] = lane.is_contended(run_id)
        if cancel.is_set():
            self.cancelled.add(run_id)
            self.store.update_run(run_id, status="cancelled", finished_at=time.time())
        else:
            self.store.update_run(run_id, status="passed", finished_at=time.time())


def lanes_setup(tmp_path, steps=None, **executor_kw):
    from odoo_ci.lanes import make_lanes

    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path, "p", "18.0")
    runner = LaneRunner(store, steps)
    seen = []
    lanes = make_lanes(make_config(tmp_path / "data", workers=5, background_workers=2))
    executor = Executor(store, runner, on_finished=seen.append, lanes=lanes, **executor_kw)
    return SimpleNamespace(store=store, pid=pid, runner=runner, seen=seen, executor=executor)


def until(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def background(t):
    return t.store.create_run(t.pid, "baseline", {"background": True})  # the scheduler's


def test_a_foreground_run_starts_while_a_background_run_runs(tmp_path):
    t = lanes_setup(tmp_path)
    bg = background(t)
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(bg)

    fg = t.store.create_run(t.pid, "full", {})
    t.executor.wake()
    t.runner.wait_started(fg)

    assert t.store.get_run(bg)["status"] == "running"
    assert t.runner.lanes == {bg: "background", fg: "foreground"}
    assert sorted(t.executor.running_all()) == [bg, fg] and t.executor.running() == fg
    t.runner.finish(fg)
    t.runner.finish(bg)
    assert until(lambda: set(t.seen) == {bg, fg})
    t.executor.stop()
    assert bg not in t.runner.cancelled


def test_gates_hold_only_the_background_lane(tmp_path):
    gate = ["background_idle_minutes"]
    t = lanes_setup(tmp_path, background_gate=lambda: gate[0])
    bg = background(t)
    fast = t.store.create_run(t.pid, "fast", {})
    t.runner.finish(fast)
    t.executor.start()
    t.executor.wake()

    assert until(lambda: fast in t.seen)
    assert until(lambda: t.store.get_run(bg)["held"] == "background_idle_minutes")
    assert t.store.get_run(bg)["status"] == "queued"
    assert t.executor.lanes_status()["background"]["held"] == "background_idle_minutes"

    gate[0] = None
    t.executor.wake()
    t.runner.wait_started(bg)
    assert t.store.get_run(bg)["held"] is None
    t.executor.stop()


def test_basechecks_go_before_other_queued_foreground_runs(tmp_path):
    t = lanes_setup(tmp_path)
    full = t.store.create_run(t.pid, "full", {})
    check = t.store.create_run(t.pid, "basecheck", {"from_run": full})
    for run_id in (full, check):
        t.runner.finish(run_id)

    t.executor.start()
    t.executor.wake()

    assert until(lambda: len(t.seen) == 2)
    t.executor.stop()
    assert t.seen == [check, full]


def test_cancel_finds_a_run_in_either_lane(tmp_path):
    from odoo_ci.daemon.scheduler import USER_CANCELLED

    t = lanes_setup(tmp_path)
    bg = background(t)
    fg = t.store.create_run(t.pid, "full", {})
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(bg)
    t.runner.wait_started(fg)
    queued = t.store.create_run(t.pid, "fast", {})

    assert t.executor.cancel(queued) and t.store.get_run(queued)["status"] == "cancelled"
    assert t.executor.cancel(bg) and t.executor.cancel(fg)
    assert until(lambda: t.runner.cancelled == {bg, fg})
    assert t.store.get_run(bg)["error"] == USER_CANCELLED
    assert not t.executor.cancel(9999)
    t.executor.stop()


def test_stop_cancels_both_lanes_within_the_deadline(tmp_path):
    t = lanes_setup(tmp_path)
    bg = background(t)
    fg = t.store.create_run(t.pid, "full", {})
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(bg)
    t.runner.wait_started(fg)

    started = time.monotonic()
    t.executor.stop(timeout=5)

    assert time.monotonic() - started < 3
    assert t.runner.cancelled == {bg, fg}
    assert t.executor.running_all() == []


def test_stop_ends_a_run_waiting_in_a_hold(tmp_path):
    bg_steps = {}
    t = lanes_setup(tmp_path, steps=bg_steps)
    fg = t.store.create_run(t.pid, "full", {})
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(fg)
    bg = background(t)
    bg_steps[bg] = ["retry"]  # waits for an idle foreground lane (up to 30 min)
    t.executor.wake()
    assert until(lambda: t.store.get_run(bg)["held"] == "foreground_busy")

    started = time.monotonic()
    t.executor.stop(timeout=5)

    assert time.monotonic() - started < 3
    assert bg in t.runner.cancelled


def test_stop_when_idle_waits_for_both_lanes_and_the_fetch(tmp_path):
    t = lanes_setup(tmp_path)
    bg = background(t)
    fg = t.store.create_run(t.pid, "full", {})
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(bg)
    t.runner.wait_started(fg)
    later = t.store.create_run(t.pid, "fast", {})
    fetching = [True]
    done = threading.Event()

    assert t.executor.stop_when_idle(lambda: not fetching[0], done.set) == fg
    t.runner.finish(fg)
    assert until(lambda: fg in t.seen)
    assert not done.wait(0.5)  # the background baseline is waited for, not cancelled
    t.runner.finish(bg)
    assert until(lambda: bg in t.seen)
    assert not done.wait(0.5)  # the fetch
    fetching[0] = False

    assert done.wait(5)
    t.executor.stop()
    assert t.store.get_run(later)["status"] == "queued" and bg not in t.runner.cancelled


def memory_guard(readings, **kw):
    from odoo_ci.memory import MemoryGuard

    return MemoryGuard(6, 2, read=lambda: readings[0], **{"check_every": 0.05, "sample_every": 0.05,
                                                          "grace": 0.3, **kw})


def test_memory_start_gate_holds_the_background_run(tmp_path):
    memory = [4.1]
    t = lanes_setup(tmp_path, memory=memory_guard(memory))
    bg = background(t)
    fast = t.store.create_run(t.pid, "fast", {})
    t.runner.finish(fast)
    t.executor.start()
    t.executor.wake()

    assert until(lambda: fast in t.seen)  # the foreground lane has no memory gate
    assert until(lambda: t.store.get_run(bg)["held"] == "memory")
    assert t.store.get_run(bg)["status"] == "queued"

    memory[0] = 8.0
    t.runner.wait_started(bg)
    t.executor.stop()


def test_a_background_process_waits_for_the_start_gate(tmp_path):
    from odoo_ci.memory import MemoryGuard

    memory, reads = [4.0], []

    def read():
        reads.append(1)
        return 8.0 if len(reads) == 1 else memory[0]  # the run starts; then memory drops before a process

    steps = {}
    t = lanes_setup(tmp_path, steps=steps, memory=MemoryGuard(6, 2, read=read, check_every=0.05,
                                                              sample_every=0.05))
    bg = background(t)
    steps[bg] = ["process"]
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(bg)
    assert until(lambda: t.store.get_run(bg)["held"] == "memory")
    assert not t.runner._event(t.runner.holds_done, bg).is_set()

    memory[0] = 8.0

    assert t.runner._event(t.runner.holds_done, bg).wait(5)
    assert t.store.get_run(bg)["held"] is None
    t.executor.stop()


def held_for_memory(tmp_path, **executor_kw):
    """A background run that started, then waits for memory before a process (4 GB available, needs 6)."""
    from odoo_ci.memory import MemoryGuard

    reads = []

    def read():
        reads.append(1)
        return 8.0 if len(reads) == 1 else 4.0

    steps = {}
    t = lanes_setup(tmp_path, steps=steps, memory=MemoryGuard(6, 2, read=read, check_every=0.05, sample_every=0.05),
                    **executor_kw)
    bg = background(t)
    steps[bg] = ["process"]
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(bg)
    assert until(lambda: t.store.get_run(bg)["held"] == "memory")
    return t, bg


def test_a_run_waits_for_memory_at_most_memory_wait(tmp_path):
    t, bg = held_for_memory(tmp_path, memory_wait=0.3)

    assert until(lambda: bg in t.seen) and bg in t.runner.cancelled  # it held its prepared database all along
    assert t.store.get_run(bg)["error"] == ("stopped: memory low for 0 min (4.0 GB available; "
                                            "needs 6 GB to start an Odoo process)")
    t.executor.stop()
    assert [r["id"] for r in t.store.list_runs() if r["mode"] == "baseline"] == [bg]  # not queued again


def test_stop_when_idle_does_not_wait_for_a_run_held_for_memory(tmp_path):
    t, bg = held_for_memory(tmp_path)  # memory_wait: 30 min
    done = threading.Event()

    t.executor.stop_when_idle(lambda: True, done.set)

    assert done.wait(5)
    assert bg in t.runner.cancelled
    assert t.store.get_run(bg)["error"] == "stopped: the daemon stopped while this run waited for memory"
    t.executor.stop()


def test_held_stays_while_another_step_of_the_run_still_waits(tmp_path):
    """Two steps of the run waiting at once: the first that leaves does not clear `held` for the other."""
    from odoo_ci.memory import MemoryGuard

    memory = [4.0]
    t = lanes_setup(tmp_path, memory=MemoryGuard(6, 2, read=lambda: memory[0], check_every=2, sample_every=0.05))
    bg = background(t)
    hold = t.executor._lanes["background"].lane.hold
    t.executor._lanes["background"].current = (bg, threading.Event())
    one, two = threading.Event(), threading.Event()
    first = threading.Thread(target=hold, args=(bg, one, "process"), daemon=True)
    second = threading.Thread(target=hold, args=(bg, two, "process"), daemon=True)
    first.start()
    second.start()
    assert until(lambda: t.store.get_run(bg)["held"] == "memory")

    one.set()
    first.join(5)

    assert t.store.get_run(bg)["held"] == "memory" and t.executor.lanes_status()["background"]["held"] == "memory"
    two.set()
    second.join(5)
    assert t.store.get_run(bg)["held"] is None


class FinishesAtTheCancel(LaneRunner):
    """A run whose last test ends just as the executor cancels it: it ends passed all the same."""

    def execute(self, run_id, cancel, lane=None):
        self.store.update_run(run_id, status="running")
        self._event(self.started, run_id).set()
        cancel.wait(5)
        self.store.update_run(run_id, status="passed", finished_at=time.time())


def test_the_memory_floor_leaves_no_error_on_a_run_that_ended_passed(tmp_path):
    from odoo_ci.lanes import make_lanes

    memory = [8.0]
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path, "p", "18.0")
    runner, seen = FinishesAtTheCancel(store), []
    executor = Executor(store, runner, on_finished=seen.append, memory=memory_guard(memory),
                        lanes=make_lanes(make_config(tmp_path / "data", workers=5, background_workers=2)))
    bg = store.create_run(pid, "baseline", {"background": True})
    executor.start()
    executor.wake()
    runner.wait_started(bg)

    memory[0] = 1.6

    assert until(lambda: bg in seen)
    executor.stop()
    assert store.get_run(bg)["status"] == "passed" and store.get_run(bg)["error"] is None


def test_low_memory_for_the_grace_period_cancels_the_background_run(tmp_path):
    memory = [8.0]
    t = lanes_setup(tmp_path, memory=memory_guard(memory))
    bg = background(t)
    fg = t.store.create_run(t.pid, "full", {})
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(bg)
    t.runner.wait_started(fg)

    memory[0] = 1.6

    assert until(lambda: bg in t.seen) and bg in t.runner.cancelled
    assert t.store.get_run(bg)["error"] == "stopped: memory low (1.6 GB available; needs 2 GB)"
    assert t.store.get_run(fg)["status"] == "running" and fg not in t.runner.cancelled
    t.executor.stop()
    assert [r["id"] for r in t.store.list_runs() if r["mode"] == "baseline"] == [bg]  # not queued again


def test_a_short_memory_dip_does_not_cancel(tmp_path):
    memory = [8.0]
    t = lanes_setup(tmp_path, memory=memory_guard(memory, grace=0.5))
    bg = background(t)
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(bg)

    memory[0] = 1.0
    time.sleep(0.2)
    memory[0] = 8.0
    time.sleep(0.6)

    assert t.store.get_run(bg)["status"] == "running"
    t.runner.finish(bg)
    assert until(lambda: bg in t.seen)
    t.executor.stop()
    assert bg not in t.runner.cancelled


def test_the_retry_waits_for_an_idle_foreground(tmp_path):
    steps = {}
    t = lanes_setup(tmp_path, steps=steps)
    fg = t.store.create_run(t.pid, "full", {})
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(fg)
    bg = background(t)
    steps[bg] = ["retry"]
    t.executor.wake()
    assert until(lambda: t.store.get_run(bg)["held"] == "foreground_busy")
    assert not t.runner._event(t.runner.holds_done, bg).is_set()

    t.runner.finish(fg)

    assert t.runner._event(t.runner.holds_done, bg).wait(5)
    assert t.store.get_run(bg)["held"] is None
    t.executor.stop()


def test_while_stopping_when_idle_the_retry_does_not_wait_for_queued_foreground_runs(tmp_path):
    steps = {}
    t = lanes_setup(tmp_path, steps=steps)  # retry_wait: 30 min
    fg = t.store.create_run(t.pid, "full", {})
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(fg)
    bg = background(t)
    steps[bg] = ["retry"]
    t.executor.wake()
    assert until(lambda: t.store.get_run(bg)["held"] == "foreground_busy")
    later = t.store.create_run(t.pid, "fast", {})  # stays queued: no run starts any more
    done = threading.Event()
    t.executor.stop_when_idle(lambda: True, done.set)

    t.runner.finish(fg)

    assert t.runner._event(t.runner.holds_done, bg).wait(5)  # not 30 min behind a run that never starts
    t.runner.finish(bg)
    assert done.wait(5)
    t.executor.stop()
    assert t.store.get_run(later)["status"] == "queued"


def test_the_retry_waits_at_most_retry_wait(tmp_path):
    steps = {}
    t = lanes_setup(tmp_path, steps=steps, retry_wait=0.3)
    fg = t.store.create_run(t.pid, "full", {})
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(fg)
    bg = background(t)
    steps[bg] = ["retry"]
    t.executor.wake()

    assert t.runner._event(t.runner.holds_done, bg).wait(5)  # the foreground run still runs
    assert t.store.get_run(fg)["status"] == "running"
    t.executor.stop()


def test_a_background_run_beside_a_foreground_one_is_contended(tmp_path):
    t = lanes_setup(tmp_path)
    alone = background(t)
    t.runner.finish(alone)
    t.executor.start()
    t.executor.wake()
    assert until(lambda: alone in t.seen)
    beside = background(t)
    t.executor.wake()
    t.runner.wait_started(beside)
    fg = t.store.create_run(t.pid, "fast", {})
    t.runner.finish(fg)
    t.executor.wake()
    assert until(lambda: fg in t.seen)  # the foreground run is over before the background one ends

    t.runner.finish(beside)

    assert until(lambda: beside in t.seen)
    t.executor.stop()
    assert t.runner.contended == {alone: False, beside: True, fg: False}


def test_replace_cancels_a_running_background_baseline_without_requeueing(tmp_path):
    t = lanes_setup(tmp_path)
    bg = background(t)
    t.executor.start()
    t.executor.wake()
    t.runner.wait_started(bg)
    manual = t.store.create_run(t.pid, "baseline", {})  # `odoo-ci baseline run --replace`

    assert t.executor.replace(bg, manual)
    t.executor.wake()

    t.runner.wait_started(manual)
    assert until(lambda: bg in t.seen) and bg in t.runner.cancelled
    run = t.store.get_run(bg)
    assert run["status"] == "cancelled" and run["warnings"] == [f"replaced by run {manual} (odoo-ci baseline run)"]
    assert t.runner.lanes[manual] == "foreground"
    assert not t.executor.replace(manual, manual)  # only a running background run is replaced
    t.executor.stop()
    assert sorted(r["id"] for r in t.store.list_runs() if r["mode"] == "baseline") == [bg, manual]


def running_background_baseline(api):
    api.runner.block = True
    pid = api.store.upsert_project(api.repo, api.repo.name, "18.0")
    bg = api.store.create_run(pid, "baseline", {"background": True})  # the scheduler's
    api.executor.wake()
    assert api.runner.started.wait(5)
    return pid, bg


def test_post_runs_queues_a_background_baseline_as_the_scheduler_does(api):
    """Internal (scripts/measure_two_lanes.py): `"background": true` queues the scheduler's kind of baseline,
    once per project; a client never writes to the daemon's store itself."""
    api.executor.background_gate = lambda: "background_hours"  # it stays queued

    reply = create(api, mode="baseline", background=True)

    assert reply.status_code == 200
    run = api.store.get_run(reply.json()["run_id"])
    assert run["args"]["background"] is True and run["lane"] == "background" and run["status"] == "queued"
    again = create(api, mode="baseline", background=True)
    assert again.status_code == 409 and f"run {run['id']}" in again.json()["detail"]
    assert create(api, mode="full", background=True).status_code == 400
    assert "background" not in api.store.get_run(create(api, mode="full").json()["run_id"])["args"]


def test_a_manual_baseline_keeps_a_running_background_one_by_default(api):
    _, bg = running_background_baseline(api)
    before = len(api.store.list_runs())

    reply = create(api, mode="baseline").json()

    assert reply == {"run_id": bg, "kept": bg}
    assert len(api.store.list_runs()) == before and api.store.get_run(bg)["status"] == "running"
    assert create(api, mode="baseline", on_running="keep").json() == {"run_id": bg, "kept": bg}
    api.runner.block = False


def test_a_manual_baseline_replaces_a_running_background_one_when_asked(api):
    _, bg = running_background_baseline(api)
    api.runner.block = False  # for the next run: the background one blocks until it is cancelled

    reply = create(api, mode="baseline", on_running="replace").json()

    assert reply["kept"] is None and reply["replaced"] == [bg] and reply["run_id"] != bg
    run = wait_for(api, bg, {"cancelled"})
    assert run["warnings"] == [f"replaced by run {reply['run_id']} (odoo-ci baseline run)"]
    assert wait_for(api, reply["run_id"], {"failed"})["lane"] == "foreground"
    assert sorted(r["id"] for r in api.store.list_runs() if r["mode"] == "baseline") == [bg, reply["run_id"]]


def starting_background_baseline(api):
    """A background baseline its lane has taken but that is not marked running yet (its runner starts)."""
    gate, entered, real = threading.Event(), threading.Event(), api.runner.execute
    pid = api.store.upsert_project(api.repo, api.repo.name, "18.0")
    bg = api.store.create_run(pid, "baseline", {"background": True})  # the scheduler's

    def execute(run_id, cancel, lane=None):
        if run_id != bg:
            return real(run_id, cancel, lane)
        entered.set()
        assert gate.wait(5)
        api.store.update_run(run_id, status="running")
        api.runner.started.set()
        cancel.wait(10)
        api.store.update_run(run_id, status="cancelled", finished_at=time.time())
        return None

    api.runner.execute = execute
    api.executor.wake()
    assert entered.wait(5)
    assert api.store.get_run(bg)["status"] == "queued"
    return bg, gate


@pytest.mark.parametrize("on_running", [None, "keep"])
def test_a_manual_baseline_keeps_a_background_one_its_lane_is_starting(api, on_running):
    bg, gate = starting_background_baseline(api)

    reply = create(api, mode="baseline", **({"on_running": on_running} if on_running else {})).json()

    assert reply == {"run_id": bg, "kept": bg}
    gate.set()
    assert api.runner.started.wait(5)
    assert api.store.get_run(bg)["status"] == "running"
    assert [r["id"] for r in api.store.list_runs() if r["mode"] == "baseline"] == [bg]  # nothing else queued
    api.executor.cancel(bg)


def test_a_manual_baseline_replaces_a_background_one_its_lane_is_starting(api):
    bg, gate = starting_background_baseline(api)

    reply = create(api, mode="baseline", on_running="replace").json()

    assert reply["replaced"] == [bg] and reply["run_id"] != bg
    gate.set()
    assert wait_for(api, bg, {"cancelled"})["warnings"] == [f"replaced by run {reply['run_id']} (odoo-ci baseline run)"]
    assert wait_for(api, reply["run_id"], {"failed"})["lane"] == "foreground"


def test_on_running_only_concerns_the_same_project(api, tmp_path):
    _, bg = running_background_baseline(api)
    other = make_repo(tmp_path / "psae-other", {"b/__manifest__.py": manifest()}, branch="18.0-y")
    add_origin(other, tmp_path / "other.git", ["staging"])

    reply = create(api, repo=str(other / "b"), mode="baseline", on_running="replace").json()

    assert reply["kept"] is None and reply.get("replaced") in (None, []) and reply["run_id"] != bg
    assert api.store.get_run(bg)["status"] == "running"
    assert create(api, mode="full").json().get("kept") is None  # another mode never keeps anything
    api.runner.block = False


def test_health_reports_lanes_and_memory(api):
    _, bg = running_background_baseline(api)
    queued = create(api, mode="full").json()["run_id"]

    health = api.http.get("/health").json()

    assert health["lanes"]["background"]["running"] == bg
    assert health["lanes"]["background"]["queued"] == 0 and "held" in health["lanes"]["background"]
    assert health["lanes"]["foreground"]["queued"] + (health["lanes"]["foreground"]["running"] == queued) == 1
    assert {"workers", "running", "queued", "last_active"} <= set(health["lanes"]["foreground"])
    assert set(health["memory"]) == {"available_gb", "min_gb", "stop_gb"}
    assert health["memory"]["min_gb"] == 6 and health["memory"]["stop_gb"] == 2
    api.runner.block = False


def test_shutdown_lists_every_running_run(api):
    terminated = threading.Event()
    api.http.app.state.stop = terminated.set
    _, bg = running_background_baseline(api)

    body = api.http.post("/shutdown", json={"when_idle": True}).json()

    assert body["running"] == bg and body["running_runs"] == [bg]
    assert not terminated.wait(0.5)  # waits for the background baseline
    api.executor.cancel(bg)
    assert terminated.wait(5)


def test_dashboard_has_a_lane_column(api):
    page = api.http.get("/").text
    assert '"lane"' in page and 'run.lane === "background" ? "bg" : ""' in page
