import threading
import time

import pytest

from odoo_ci.errors import RunCancelled
from odoo_ci.runner import run_precommit
from odoo_ci.testspec import specs_for_failures
from tests.helpers import git, make_repo, manifest


def fake_precommit(tmp_path, code, output="trailing-whitespace....Failed", sleep=0):
    tool = tmp_path / "bin" / "pre-commit"
    tool.parent.mkdir(exist_ok=True)
    tool.write_text(f"#!/bin/sh\necho \"$@\" > args\ngit ls-files > files\nsleep {sleep}\necho '{output}'\nexit {code}\n")
    tool.chmod(0o755)
    return lambda name: str(tool) if name == "pre-commit" else None


def repo_with_config(tmp_path):
    repo = make_repo(tmp_path / "r", {"m/__manifest__.py": manifest(), "m/__init__.py": "",
                                      ".gitignore": "*.log\n", ".pre-commit-config.yaml": "repos: []\n"})
    (repo / "m" / "kept.log").write_text("committed though ignored")
    git(repo, "add", "-f", "m/kept.log")
    git(repo, "commit", "-qm", "a committed file .gitignore matches")
    return repo


def test_a_failing_precommit_is_an_error_result_naming_the_commit(tmp_path):
    repo = repo_with_config(tmp_path)
    head = git(repo, "rev-parse", "HEAD")
    (repo / "m" / "dirty.py").write_text("x = 1   \n")  # not committed: runbot checks the pushed commit

    result = run_precommit(repo, head, tmp_path / "work", tmp_path / "data", which=fake_precommit(tmp_path, 1),
                           dirty=True)

    assert result["test_id"] == "precommit" and result["status"] == "error"
    assert head[:12] in result["message"] and "uncommitted changes are not checked" in result["message"]
    assert "trailing-whitespace....Failed" in result["log_tail"]
    assert not (repo / "args").exists()  # never run in the checkout
    assert not (tmp_path / "work").exists()  # the export is removed


def test_the_export_keeps_committed_files_that_match_gitignore(tmp_path, monkeypatch):
    repo = repo_with_config(tmp_path)
    seen = {}
    original = __import__("subprocess").Popen

    def spy(cmd, cwd=None, **kw):
        if cmd[0].endswith("pre-commit"):
            seen["files"] = git(cwd, "ls-files").split("\n")
        return original(cmd, cwd=cwd, **kw)

    monkeypatch.setattr("odoo_ci.runner.subprocess.Popen", spy)
    run_precommit(repo, "HEAD", tmp_path / "w", tmp_path / "d", which=fake_precommit(tmp_path, 0))
    assert "m/kept.log" in seen["files"]  # committed files that match .gitignore are kept


def test_only_hook_failures_are_results_other_exits_are_warnings(tmp_path):
    repo = repo_with_config(tmp_path)
    crashed = run_precommit(repo, "HEAD", tmp_path / "w", tmp_path / "d",
                            which=fake_precommit(tmp_path, 3, output="An unexpected error has occurred: CalledProcessError"))
    assert isinstance(crashed, str) and "could not run pre-commit" in crashed and "unexpected error" in crashed


def test_a_passing_precommit_and_a_repo_without_config_report_nothing(tmp_path):
    repo = repo_with_config(tmp_path)
    assert run_precommit(repo, "HEAD", tmp_path / "w", tmp_path / "d", which=fake_precommit(tmp_path, 0)) is None
    bare = make_repo(tmp_path / "bare", {"m/__manifest__.py": manifest()})
    assert run_precommit(bare, "HEAD", tmp_path / "w2", tmp_path / "d", which=lambda name: None) is None


def test_missing_precommit_is_a_warning(tmp_path):
    repo = repo_with_config(tmp_path)
    result = run_precommit(repo, "HEAD", tmp_path / "w", tmp_path / "d", which=lambda name: None)
    assert isinstance(result, str) and "pre-commit" in result and "install" in result


def test_a_cancel_stops_precommit(tmp_path):
    repo = repo_with_config(tmp_path)
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    started = time.monotonic()
    with pytest.raises(RunCancelled):
        run_precommit(repo, "HEAD", tmp_path / "w", tmp_path / "d", which=fake_precommit(tmp_path, 0, sleep=30),
                      cancel=cancel)
    assert time.monotonic() - started < 10


def test_a_precommit_result_is_rerun_with_the_failures_not_warned_about():
    specs, warnings = specs_for_failures([{"test_id": "precommit", "module": None, "klass": None, "method": None}])
    assert specs == [] and warnings == []


def test_a_run_checks_a_commit_once_and_reruns_check_it_only_after_a_failure(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from odoo_ci import runner as runner_mod
    from odoo_ci.runner import Runner
    from odoo_ci.store import Store

    repo = repo_with_config(tmp_path)
    head = git(repo, "rev-parse", "HEAD")
    calls = []
    verdict = {"test_id": "precommit", "module": None, "klass": None, "method": None, "status": "error",
               "message": f"pre-commit run --all-files failed on {head[:12]}: psxrunbot's precommit build fails",
               "log_tail": "x"}
    monkeypatch.setattr(runner_mod, "run_precommit", lambda *a, **kw: calls.append(a) or verdict)
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(repo, "r", "18.0")
    runner = Runner(SimpleNamespace(data_dir=tmp_path / "data"), store, None, None, None)
    first, second = store.create_run(pid, "fast", {}), store.create_run(pid, "fast", {})
    for run_id in (first, second):
        runner._precommit(run_id, store.get_run(run_id), repo, head, tmp_path / "rd", threading.Event())
    assert len(calls) == 1 and [r["test_id"] for r in store.results(second)] == ["precommit"]

    (repo / "m" / "dirty.py").write_text("")
    rerun = store.create_run(pid, "failed", {"from_run": second})
    runner._precommit(rerun, store.get_run(rerun), repo, head, tmp_path / "rd", threading.Event())
    [again] = store.results(rerun)
    assert "uncommitted changes are not checked" in store.result(again["id"])["message"]
    clean = store.create_run(pid, "failed", {"from_run": store.create_run(pid, "fast", {})})
    runner._precommit(clean, store.get_run(clean), repo, head, tmp_path / "rd", threading.Event())
    assert store.results(clean) == []  # its source did not fail pre-commit


def test_a_reused_run_does_not_copy_the_precommit_result(tmp_path):
    from odoo_ci.store import Store

    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path, "p", "18.0")
    source, run = store.create_run(pid, "fast", {}), store.create_run(pid, "fast", {})
    for test_id in ("precommit", "odoo.addons.m.tests.t.C.test_a"):
        store.add_result(source, {"test_id": test_id, "module": None, "klass": None, "method": None,
                                  "status": "error", "message": "x"})
    assert store.copy_results(source, run, skip=("precommit",)) == 1
