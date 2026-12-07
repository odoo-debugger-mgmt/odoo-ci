import json
import threading
import time
from pathlib import Path
from unittest.mock import ANY

import pytest

from odoo_ci import gitutil
from odoo_ci.config import SourceRepo, VersionConfig
from odoo_ci.daemon.fetchjob import FetchJobs, fetch_error_text
from odoo_ci.errors import GitError, GitTimeout
from odoo_ci.store import Store

from tests.helpers import add_origin, fake_ssh, git, make_config, make_repo, ssh_clone

NAMES = ("odoo", "enterprise", "design-themes")


def build(tmp_path, names=NAMES, version="18.0", **overrides):
    """A config whose sources are real git repos at tmp_path/<name>, and a store."""
    sources = {}
    for name in names:
        make_repo(tmp_path / name, {"f": "x"})
        sources[name] = SourceRepo(name, tmp_path / name, f"origin/{version}")
    cfg = make_config(tmp_path / "d", {version: VersionConfig(version, tmp_path / "venv", sources)}, **overrides)
    return cfg, Store(tmp_path / "s.sqlite")


def wait_finished(jobs, timeout=10):
    deadline = time.monotonic() + timeout
    while jobs.current()["state"] == "running":
        assert time.monotonic() < deadline, "job did not finish"
        time.sleep(0.01)


def test_a_job_fetches_in_parallel_and_records_each_source(tmp_path):
    cfg, store = build(tmp_path)
    timeouts = set()

    def fake(path, ref, timeout=None):
        timeouts.add(timeout)
        if path.name == "enterprise":
            raise GitError("Permission denied (publickey).", hint="the daemon has no SSH agent; …")
        if path.name == "design-themes":
            raise GitTimeout("timed out after 15 min", hint="raise fetch_timeout_minutes …")

    jobs = FetchJobs(cfg, store, fetch=fake)
    job = jobs.run_if_idle()
    assert job["state"] == "finished" and job["origin"] == "daily" and job["id"] == 1
    assert job["sources"]["18.0/odoo"]["state"] == "ok" and job["sources"]["18.0/odoo"]["seconds"] >= 0
    assert job["sources"]["18.0/enterprise"] == {"state": "failed", "seconds": ANY,
        "error": "Permission denied (publickey). — the daemon has no SSH agent; …"}
    assert job["sources"]["18.0/design-themes"]["state"] == "timed out"
    assert job["results"]["18.0/design-themes"] == "timed out after 15 min — raise fetch_timeout_minutes …"
    assert json.loads(store.get_meta("last_fetch_results")) == job["results"]
    assert json.loads(store.get_meta("fetch_job")) == job
    assert timeouts == {15 * 60}


def test_at_most_fetch_parallel_sources_fetch_at_once(tmp_path):
    cfg, store = build(tmp_path, names=("a", "b", "c", "d", "e"), fetch_parallel=2)
    lock = threading.Lock()
    state = {"now": 0, "peak": 0}

    def fake(path, ref, timeout=None):
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        time.sleep(0.2)
        with lock:
            state["now"] -= 1

    FetchJobs(cfg, store, fetch=fake).run_if_idle()
    assert state["peak"] == 2


def test_sources_sharing_a_git_directory_are_fetched_one_after_another(tmp_path):
    cfg, store = build(tmp_path, names=("odoo", "enterprise"), fetch_parallel=3)
    git(tmp_path / "odoo", "worktree", "add", "-q", str(tmp_path / "odoo17"), "-b", "w17")
    v17 = VersionConfig("17.0", tmp_path / "venv", {"odoo": SourceRepo("odoo", tmp_path / "odoo17", "origin/17.0")})
    cfg.versions["17.0"] = v17
    spans = {}

    def fake(path, ref, timeout=None):
        start = time.monotonic()
        time.sleep(0.15)
        spans[path.name] = (start, time.monotonic())

    FetchJobs(cfg, store, fetch=fake).run_if_idle()
    (s1, e1), (s2, e2) = spans["odoo"], spans["odoo17"]
    assert e1 <= s2 or e2 <= s1
    assert set(spans) == {"odoo", "odoo17", "enterprise"}


def test_start_returns_at_once_and_a_second_start_joins(tmp_path):
    cfg, store = build(tmp_path)
    release = threading.Event()
    jobs = FetchJobs(cfg, store, fetch=lambda path, ref, timeout=None: release.wait(10))
    first, started = jobs.start()
    assert started and first["state"] == "running" and first["origin"] == "api"
    assert set(s["state"] for s in first["sources"].values()) <= {"pending", "fetching"}
    joined, started = jobs.start()
    assert not started and joined["id"] == first["id"] and jobs.run_if_idle() is None
    release.set()
    wait_finished(jobs)
    assert jobs.start()[0]["id"] == first["id"] + 1
    wait_finished(jobs)


def test_an_unexpected_error_fails_one_source_and_the_job_still_ends(tmp_path):
    cfg, store = build(tmp_path)

    def fake(path, ref, timeout=None):
        if path.name == "design-themes":
            raise RuntimeError("boom")

    job = FetchJobs(cfg, store, fetch=fake).run_if_idle()
    assert job["state"] == "finished" and job["sources"]["18.0/odoo"]["state"] == "ok"
    assert job["sources"]["18.0/design-themes"]["error"] == "boom"
    assert job["sources"]["18.0/design-themes"]["state"] == "failed"


def test_a_source_whose_path_is_missing_fails_alone(tmp_path):
    cfg, store = build(tmp_path)
    cfg.versions["18.0"].sources["enterprise"] = SourceRepo("enterprise", tmp_path / "nowhere", "origin/18.0")

    def fake(path, ref, timeout=None):
        if not path.exists():
            raise FileNotFoundError(str(path))

    job = FetchJobs(cfg, store, fetch=fake).run_if_idle()
    assert job["state"] == "finished" and job["sources"]["18.0/odoo"]["state"] == "ok"
    assert job["sources"]["18.0/enterprise"]["state"] == "failed"


def test_a_job_running_at_startup_becomes_interrupted(tmp_path):
    cfg, store = build(tmp_path)
    store.set_meta("fetch_job", json.dumps({"id": 4, "state": "running", "origin": "api", "started_at": 1.0,
        "finished_at": None, "sources": {"18.0/odoo": {"state": "fetching", "error": None, "seconds": None}},
        "results": {}}))
    job = FetchJobs(cfg, store).current()
    assert job["state"] == "interrupted" and job["finished_at"] is not None
    assert job["sources"]["18.0/odoo"]["state"] == "fetching"
    assert FetchJobs(cfg, store, fetch=lambda *a, **k: None).run_if_idle()["id"] == 5


def test_record_replaces_one_group_and_keeps_the_other(tmp_path):
    cfg, store = build(tmp_path)
    jobs = FetchJobs(cfg, store)
    jobs.record({"18.0/odoo": "ok", "project/acme": "ok", "baseline/acme": "boom"}, 1.0)
    jobs.record({"18.0/odoo": "bad", "17.0/odoo": "ok"}, 2.0)
    assert json.loads(store.get_meta("last_fetch_results")) == {
        "18.0/odoo": "bad", "17.0/odoo": "ok", "project/acme": "ok", "baseline/acme": "boom"}
    jobs.record({"project/other": "ok"}, 3.0)
    assert json.loads(store.get_meta("last_fetch_results")) == {
        "18.0/odoo": "bad", "17.0/odoo": "ok", "project/other": "ok"}
    assert store.get_meta("last_fetch") == "3.0"


def test_a_config_without_sources_finishes_an_empty_job(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    assert FetchJobs(make_config(tmp_path / "d"), store).run_if_idle()["state"] == "finished"


def test_fetch_error_text():
    assert fetch_error_text(GitError("bad", hint="try x")) == "bad — try x"
    assert fetch_error_text(GitError("bad")) == "bad"
    assert fetch_error_text(GitError("bad", hint="")) == "bad"
    assert fetch_error_text(RuntimeError()) == "RuntimeError()"


def test_the_real_fetch_in_a_job_ends_ok_for_a_local_remote_and_failed_with_the_hint_for_a_refused_ssh_one(
        tmp_path, monkeypatch):
    plain_src = make_repo(tmp_path / "plain-src", {"f": "1"})
    add_origin(plain_src, tmp_path / "plain.git", ["main"])
    git(tmp_path, "clone", "-q", str(tmp_path / "plain.git"), "plain")
    ssh = fake_ssh(tmp_path, 'echo "git@github.com: Permission denied (publickey)." >&2; exit 255')
    monkeypatch.setenv("GIT_SSH_COMMAND", ssh)
    monkeypatch.delenv("GIT_SSH", raising=False)
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    (tmp_path / "ssh").mkdir()
    remote = ssh_clone(tmp_path / "ssh")
    sources = {"plain": SourceRepo("plain", tmp_path / "plain", "origin/main"),
               "remote": SourceRepo("remote", remote, "origin/main")}
    cfg = make_config(tmp_path / "d", {"18.0": VersionConfig("18.0", tmp_path / "venv", sources)})
    job = FetchJobs(cfg, Store(tmp_path / "s.sqlite")).run_if_idle()  # the real gitutil.fetch
    assert job["sources"]["18.0/plain"]["state"] == "ok"
    failed = job["sources"]["18.0/remote"]
    assert failed["state"] == "failed"
    assert failed["error"].startswith("git@github.com: Permission denied (publickey). — the daemon has no SSH agent")


def test_worktrees_are_grouped_by_git_directory_without_path_format_absolute(tmp_path, monkeypatch):
    from odoo_ci.daemon.fetchjob import _group_key
    make_repo(tmp_path / "a", {"f": "x"})
    git(tmp_path / "a", "worktree", "add", "-q", str(tmp_path / "b"), "-b", "w")
    real = gitutil.git

    def old_git(repo, *args, **kw):  # git < 2.31 does not know --path-format
        assert "--path-format=absolute" not in args
        return real(repo, *args, **kw)

    monkeypatch.setattr(gitutil, "git", old_git)
    assert _group_key(tmp_path / "a") == _group_key(tmp_path / "b") == str((tmp_path / "a" / ".git").resolve())


def _gone(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except FileNotFoundError:
        return True


def test_stop_kills_the_running_fetches_and_records_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(gitutil, "_stopping", False)  # restored after the test: stop() refuses new remote calls
    pids = tmp_path / "ssh.pids"
    monkeypatch.setenv("GIT_SSH_COMMAND", fake_ssh(tmp_path, f"echo $$ >> {pids}; sleep 60"))
    monkeypatch.delenv("GIT_SSH", raising=False)
    sources = {}
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        sources[name] = SourceRepo(name, ssh_clone(tmp_path / name), "origin/main")
    cfg = make_config(tmp_path / "d", {"18.0": VersionConfig("18.0", tmp_path / "venv", sources)})
    store = Store(tmp_path / "s.sqlite")
    jobs = FetchJobs(cfg, store)  # the real gitutil.fetch
    jobs.start()
    deadline = time.monotonic() + 10
    while len(pids.read_text().split() if pids.exists() else []) < 2:
        assert time.monotonic() < deadline, "the fetches never reached ssh"
        time.sleep(0.05)
    started = time.monotonic()

    jobs.stop()

    assert time.monotonic() - started < 5
    assert all(_gone(int(pid)) for pid in pids.read_text().split())
    time.sleep(0.5)  # the job's threads see their killed git
    assert json.loads(store.get_meta("fetch_job"))["state"] == "running"  # the next daemon says "interrupted"
    assert store.get_meta("last_fetch_results") is None  # a killed fetch is not a failed one
    with pytest.raises(GitError, match="stopping"):  # and no new one starts
        gitutil.fetch(sources["a"].path, "origin/main", timeout=30)
