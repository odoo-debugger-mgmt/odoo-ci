import json
import time
from types import SimpleNamespace

import pytest
import typer
from typer.testing import CliRunner

from odoo_ci import cli, ui
from odoo_ci import config as config_mod
from odoo_ci.client import DaemonError, WaitTimeout
from odoo_ci.follow import Detached
from odoo_ci.doctor import Check
from tests.helpers import git, make_repo
from tests.test_discovery import enterprise_repo, fake_python, odoo_repo, themes_repo

runner = CliRunner()


class FakeClient:
    def __init__(self, responses=None, final=None, wait_error=None):
        self.responses = responses or {}
        self.final = final
        self.wait_error = wait_error
        self.calls = []
        self.cfg = SimpleNamespace(fetch_parallel=3)

    def call(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        response = self.responses.get((method, path))
        if isinstance(response, Exception):
            raise response
        if response is None and method == "GET" and path.endswith("/results"):
            return {"results": []}
        return response

    def healthy(self):
        return True

    def stale_daemon(self):
        return False

    def wait_gone(self, pid, timeout=60):
        self.calls.append(("wait_gone", pid, {}))
        return True

    def wait_started(self, old_pid, timeout=30):
        self.calls.append(("wait_started", old_pid, {}))
        return 9

    def wait(self, run_id, timeout, on_change=None):
        if self.wait_error:
            raise self.wait_error
        return self.final

    def wait_fetch(self, job_id, on_change=None, interval=1.0):
        if self.wait_error:
            raise self.wait_error
        if on_change:
            on_change(self.final)
        return self.final


def run_obj(status="passed", **extra):
    run = {"id": 7, "status": status, "mode": "changed", "phase": None, "project_name": "psae-acme",
           "version": "18.0", "counts": {"pass": 3}, "warnings": [], "error": None}
    run.update(extra)
    return run


def results_call(fake) -> dict:
    """The kwargs of the last results request (views may fetch the run after it)."""
    return [kwargs for _, path, kwargs in fake.calls if path.endswith("/results")][-1]


@pytest.fixture
def fake(monkeypatch):
    client = FakeClient({("POST", "/runs"): {"run_id": 7}})
    monkeypatch.setattr(cli, "_client", lambda: client)
    return client


def test_run_defaults_to_fast_mode_and_returns_the_run_id(fake, tmp_path):
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"run_id": 7}
    _, _, kwargs = fake.calls[0]
    assert kwargs["json"] == {"repo": str(tmp_path.resolve()), "mode": "fast", "modules": [],
                              "tags": None, "from_run": None, "committed": False, "reuse": True}
    assert runner.invoke(cli.app, ["run", "--fast", "--full"]).exit_code == 2  # still one mode only


def test_run_rejects_two_modes(fake):
    result = runner.invoke(cli.app, ["run", "--full", "--tags", "x"])
    assert result.exit_code == 2 and "only one of" in result.output


@pytest.mark.parametrize("status,code", [("passed", 0), ("failed", 1), ("error", 2), ("cancelled", 2)])
def test_run_wait_exit_code_follows_the_run(fake, status, code):
    fake.final = run_obj(status)
    result = runner.invoke(cli.app, ["run", "--full", "--wait", "--json"])
    assert result.exit_code == code
    assert json.loads(result.stdout)["status"] == status
    assert fake.calls[0][2]["json"]["mode"] == "full"


def test_wait_timeout_exits_3(fake):
    fake.wait_error = WaitTimeout(run_obj("running", phase="tests"))
    result = runner.invoke(cli.app, ["run", "--module", "a", "-m", "b", "--wait", "--json"])
    assert result.exit_code == 3 and json.loads(result.stdout)["status"] == "running"
    assert fake.calls[0][2]["json"]["modules"] == ["a", "b"]


def test_failed_reruns_the_latest_finished_run(fake, tmp_path):
    fake.responses[("GET", "/runs")] = {"runs": [{"id": 9, "status": "running"},
                                                 {"id": 8, "status": "failed"}]}
    result = runner.invoke(cli.app, ["run", "--failed", "--repo", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    body = fake.calls[-1][2]["json"]
    assert body["mode"] == "failed" and body["from_run"] == 8


def test_failed_without_history_is_an_error(fake, tmp_path):
    fake.responses[("GET", "/runs")] = {"runs": []}
    result = runner.invoke(cli.app, ["run", "--failed", "--repo", str(tmp_path)])
    assert result.exit_code == 2 and "no finished run" in result.output


def test_failures_lists_fail_and_error_results(fake):
    fake.responses[("GET", "/runs/8/results")] = {"results": [
        {"id": 1, "status": "fail", "module": "m", "klass": "C", "method": "test_x",
         "test_id": "x", "duration": 1.0, "message": "boom\nmore"}]}
    result = runner.invoke(cli.app, ["failures", "8"])
    assert result.exit_code == 0
    assert "m:C.test_x" in result.stdout and "boom" in result.stdout and "more" not in result.stdout
    assert results_call(fake)["params"] == {"status": "fail,error"}


def test_failure_shows_traceback_and_log(fake):
    fake.responses[("GET", "/results/1")] = {
        "id": 1, "run_id": 8, "status": "fail", "test_id": "x", "module": "m", "klass": "C",
        "method": "test_x", "message": "boom", "traceback": "Traceback: boom", "log_tail": "LOG LINE",
        "logfile": "/w.log", "screenshots": ["/s.png"], "duration": 1.0}
    result = runner.invoke(cli.app, ["failure", "1"])
    assert result.exit_code == 0
    for text in ("Traceback: boom", "LOG LINE", "/w.log", "/s.png"):
        assert text in result.stdout


def test_daemon_errors_are_reported_cleanly(fake):
    fake.responses[("POST", "/runs")] = DaemonError("Odoo 15.0 is not configured")
    result = runner.invoke(cli.app, ["run"])
    assert result.exit_code == 2 and "odoo-ci: Odoo 15.0 is not configured" in result.output


def layout_home(tmp_path, version="18.0", venv=True, enterprise=True, themes=True):
    """~/odoo/<v>/{odoo,enterprise,design-themes,venv}; odoo has a fork as origin and the official `odoo`."""
    root = tmp_path / "home" / "odoo"
    base = root / version
    odoo = odoo_repo(base / "odoo", version, remote="git@github.com:fork/odoo.git")
    git(odoo, "remote", "add", "odoo", "https://github.com/odoo/odoo.git")
    git(odoo, "update-ref", f"refs/remotes/odoo/{version}", "HEAD")
    if enterprise:
        enterprise_repo(base / "enterprise", version)
    if themes:
        themes_repo(base / "design-themes", version)
    if venv:
        fake_python(base / "venv")
    return root


def odools_for(tmp_path, root, version="18.0"):
    odools = tmp_path / "odools.toml"
    odools.write_text(f'[[config]]\nname = "{version}"\nodoo_path = "{root / version / "odoo"}"\n'
                      f'addons_paths = ["{root / version / "enterprise"}"]\n'
                      f'python_path = "{root / version / "venv" / "bin" / "python"}"\n')
    return odools


@pytest.fixture
def target(monkeypatch, tmp_path):
    path = tmp_path / "cfg" / "config.toml"
    monkeypatch.setattr(config_mod, "CONFIG_PATH", path)
    monkeypatch.setattr(cli, "ODOOLS", tmp_path / "no-odools.toml")
    monkeypatch.setattr(cli, "check_version", lambda vc: [])  # no real venv, no network in these tests
    monkeypatch.setattr(cli, "check_remotes", lambda cfg, **kw: [])
    return path


def test_config_init_finds_the_odoo_layout_and_writes_the_real_remote(target, tmp_path):
    root = layout_home(tmp_path)
    result = runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    assert result.exit_code == 0, result.output
    cfg = config_mod.load_config(target)
    assert cfg.versions["18.0"].sources["odoo"].branch == "odoo/18.0"
    assert cfg.versions["18.0"].sources["enterprise"].branch == "origin/18.0"
    assert set(cfg.versions["18.0"].sources) == {"odoo", "enterprise"}
    assert cfg.versions["18.0"].venv == root / "18.0" / "venv"
    assert f"{ui.OK} 18.0  odoo {root / '18.0' / 'odoo'} (odoo/18.0)" in result.output
    assert "design-themes 18.0 found at" in result.output and "not added" in result.output
    assert "next: odoo-ci doctor" in result.output


def test_config_init_without_a_venv_writes_nothing_for_it_and_prints_the_commands(target, tmp_path):
    root = layout_home(tmp_path, venv=False)
    result = runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    assert result.exit_code == 2 and not target.exists()
    assert "uv venv --python 3.12" in result.output
    assert "found no odoo checkout with a working venv" in result.output and "--root" in result.output


def test_config_init_appends_only_new_versions(target, tmp_path):
    root = layout_home(tmp_path)
    first = runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    assert first.exit_code == 0, first.output
    written = target.read_text()
    again = runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    assert again.exit_code == 0 and "already has every version found" in again.output
    assert target.read_text() == written

    odoo17 = odoo_repo(root / "17.0" / "odoo", "17.0")
    enterprise_repo(root / "17.0" / "enterprise", "17.0")
    fake_python(root / "17.0" / "venv")
    more = runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    assert f"{target}: added 17.0" in more.output, more.output
    assert target.read_text().startswith(written)
    assert set(config_mod.load_config(target).versions) == {"17.0", "18.0"}
    assert config_mod.load_config(target).versions["17.0"].sources["odoo"].path == odoo17

    forced = runner.invoke(cli.app, ["config", "init", "--root", str(root), "--force"])
    assert forced.exit_code == 0 and "wrote" in forced.output


def test_config_init_from_odools_uses_its_profiles(target, tmp_path):
    root = layout_home(tmp_path)
    odools = odools_for(tmp_path, root)
    result = runner.invoke(cli.app, ["config", "init", "--from", str(odools)])
    assert result.exit_code == 0, result.output
    assert '[versions."18.0"]' in target.read_text() and "next: odoo-ci doctor" in result.output
    assert config_mod.load_config(target).versions["18.0"].venv == root / "18.0" / "venv"

    missing = runner.invoke(cli.app, ["config", "init", "--from", str(tmp_path / "nope.toml")])
    assert missing.exit_code == 2 and "not found" in missing.output


@pytest.mark.parametrize("content", ["[[config\n", None])
def test_config_init_from_an_unreadable_or_malformed_odools_fails_cleanly(target, tmp_path, content):
    odools = tmp_path / "odools.toml"
    if content is None:
        odools.mkdir()  # reading a directory raises OSError
    else:
        odools.write_text(content)
    result = runner.invoke(cli.app, ["config", "init", "--from", str(odools)])
    assert result.exit_code == 2 and "odoo-ci:" in result.output and "--from" in result.output
    assert "Traceback" not in result.output and not target.exists()


def test_config_init_over_a_broken_config_says_how_to_recover(target, tmp_path):
    target.parent.mkdir()
    target.write_text("[general\n")
    root = layout_home(tmp_path)
    result = runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    assert result.exit_code == 2 and "--force" in result.output and "Traceback" not in result.output


def test_config_init_walks_the_folders_when_odools_has_no_version_profile(target, tmp_path, monkeypatch):
    root = layout_home(tmp_path)
    odools = tmp_path / "odools.toml"
    odools.write_text('[[config]]\nname = "main"\nodoo_path = "/o"\npython_path = "/v/bin/python"\n')
    monkeypatch.setattr(cli, "ODOOLS", odools)
    monkeypatch.setattr(cli.layout, "DEFAULT_ROOTS", (root,))
    result = runner.invoke(cli.app, ["config", "init"])
    assert result.exit_code == 0, result.output
    assert set(config_mod.load_config(target).versions) == {"18.0"}


def test_config_init_ends_with_doctors_checks_of_the_versions_it_found(target, monkeypatch, tmp_path):
    root = layout_home(tmp_path)
    seen, remotes = [], []
    monkeypatch.setattr(cli, "check_version", lambda vc: seen.append(vc.version) or [Check("18.0 odoo", "ok", "x")])
    monkeypatch.setattr(cli, "check_remotes",
                        lambda cfg, **kw: remotes.append(set(cfg.versions)) or [Check("18.0 odoo remote", "fail", "y", "z")])
    result = runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    assert result.exit_code == 0, result.output  # a failing check is the to-do list, not an error
    assert seen == ["18.0"] and remotes == [{"18.0"}] and "18.0 odoo remote" in result.output
    assert result.output.rstrip().endswith("next: odoo-ci doctor --repo <a client repo>")


def test_config_init_checks_the_versions_the_config_already_had(target, monkeypatch, tmp_path):
    root = layout_home(tmp_path)
    runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    seen = []
    monkeypatch.setattr(cli, "check_version", lambda vc: seen.append(vc.version) or [])
    again = runner.invoke(cli.app, ["config", "init", "--root", str(root), "--json"])
    assert again.exit_code == 0 and seen == ["18.0"]
    data = json.loads(again.stdout)
    assert data["action"] == "unchanged" and data["written"] == []


def test_config_init_json_says_what_was_found_and_written(target, monkeypatch, tmp_path):
    root = layout_home(tmp_path)
    monkeypatch.setattr(cli, "check_remotes", lambda cfg, **kw: [Check("18.0 odoo remote", "ok", "y")])
    result = runner.invoke(cli.app, ["config", "init", "--root", str(root), "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["config"] == str(target) and data["action"] == "wrote" and data["written"] == ["18.0"]
    v = data["versions"]["18.0"]
    assert v["written"] is True and v["venv"] == str(root / "18.0" / "venv")
    assert v["sources"]["odoo"] == {"path": str(root / "18.0" / "odoo"), "branch": "odoo/18.0",
                                    "official": True, "fetched": True}
    assert v["sources"]["enterprise"]["branch"] == "origin/18.0"
    assert v["design_themes"]["path"] == str(root / "18.0" / "design-themes")
    assert all(set(n) == {"text", "warn"} for n in v["notes"])
    assert data["skipped"] == []
    assert {c["name"] for c in data["checks"]} >= {"config", "18.0 odoo remote"}
    assert set(data["checks"][0]) == {"name", "status", "detail", "fix"}


def test_config_init_json_prints_only_json_and_reports_added(target, tmp_path):
    root = layout_home(tmp_path)
    runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    odoo_repo(root / "17.0" / "odoo", "17.0")
    enterprise_repo(root / "17.0" / "enterprise", "17.0")
    fake_python(root / "17.0" / "venv")
    result = runner.invoke(cli.app, ["config", "init", "--root", str(root), "--json"])
    data = json.loads(result.stdout)  # nothing else on stdout
    assert data["action"] == "added" and data["written"] == ["17.0"]
    assert data["versions"]["18.0"]["written"] is False and data["versions"]["17.0"]["written"] is True


def test_config_init_json_with_nothing_to_write_still_fails(target, tmp_path):
    root = layout_home(tmp_path, venv=False)
    result = runner.invoke(cli.app, ["config", "init", "--root", str(root), "--json"])
    assert result.exit_code == 2 and not target.exists()
    data = json.loads(result.stdout)
    assert data["action"] == "none" and data["written"] == [] and data["checks"] == []
    assert any("uv venv" in n["text"] for n in data["versions"]["18.0"]["notes"])


def test_config_init_refuses_from_and_root_together(target, tmp_path):
    root = layout_home(tmp_path)
    result = runner.invoke(cli.app, ["config", "init", "--from", str(odools_for(tmp_path, root)),
                                     "--root", str(root)])
    assert result.exit_code == 2 and not target.exists()
    assert "odoo-ci: pass --from or --root, not both" in result.output
    assert "--from imports odools profiles; --root walks folders" in result.output


SELECTION = {"specs": ["/psae_a", "/sale:TestSale"],
             "reasons": {"/psae_a": ["changed in this branch"],
                         "/sale:TestSale": ["uses sale.order, changed in psae_a/models/sale.py: class SaleOrder"]},
             "selected_classes": 2, "total_classes": 40, "coverage": 0.05}


def test_explain_prints_each_spec_with_its_reasons(monkeypatch):
    run = run_obj(mode="fast", selection=SELECTION, tags_spec="/psae_a,/sale:TestSale")
    monkeypatch.setattr(cli, "_client", lambda: FakeClient({("GET", "/runs/7"): run}))

    result = runner.invoke(cli.app, ["explain", "7"])

    assert result.exit_code == 0, result.output
    assert "2 of 40 test classes (5%)" in result.output
    assert "sale.order" in result.output and "psae_a/models/sale.py: class SaleOrder" in result.output
    every = runner.invoke(cli.app, ["explain", "7", "--all"])
    assert "/sale:TestSale" in every.output and "uses sale.order" in every.output
    as_json = json.loads(runner.invoke(cli.app, ["explain", "7", "--json"]).stdout)
    assert as_json == {"run_id": 7, "mode": "fast", "tags_spec": "/psae_a,/sale:TestSale",
                       "selection": SELECTION}


def test_explain_on_a_run_without_selection(monkeypatch):
    run = run_obj(mode="full", selection=None, tags_spec="/a,/b")
    monkeypatch.setattr(cli, "_client", lambda: FakeClient({("GET", "/runs/7"): run}))
    result = runner.invoke(cli.app, ["explain", "7"])
    assert result.exit_code == 0 and "full run" in result.output and "/a,/b" in result.output


def test_baseline_run_and_status(monkeypatch, tmp_path):
    status = {"project": "psae-acme", "base_ref": "origin/staging", "base_sha": "a" * 40,
              "snapshot": {"odoo": "abc"}, "baseline": run_obj(id=3, mode="baseline", status="failed",
                                                               counts={"pass": 5, "fail": 2}),
              "pending": None}
    client = FakeClient({("POST", "/runs"): {"run_id": 9}, ("GET", "/baseline"): status})
    monkeypatch.setattr(cli, "_client", lambda: client)

    result = runner.invoke(cli.app, ["baseline", "run", "--repo", str(tmp_path), "--json"])
    assert json.loads(result.stdout) == {"run_id": 9}  # an older daemon: no kept
    assert posted(client)[0]["mode"] == "baseline"  # after GET /baseline: nothing runs, nothing to ask

    result = runner.invoke(cli.app, ["baseline", "status", "--repo", str(tmp_path)])
    assert result.exit_code == 0
    assert "baseline: run 3 failed, 2 failing tests" in result.output


def test_failures_can_be_filtered_by_label_and_show_it(fake):
    fake.responses[("GET", "/runs/8/results")] = {"results": [
        {"id": 1, "status": "fail", "module": "m", "klass": "C", "method": "test_x", "test_id": "x",
         "duration": 1.0, "message": "boom", "label": "new"}]}
    result = runner.invoke(cli.app, ["failures", "8", "--label", "new"])
    assert result.exit_code == 0 and "yours (new) 1" in result.stdout
    assert results_call(fake)["params"] == {"status": "fail,error", "label": "new"}
    result = runner.invoke(cli.app, ["failures", "8", "--label", "mine"])
    assert result.exit_code == 2 and "new, changed, flaky, baseline or unlabelled" in result.output
    result = runner.invoke(cli.app, ["failures", "8", "--label", "changed"])
    assert result.exit_code == 0 and results_call(fake)["params"] == {"status": "fail,error", "label": "changed"}


def test_status_shows_the_run_summary_with_its_failures(fake):
    fake.responses[("GET", "/runs/7")] = run_obj(status="failed", counts={"pass": 3, "fail": 3},
                                                 labels={"new": 1, "baseline": 2})
    fake.responses[("GET", "/runs/7/results")] = {"results": [
        {"id": 5, "run_id": 7, "test_id": "x", "module": "m", "klass": "C", "method": "test_x",
         "status": "fail", "duration": 1.0, "message": "boom", "label": "new"}]}
    result = runner.invoke(cli.app, ["status", "7"])
    assert result.exit_code == 0, result.output
    assert "yours (new) 1" in result.output and "m:C.test_x" in result.output
    assert "not yours (baseline: also failing on the base branch) 2" in result.output
    assert "next: odoo-ci failure 5, fix, then odoo-ci rerun-failed 7" in result.output
    assert fake.calls[-1][2]["params"] == {"status": "fail,error"}


def test_run_failed_takes_the_latest_run_of_the_working_tree_not_a_base_branch_run(fake, tmp_path):
    fake.responses[("GET", "/runs")] = {"runs": [
        {"id": 9, "status": "failed", "mode": "basecheck"},
        {"id": 8, "status": "failed", "mode": "baseline"},
        {"id": 7, "status": "failed", "mode": "fast"}]}
    result = runner.invoke(cli.app, ["run", "--failed", "--repo", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    assert fake.calls[-1][2]["json"]["from_run"] == 7


def test_run_committed_sends_the_flag(fake, tmp_path):
    result = runner.invoke(cli.app, ["run", "--committed", "--repo", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    assert fake.calls[-1][2]["json"]["committed"] is True


def test_run_failed_keeps_the_source_runs_committed_flag(fake, tmp_path):
    fake.responses[("GET", "/runs")] = {"runs": [
        {"id": 7, "status": "failed", "mode": "fast", "args": {"committed": True}}]}
    result = runner.invoke(cli.app, ["run", "--failed", "--repo", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    assert fake.calls[-1][2]["json"]["committed"] is True


def test_explain_lists_changes_that_select_nothing(monkeypatch):
    selection = {**SELECTION, "additive": {"res.partner": ["psae_a/models/p.py: own field x in Partner"]}}
    run = run_obj(mode="fast", selection=selection, tags_spec="/psae_a")
    monkeypatch.setattr(cli, "_client", lambda: FakeClient({("GET", "/runs/7"): run}))
    result = runner.invoke(cli.app, ["explain", "7"])
    assert result.exit_code == 0, result.output
    assert "not selected" in result.output and "own field x in Partner" in result.output


def test_run_in_a_pipe_queues_and_returns(fake, tmp_path):
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path)])
    assert result.exit_code == 0
    assert "run 7 queued · follow it: odoo-ci watch 7" in result.output


@pytest.fixture
def terminal(monkeypatch):
    """stdout is a terminal; `follow` is replaced: it records the run id and returns `final`."""
    monkeypatch.setattr(cli.ui, "interactive", lambda: True)
    state = SimpleNamespace(followed=[], final=run_obj(status="failed", counts={"fail": 1},
                                                       labels={"baseline": 1}))

    def fake_follow(client, run_id, con):
        state.followed.append(run_id)
        if isinstance(state.final, Exception):
            raise state.final
        return state.final

    monkeypatch.setattr(cli, "follow", fake_follow)
    return state


@pytest.mark.parametrize("status,code", [("passed", 0), ("failed", 1), ("error", 2)])
def test_run_follows_the_run_in_a_terminal(fake, terminal, tmp_path, status, code):
    terminal.final = run_obj(status=status)
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path)])
    assert terminal.followed == [7] and result.exit_code == code, result.output
    assert f"run 7 {status}" in result.output


def test_detach_returns_at_once_and_ctrl_c_says_how_to_come_back(fake, terminal, tmp_path):
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path), "--detach"])
    assert terminal.followed == [] and result.exit_code == 0 and "odoo-ci watch 7" in result.output
    terminal.final = Detached(7)
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path)])
    assert result.exit_code == 130
    assert "detached: run 7 keeps going" in result.output and "odoo-ci cancel 7" in result.output


def test_json_never_follows(fake, terminal, tmp_path):
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path), "--json"])
    assert terminal.followed == [] and json.loads(result.stdout) == {"run_id": 7}


def test_watch_follows_any_run(fake, terminal):
    result = runner.invoke(cli.app, ["watch", "7"])
    assert terminal.followed == [7] and result.exit_code == 1
    assert "nothing of yours failed" in result.output


def test_status_lists_this_repos_runs_as_a_table(fake, tmp_path):
    fake.responses[("GET", "/runs")] = {"runs": [run_obj(id=8, status="running", phase="tests"), run_obj()]}
    result = runner.invoke(cli.app, ["status", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "psae-acme (18.0)" in result.output and "tests · 3 passed" in result.output


def test_failures_all_lists_baseline_failures_one_by_one(fake):
    fake.responses[("GET", "/runs/8/results")] = {"results": [
        {"id": 1, "status": "fail", "module": "m", "klass": "C", "method": "test_x", "test_id": "x",
         "duration": 1.0, "message": "boom", "label": "baseline"}]}
    collapsed = runner.invoke(cli.app, ["failures", "8"])
    assert "m:C.test_x" not in collapsed.output and "--label baseline" in collapsed.output
    assert "m:C.test_x" in runner.invoke(cli.app, ["failures", "8", "--all"]).output


def test_errors_say_what_to_do(fake):
    fake.responses[("POST", "/runs")] = DaemonError("Odoo 15.0 is not configured",
                                                    hint='add [versions."15.0"] to your config')
    result = runner.invoke(cli.app, ["run"])
    assert result.exit_code == 2
    assert "odoo-ci: Odoo 15.0 is not configured" in result.output
    assert '  fix: add [versions."15.0"] to your config' in result.output


def test_failed_without_history_says_how_to_start(fake, tmp_path):
    fake.responses[("GET", "/runs")] = {"runs": []}
    result = runner.invoke(cli.app, ["run", "--failed", "--repo", str(tmp_path)])
    assert result.exit_code == 2 and "fix: start one with `odoo-ci run`" in result.output


def test_a_daemon_older_than_the_code_is_reported(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(fake, "stale_daemon", lambda: True, raising=False)
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path), "--json"])
    assert result.exit_code == 0
    assert "the daemon runs older odoo-ci code" in result.output and "odoo-ci daemon stop" in result.output


def command_paths():
    root = typer.main.get_command(cli.app)
    for name, command in root.commands.items():
        subcommands = getattr(command, "commands", None)
        if subcommands:
            for sub in subcommands:
                yield [name, sub]
        else:
            yield [name]


def test_every_command_has_short_help_and_examples():
    top = runner.invoke(cli.app, ["-h"])
    assert top.exit_code == 0 and "daily loop" in top.output and "--install-completion" in top.output
    for path in command_paths():
        result = runner.invoke(cli.app, [*path, "-h"])
        assert result.exit_code == 0, path
        assert "Examples" in result.output and f"odoo-ci {' '.join(path)}" in result.output, path
        assert set(cli.EXAMPLES) >= {" ".join(path)}


def test_completion_offers_this_repos_run_ids_and_labels(monkeypatch):
    client = FakeClient({("GET", "/runs"): {"runs": [{"id": 42}, {"id": 41}, {"id": 7}]}})
    monkeypatch.setattr(cli, "_client", lambda: client)
    assert cli._complete_run_ids("4") == ["42", "41"]
    monkeypatch.setattr(client, "healthy", lambda: False)
    assert cli._complete_run_ids("") == []
    assert cli._complete_labels("b") == ["baseline"]


def test_failures_of_a_baseline_run_are_failing_on_the_base_branch(fake):
    fake.responses[("GET", "/runs/18")] = run_obj(id=18, mode="baseline", status="failed")
    fake.responses[("GET", "/runs/18/results")] = {"results": [
        {"id": 1, "run_id": 18, "status": "fail", "module": "m", "klass": "C", "method": "test_x",
         "test_id": "x", "duration": 1.0, "message": "boom", "label": None}]}
    result = runner.invoke(cli.app, ["failures", "18"])
    assert "failing on the base branch 1" in result.output and "labelled" not in result.output
    assert json.loads(runner.invoke(cli.app, ["failures", "18", "--json"]).stdout)["results"][0]["id"] == 1


CHECKS = [Check("config", "ok", "/c.toml (versions: 18.0)"),
          Check("postgres", "fail", "cannot connect", "start PostgreSQL")]


def test_doctor_prints_each_check_with_its_fix_and_exits_1_on_a_problem(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "run_checks", lambda path, repo, **kw: seen.append(repo) or CHECKS)
    result = runner.invoke(cli.app, ["doctor", "--repo", str(tmp_path)])
    assert result.exit_code == 1 and seen == [tmp_path]
    assert "✗ postgres" in result.output and "fix: start PostgreSQL" in result.output
    assert result.output.rstrip().endswith("next: start PostgreSQL")
    data = json.loads(runner.invoke(cli.app, ["doctor", "--json"]).stdout)
    assert data == {"ok": False, "checks": [
        {"name": "config", "status": "ok", "detail": "/c.toml (versions: 18.0)", "fix": None},
        {"name": "postgres", "status": "fail", "detail": "cannot connect", "fix": "start PostgreSQL"}],
        "next": "start PostgreSQL"}


def test_doctor_skips_the_repo_outside_a_git_repo(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "run_checks", lambda path, repo, **kw: seen.append(repo) or CHECKS[:1])
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(cli.app, ["doctor"])
    assert result.exit_code == 0 and seen == [None] and "all good" in result.output


def test_doctor_in_a_git_repo_that_is_not_a_client_repo_passes(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "run_checks", lambda path, repo, **kw: seen.append(kw) or CHECKS[:1])
    monkeypatch.chdir(make_repo(tmp_path / "plain", {"README": "x"}))
    result = runner.invoke(cli.app, ["doctor"])
    assert result.exit_code == 0 and seen == [{"explicit": False}]
    assert result.output.rstrip().endswith("next: check a client repo: odoo-ci doctor --repo PATH")
    runner.invoke(cli.app, ["doctor", "--repo", str(tmp_path)])
    assert seen[-1] == {"explicit": True}


def test_status_lists_the_new_warnings_runbot_would_turn_yellow_on(fake):
    fake.responses[("GET", "/runs/7")] = run_obj(counts={"pass": 3, "warn": 2},
                                                 log_warnings={"new": 1, "baseline": 1})
    fake.responses[("GET", "/runs/7/results")] = {"results": [
        {"id": 9, "run_id": 7, "test_id": "log:odoo.fields", "module": None, "klass": None, "method": None,
         "status": "warn", "duration": None, "message": "Field x.y: unknown parameter 'tracking'",
         "label": "new", "level": "WARNING", "occurrences": 3}]}

    result = runner.invoke(cli.app, ["status", "7"])

    assert result.exit_code == 0, result.output
    assert "runbot: yellow, 1 new warning (yours)" in result.output
    assert "unknown parameter 'tracking' (logged 3 times)" in result.output
    assert results_call(fake)["params"] == {"status": "warn", "label": "new"}


def test_failure_in_a_yellow_run_says_runbot_would_only_show_the_traceback_as_yellow(fake):
    fake.responses[("GET", "/results/1")] = {
        "id": 1, "run_id": 7, "test_id": "stderr", "module": None, "klass": None, "method": None,
        "status": "error", "duration": None, "message": "RuntimeError: boom", "label": "new",
        "level": None, "traceback": "Traceback (most recent call last):\nRuntimeError: boom"}
    fake.responses[("GET", "/runs/7")] = run_obj(status="failed", counts={"error": 1, "warn": 1})

    result = runner.invoke(cli.app, ["failure", "1"])

    assert result.exit_code == 0, result.output
    assert "there it shows only as yellow" in result.output


def test_failure_in_a_red_run_does_not_say_runbot_would_show_the_traceback_as_yellow(fake):
    printed = {"id": 1, "run_id": 7, "test_id": "stderr", "module": None, "klass": None, "method": None,
               "status": "error", "duration": None, "message": "RuntimeError: boom", "label": "new",
               "level": None, "traceback": "Traceback (most recent call last):\nRuntimeError: boom"}
    fake.responses[("GET", "/results/1")] = printed
    fake.responses[("GET", "/runs/7")] = run_obj(status="failed", counts={"fail": 1, "error": 1, "warn": 1})
    fake.responses[("GET", "/runs/7/results")] = {"results": [printed, {
        "id": 2, "run_id": 7, "test_id": "t", "module": "m", "klass": "C", "method": "test_x",
        "status": "fail", "duration": 1.0, "message": "AssertionError", "label": "new", "level": None}]}

    result = runner.invoke(cli.app, ["failure", "1"])

    assert result.exit_code == 0, result.output
    assert "shows only as yellow" not in result.output


def test_hook_install_and_uninstall(tmp_path):
    repo = make_repo(tmp_path / "psae-x", {"README.md": "x\n"}, branch="18.0-x")

    installed = runner.invoke(cli.app, ["hook", "install", "--repo", str(repo)])
    assert installed.exit_code == 0, installed.output
    assert "pre-push" in installed.stdout and (repo / ".git/hooks/pre-push").exists()

    (repo / ".git/hooks/pre-push").write_text("#!/bin/sh\necho mine\n")
    refused = runner.invoke(cli.app, ["hook", "install", "--repo", str(repo)])
    assert refused.exit_code == 2 and "--force" in refused.output

    assert runner.invoke(cli.app, ["hook", "uninstall", "--repo", str(repo)]).exit_code == 0
    assert (repo / ".git/hooks/pre-push").exists()  # not ours: kept


def hook_cfg(tmp_path, **overrides):
    from odoo_ci.config import SourceRepo, VersionConfig
    from tests.helpers import make_config
    return make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", tmp_path / "odoo", "origin/18.0")})}, **overrides)


def hook_repo(tmp_path, settings=None):
    from tests.helpers import add_origin
    repo = make_repo(tmp_path / "psae-x", {"README.md": "x\n", **({".odoo-ci.toml": settings} if settings else {})},
                     branch="18.0-x")
    add_origin(repo, tmp_path / "psae-x-origin.git", ["staging"])
    head = __import__("odoo_ci.gitutil", fromlist=["rev_parse"]).rev_parse(repo, "HEAD")
    return repo, f"refs/heads/18.0-x {head} refs/heads/18.0-x {'0' * 40}\n"


def test_hook_run_blocks_or_warns_on_new_failures(fake, tmp_path):
    repo, refs = hook_repo(tmp_path)
    fake.responses[("GET", "/runs/7")] = run_obj("failed", labels={"new": 1}, counts={"fail": 1})
    fake.final = fake.responses[("GET", "/runs/7")]
    fake.cfg = hook_cfg(tmp_path, hook="block", hook_timeout=5)

    blocked = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo), "--json"], input=refs)
    assert blocked.exit_code == 1, blocked.output
    assert json.loads(blocked.stdout)["decision"] == "block"
    _, _, kwargs = [c for c in fake.calls if c[:2] == ("POST", "/runs")][0]
    assert kwargs["json"]["mode"] == "fast" and kwargs["json"]["committed"] is True

    fake.cfg = hook_cfg(tmp_path, hook="warn", hook_timeout=5)
    warned = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo), "--json"], input=refs)
    assert warned.exit_code == 0 and json.loads(warned.stdout)["decision"] == "warn"


def test_hook_setting_repo_overrides_config(fake, tmp_path):
    repo, refs = hook_repo(tmp_path, settings='hook = "block"\n')
    fake.final = run_obj("failed", labels={"new": 1}, counts={"fail": 1})
    fake.responses[("GET", "/runs/7")] = fake.final
    fake.cfg = hook_cfg(tmp_path, hook="warn", hook_timeout=5)

    assert runner.invoke(cli.app, ["hook", "run", "--repo", str(repo)], input=refs).exit_code == 1


def test_hook_run_skips_deletions(fake, tmp_path):
    repo, _ = hook_repo(tmp_path)
    result = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo), "--json"],
                           input=f"refs/heads/x {'0' * 40} refs/heads/x {'b' * 40}\n")
    assert result.exit_code == 0 and json.loads(result.stdout)["decision"] == "skip"
    assert not [c for c in fake.calls if c[0] == "POST"]


def test_hook_run_never_blocks_when_odoo_ci_cannot_run(fake, tmp_path):
    repo, refs = hook_repo(tmp_path)
    fake.responses[("POST", "/runs")] = DaemonError("daemon did not start")
    fake.cfg = hook_cfg(tmp_path, hook="block", hook_timeout=5)

    result = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo)], input=refs)

    assert result.exit_code == 0 and "daemon did not start" in result.output


def test_dashboard_prints_its_url(fake, monkeypatch):
    opened = []
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    fake.cfg = SimpleNamespace(daemon_port=8975)
    fake.responses[("GET", "/health")] = {"ok": True}

    result = runner.invoke(cli.app, ["dashboard", "--no-open"])
    assert result.exit_code == 0 and "http://127.0.0.1:8975/" in result.stdout and opened == []
    runner.invoke(cli.app, ["dashboard"])
    assert opened == ["http://127.0.0.1:8975/"]


def test_hook_run_does_not_block_a_push_of_another_branch(fake, tmp_path):
    repo, _ = hook_repo(tmp_path)
    fake.final = run_obj("failed", labels={"new": 1}, counts={"fail": 1})
    fake.responses[("GET", "/runs/7")] = fake.final
    fake.cfg = hook_cfg(tmp_path, hook="block", hook_timeout=5)

    result = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo), "--json"],
                           input=f"refs/heads/other {'c' * 40} refs/heads/other {'0' * 40}\n")

    assert result.exit_code == 0 and json.loads(result.stdout)["decision"] == "warn"


def test_hook_run_warns_when_labels_are_still_pending(fake, tmp_path, monkeypatch):
    repo, refs = hook_repo(tmp_path)
    fake.final = run_obj("failed", mode="fast", labels={"unlabelled": 1}, counts={"fail": 1})
    fake.responses[("GET", "/runs/7")] = fake.final
    fake.cfg = hook_cfg(tmp_path, hook="block", hook_timeout=0)

    result = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo), "--json"], input=refs)

    assert result.exit_code == 0
    assert json.loads(result.stdout)["decision"] == "warn" and "label" in json.loads(result.stdout)["reason"]


def test_hook_run_never_fails_after_the_run(fake, tmp_path):
    repo, refs = hook_repo(tmp_path)
    fake.final = run_obj("failed", labels={"baseline": 1}, counts={"fail": 1})
    fake.responses[("GET", "/runs/7")] = fake.final
    fake.responses[("GET", "/runs/7/results")] = DaemonError("daemon went away")
    fake.cfg = hook_cfg(tmp_path, hook="warn", hook_timeout=5)

    result = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo)], input=refs)

    assert result.exit_code == 0, result.output


def test_hook_run_skips_a_repo_odoo_ci_cannot_resolve(fake, tmp_path):
    repo = make_repo(tmp_path / "not-odoo", {"README.md": "x\n"}, branch="main")  # no Odoo version anywhere
    head = __import__("odoo_ci.gitutil", fromlist=["rev_parse"]).rev_parse(repo, "HEAD")
    fake.cfg = hook_cfg(tmp_path, hook="block")

    result = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo), "--json"],
                           input=f"refs/heads/main {head} refs/heads/main {'0' * 40}\n")

    assert result.exit_code == 0 and json.loads(result.stdout)["decision"] == "skip"
    assert not [c for c in fake.calls if c[0] == "POST"]


def test_run_no_reuse_sends_reuse_false(fake, tmp_path):
    runner.invoke(cli.app, ["run", "--repo", str(tmp_path), "--json"])
    runner.invoke(cli.app, ["run", "--repo", str(tmp_path), "--json", "--no-reuse"])
    bodies = [kwargs["json"] for method, path, kwargs in fake.calls if (method, path) == ("POST", "/runs")]
    assert [b.get("reuse") for b in bodies] == [True, False]


def test_daemon_stop_does_not_warn_about_the_daemon_it_stops(fake, monkeypatch):
    monkeypatch.setattr(fake, "stale_daemon", lambda: True)
    fake.responses[("POST", "/shutdown")] = {}
    result = runner.invoke(cli.app, ["daemon", "stop"])
    assert result.exit_code == 0 and "older odoo-ci code" not in result.output


def test_hook_run_by_hand_says_no_refs_were_given(fake, tmp_path):
    repo, _ = hook_repo(tmp_path)
    result = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo), "--json"], input="")
    assert json.loads(result.stdout)["reason"] == "no pushed refs on stdin (git gives them to a pre-push hook)"


def test_hook_install_says_which_mode_applies(tmp_path):
    repo = make_repo(tmp_path / "psae-x", {"README.md": "x\n", ".odoo-ci.toml": 'hook = "block"\n'}, branch="18.0-x")
    result = runner.invoke(cli.app, ["hook", "install", "--repo", str(repo)])
    assert "blocks a push with failures of yours" in result.stdout


def test_tag_only_pushes_are_skipped():
    from odoo_ci.hooks import read_push_refs
    head = "b" * 40
    assert read_push_refs(f"refs/tags/v1 {'a' * 40} refs/tags/v1 {'0' * 40}\n", head) == (False, None)
    assert read_push_refs(f"HEAD {head} refs/tags/x {'0' * 40}\n", head) == (False, None)  # push HEAD:refs/tags/x
    assert read_push_refs(f"refs/tags/light {head} refs/heads/new {'0' * 40}\n", head) == (True, None)  # a branch
    assert read_push_refs(f"HEAD {head} refs/heads/main {'c' * 40}\nrefs/tags/v2 {'d' * 40} refs/tags/v2 {'0' * 40}\n",
                          head) == (True, None)  # --follow-tags


def test_hook_install_with_invalid_settings_says_the_hook_is_installed(tmp_path):
    repo = make_repo(tmp_path / "psae-x", {"README.md": "x\n", ".odoo-ci.toml": 'hook = "blok"\n'}, branch="18.0-x")
    result = runner.invoke(cli.app, ["hook", "install", "--repo", str(repo)])
    assert result.exit_code == 0 and "installed" in result.output and "blok" in result.output


def test_config_exclusions_prints_the_toml_for_the_builds_version(tmp_path):
    from tests.test_config import LOG_LINE

    log = tmp_path / "807576-18-0_logs_test_post_install.txt"
    log.write_text("x\n" + LOG_LINE)
    result = runner.invoke(cli.app, ["config", "exclusions", str(log)])
    assert result.exit_code == 0, result.output
    assert '[versions."18.0"]' in result.output and "exclude_tests = [" in result.output
    assert '"-/stock/tests/test_report_tours.py:TestStockReportTour.test_context_from_warehouse_filter",' in result.output
    bad = runner.invoke(cli.app, ["config", "exclusions", str(tmp_path / "missing.txt")])
    assert bad.exit_code == 2


def test_config_exclusions_reads_the_version_from_the_build_folder_only(tmp_path):
    from tests.test_config import LOG_LINE

    log = tmp_path / "2026-10-22-post_install.txt"
    log.write_text("x\n" + LOG_LINE)
    result = runner.invoke(cli.app, ["config", "exclusions", str(log)])
    assert result.exit_code == 2 and "--version" in result.output
    bad = runner.invoke(cli.app, ["config", "exclusions", "https://exa mple/x"])
    assert bad.exit_code == 2


def test_hook_run_says_what_it_waits_for(fake, tmp_path):
    repo, refs = hook_repo(tmp_path)
    fake.final = run_obj("passed")
    fake.cfg = hook_cfg(tmp_path, hook="warn", hook_timeout=5)

    def wait(run_id, timeout, on_change=None):
        for phase in ("template", "tests"):
            on_change(run_obj("running", phase=phase))
        return fake.final

    fake.wait = wait
    result = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo), "--json"], input=refs)
    assert result.exit_code == 0
    assert "odoo-ci pre-push: run 7: running the tests" in result.output
    assert json.loads(result.stdout)["decision"] == "pass"


def test_hook_run_does_not_wait_for_a_baseline_held_by_background_hours(fake, tmp_path):
    import datetime as dt

    repo, refs = hook_repo(tmp_path)
    fake.final = run_obj("failed", labels={"unlabelled": 1}, counts={"fail": 1})
    fake.responses[("GET", "/runs/7")] = fake.final
    fake.responses[("GET", "/baseline")] = {"pending": {"id": 9, "status": "queued", "args": {"background": True},
                                                        "held": "background_hours"}}
    now = dt.datetime.now()
    later = (now.hour * 60 + now.minute + 120) % 1440
    fake.cfg = hook_cfg(tmp_path, hook="block", hook_timeout=30, background_hours=(later, (later + 60) % 1440))

    started = time.monotonic()
    result = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo), "--json"], input=refs)
    assert time.monotonic() - started < 10
    out = json.loads(result.stdout)
    assert result.exit_code == 0 and out["decision"] == "warn" and "background" in out["reason"]


def test_hook_install_says_when_the_config_is_invalid(tmp_path, monkeypatch):
    from odoo_ci.errors import ConfigError

    repo = make_repo(tmp_path / "psae-x", {"README.md": "x\n"}, branch="18.0-x")

    def broken():
        raise ConfigError("config.toml: bad value")

    monkeypatch.setattr(cli, "load_config", broken)
    result = runner.invoke(cli.app, ["hook", "install", "--repo", str(repo)])
    assert result.exit_code == 0 and "config.toml: bad value" in result.output


def test_hook_run_keeps_waiting_while_a_basecheck_labels_the_run(fake, tmp_path):
    import datetime as dt

    repo, refs = hook_repo(tmp_path)
    pending = run_obj("failed", labels={"unlabelled": 1}, counts={"fail": 1})
    labelled = run_obj("failed", labels={"new": 1}, counts={"fail": 1})
    fake.final = pending
    answers = iter([pending, labelled])
    fake.call = lambda method, path, **kw: (
        {"run_id": 7} if method == "POST" else
        next(answers, labelled) if path == "/runs/7" else
        {"runs": [{"id": 8, "mode": "basecheck", "status": "running", "args": {"from_run": 7}}]} if path == "/runs" else
        {"pending": {"id": 9, "status": "queued", "args": {"background": True}}} if path == "/baseline" else None)
    now = dt.datetime.now()
    later = (now.hour * 60 + now.minute + 120) % 1440
    fake.cfg = hook_cfg(tmp_path, hook="block", hook_timeout=30, background_hours=(later, (later + 60) % 1440))

    result = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo), "--json"], input=refs)
    assert json.loads(result.stdout)["decision"] == "block", result.stdout  # labelled by the basecheck: yours


def job(state="finished", **sources):
    return {"id": 3, "state": state, "origin": "api", "started_at": 1.0, "finished_at": 2.0,
            "sources": {k: {"state": s, "error": None if s == "ok" else "Permission denied (publickey).",
                            "seconds": 1.0} for k, s in sources.items()},
            "results": {k: "ok" if s == "ok" else "Permission denied (publickey)." for k, s in sources.items()}}


def test_sources_fetch_prints_each_source_and_exits_0_when_all_ok(fake):
    started = job("running", **{"18.0/odoo": "pending"})
    fake.responses[("POST", "/sources/fetch")] = {"fetch": started, "started": True}
    fake.final = job(**{"18.0/odoo": "ok"})
    result = runner.invoke(cli.app, ["sources", "fetch"])
    assert result.exit_code == 0 and "fetching 1 source" in result.stdout and "18.0/odoo" in result.stdout and "ok" in result.stdout


def test_sources_fetch_exits_1_when_a_source_failed(fake):
    fake.responses[("POST", "/sources/fetch")] = {"fetch": job("running", **{"18.0/odoo": "pending"}),
                                                  "started": False}
    fake.final = job(**{"18.0/odoo": "ok", "18.0/enterprise": "failed"})
    result = runner.invoke(cli.app, ["sources", "fetch"])
    assert result.exit_code == 1 and "Permission denied (publickey)." in result.stdout
    assert "joined the fetch" in result.stdout


def test_sources_fetch_exits_1_when_the_job_was_interrupted(fake):
    fake.responses[("POST", "/sources/fetch")] = {"fetch": job("running", **{"18.0/odoo": "fetching"})}
    fake.final = job("interrupted", **{"18.0/odoo": "fetching"})
    result = runner.invoke(cli.app, ["sources", "fetch"])
    assert result.exit_code == 1 and "interrupted" in result.stdout


def test_sources_fetch_json_keeps_results_and_no_wait_returns_at_once(fake):
    started = job("running", **{"18.0/odoo": "pending"})
    fake.responses[("POST", "/sources/fetch")] = {"fetch": started}
    fake.final = job(**{"18.0/odoo": "ok"})
    data = json.loads(runner.invoke(cli.app, ["sources", "fetch", "--json"]).stdout)
    assert data["results"] == {"18.0/odoo": "ok"} and data["state"] == "finished"
    result = runner.invoke(cli.app, ["sources", "fetch", "--no-wait", "--json"])
    assert result.exit_code == 0 and json.loads(result.stdout)["state"] == "running"
    assert json.loads(result.stdout)["started"] is True
    fake.responses[("POST", "/sources/fetch")] = {"fetch": started, "started": False}
    assert json.loads(runner.invoke(cli.app, ["sources", "fetch", "--no-wait", "--json"]).stdout)["started"] is False


def test_sources_fetch_against_an_older_daemon_says_so_instead_of_a_traceback(fake):
    fake.responses[("POST", "/sources/fetch")] = {"started": True}
    result = runner.invoke(cli.app, ["sources", "fetch"])
    assert result.exit_code == 2 and "the daemon runs older odoo-ci code than this command" in result.output
    assert "odoo-ci daemon stop" in result.output and not isinstance(result.exception, KeyError)


def test_ctrl_c_stops_waiting_not_the_fetch(fake):
    fake.responses[("POST", "/sources/fetch")] = {"fetch": job("running", **{"18.0/odoo": "pending"})}
    fake.wait_error = KeyboardInterrupt()
    result = runner.invoke(cli.app, ["sources", "fetch"])
    assert result.exit_code == 130 and "odoo-ci sources status" in result.stdout


def test_config_init_does_not_blame_odools_for_other_errors(target, tmp_path, monkeypatch):
    def boom(*a, **kw):
        raise OSError("disk on fire")
    monkeypatch.setattr(cli.discovery, "discover", boom)
    result = runner.invoke(cli.app, ["config", "init", "--root", str(tmp_path)])
    assert isinstance(result.exception, OSError) and "odools" not in result.output


def test_doctor_green_in_the_client_repo_says_run(monkeypatch, tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"psae_x/__manifest__.py": "{}"})
    monkeypatch.setattr(cli, "run_checks", lambda path, repo, **kw: CHECKS[:1])
    monkeypatch.chdir(repo / "psae_x")
    result = runner.invoke(cli.app, ["doctor"])
    assert result.exit_code == 0 and result.output.rstrip().endswith("next: odoo-ci run")
    data = json.loads(runner.invoke(cli.app, ["doctor", "--json"]).stdout)
    assert data["next"] == "odoo-ci run"


def test_doctor_with_repo_elsewhere_names_it_in_the_run_line(monkeypatch, tmp_path):
    repo = make_repo(tmp_path / "psae acme", {"psae_x/__manifest__.py": "{}"})
    monkeypatch.setattr(cli, "run_checks", lambda path, repo, **kw: CHECKS[:1])
    monkeypatch.chdir(make_repo(tmp_path / "plain", {"README": "x"}))
    result = runner.invoke(cli.app, ["doctor", "--repo", str(repo)])
    assert result.output.rstrip().endswith(f"next: odoo-ci run --repo '{repo}'")


def test_config_init_in_a_client_repo_says_odoo_ci_doctor(target, monkeypatch, tmp_path):
    root = layout_home(tmp_path)
    elsewhere = runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    assert elsewhere.output.rstrip().endswith("next: odoo-ci doctor --repo <a client repo>")
    monkeypatch.chdir(make_repo(tmp_path / "psae-acme", {"psae_x/__manifest__.py": "{}"}))
    inside = runner.invoke(cli.app, ["config", "init", "--root", str(root), "--force"])
    assert inside.exit_code == 0 and inside.output.rstrip().endswith("next: odoo-ci doctor")
    data = json.loads(runner.invoke(cli.app, ["config", "init", "--root", str(root), "--json"]).stdout)
    assert data["next"] == "odoo-ci doctor"


def test_config_init_json_with_nothing_to_write_names_the_next_step(target, tmp_path):
    root = layout_home(tmp_path, venv=False)
    data = json.loads(runner.invoke(cli.app, ["config", "init", "--root", str(root), "--json"]).stdout)
    assert data["next"] == "run the commands in versions.*.notes, then odoo-ci config init"


def test_config_init_json_with_nothing_found_says_where_to_look(target, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    result = runner.invoke(cli.app, ["config", "init", "--root", str(empty), "--json"])
    data = json.loads(result.stdout)
    assert result.exit_code == 2 and data["versions"] == {}
    assert data["next"] == "pass --root PATH where your odoo checkouts live (or --from odools.toml), then odoo-ci config init"


def test_daemon_restart_when_idle_asks_the_daemon_to_restart_after_its_run(fake):
    fake.responses[("POST", "/shutdown")] = {"ok": True, "when_idle": True, "restart": True, "running": 7}
    result = runner.invoke(cli.app, ["daemon", "restart", "--when-idle"])
    assert result.exit_code == 0, result.output
    [kwargs] = [kw for method, path, kw in fake.calls if (method, path) == ("POST", "/shutdown")]
    assert kwargs["json"] == {"when_idle": True, "restart": True}
    assert "restarts when run 7 finishes" in result.output


def test_daemon_stop_returns_once_the_old_daemon_is_gone(fake):
    fake.responses[("POST", "/shutdown")] = {"ok": True, "when_idle": False, "running": None, "pid": 5}
    result = runner.invoke(cli.app, ["daemon", "stop"])
    assert result.exit_code == 0, result.output
    assert ("wait_gone", 5, {}) in fake.calls and "daemon stopped" in result.output


def test_daemon_restart_returns_once_the_new_daemon_answers(fake):
    fake.responses[("POST", "/shutdown")] = {"ok": True, "when_idle": False, "restart": True, "running": None,
                                             "pid": 5}
    result = runner.invoke(cli.app, ["daemon", "restart"])
    assert result.exit_code == 0, result.output
    assert [c[:2] for c in fake.calls if c[0].startswith("wait")] == [("wait_gone", 5), ("wait_started", 5)]
    assert "daemon restarted (pid 9)" in result.output


def test_daemon_stop_fails_when_the_old_daemon_does_not_exit(fake, monkeypatch):
    fake.responses[("POST", "/shutdown")] = {"ok": True, "when_idle": False, "running": 3, "pid": 5}
    monkeypatch.setattr(fake, "wait_gone", lambda pid, timeout=60: False)
    result = runner.invoke(cli.app, ["daemon", "stop"])
    assert result.exit_code == 2 and "kill 5" in result.output


def test_restart_of_a_daemon_older_than_restart_starts_the_new_one(fake, monkeypatch):
    """A daemon from before 2026-11-11 answers /shutdown with only `ok`: it ignores --when-idle and the
    restart and stops at once. Say so, and start the new daemon."""
    fake.responses[("POST", "/shutdown")] = {"ok": True}
    fake.responses[("GET", "/health")] = {"pid": 9}
    started = []
    monkeypatch.setattr(fake, "ensure_running", lambda: started.append(True), raising=False)
    result = runner.invoke(cli.app, ["daemon", "restart", "--when-idle"])
    assert result.exit_code == 0, result.output
    assert ("wait_gone", None, {}) in fake.calls and started
    assert "older odoo-ci" in result.output and "stopped at once" in result.output
    assert "daemon running (pid 9)" in result.output


# --- two lanes (spec 2026-11-11-two-lanes) ---------------------------------------------------------------

BG_RUNNING = {"id": 182, "status": "running", "mode": "baseline", "lane": "background", "phase": "tests",
              "args": {"background": True}, "counts": {"pass": 600}, "started_at": time.time() - 1200}
KEEP_HINT = "odoo-ci baseline run --replace starts one in the foreground now"


def baseline_client(post_reply):
    BG_RUNNING["started_at"] = time.time() - 1200  # 20 min in: a third of the reference baseline's results
    client = FakeClient({("GET", "/baseline"): {"project": "psae-acme", "base_ref": "origin/staging",
                                                 "base_sha": "a" * 40, "snapshot": {}, "baseline": None,
                                                 "pending": BG_RUNNING},
                         ("POST", "/runs"): post_reply, ("GET", "/runs/182"): BG_RUNNING,
                         ("GET", "/runs"): {"runs": [BG_RUNNING, run_obj(id=150, mode="baseline", status="failed",
                                                                         counts={"pass": 1700, "fail": 100})]}})
    return client


def posted(client):
    return [kw["json"] for method, path, kw in client.calls if (method, path) == ("POST", "/runs")]


def test_baseline_run_keeps_by_default_without_a_terminal(monkeypatch, tmp_path):
    client = baseline_client({"run_id": 182, "kept": 182})
    monkeypatch.setattr(cli, "_client", lambda: client)

    result = runner.invoke(cli.app, ["baseline", "run", "--repo", str(tmp_path), "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"run_id": 182, "kept": 182, "next": KEEP_HINT}
    assert posted(client)[0]["on_running"] == "keep"

    result = runner.invoke(cli.app, ["baseline", "run", "--repo", str(tmp_path)])
    assert "baseline run 182 is running in the background" in result.output
    assert "will label your runs" in result.output and KEEP_HINT in result.output


def test_baseline_run_asks_in_a_terminal(monkeypatch, tmp_path):
    client = baseline_client({"run_id": 190, "kept": None, "replaced": [182]})
    monkeypatch.setattr(cli, "_client", lambda: client)
    monkeypatch.setattr(ui, "interactive", lambda: True)

    result = runner.invoke(cli.app, ["baseline", "run", "--repo", str(tmp_path)], input="r\n")

    assert result.exit_code == 0, result.output
    assert "baseline run 182 is running in the background" in result.output and "about 40 min left" in result.output
    assert "r replace / k keep [k]" in result.output
    assert posted(client)[-1]["on_running"] == "replace"
    assert "baseline run 190 queued" in result.output and "run 182 was cancelled" in result.output

    result = runner.invoke(cli.app, ["baseline", "run", "--repo", str(tmp_path)], input="\n")
    assert posted(client)[-1]["on_running"] == "keep"  # Enter keeps


def test_baseline_run_replace_flag(monkeypatch, tmp_path):
    client = baseline_client({"run_id": 190, "kept": None, "replaced": [182]})
    monkeypatch.setattr(cli, "_client", lambda: client)

    result = runner.invoke(cli.app, ["baseline", "run", "--repo", str(tmp_path), "--replace", "--json"])

    assert json.loads(result.stdout) == {"run_id": 190, "kept": None, "replaced": [182]}
    assert posted(client)[-1]["on_running"] == "replace"
    assert not [c for c in client.calls if c[1] == "/baseline"]  # the flag decides: nothing to look up
    both = runner.invoke(cli.app, ["baseline", "run", "--repo", str(tmp_path), "--replace", "--keep"])
    assert both.exit_code == 2


def test_daemon_status_shows_both_lanes(fake):
    fake.responses[("GET", "/health")] = {
        "ok": True, "pid": 123, "version": "1.2",
        "lanes": {"foreground": {"workers": 5, "running": 183, "queued": 1, "last_active": time.time()},
                  "background": {"workers": 2, "running": 182, "queued": 2, "held": None}},
        "memory": {"available_gb": 8.9, "min_gb": 6, "stop_gb": 2}}
    fake.responses[("GET", "/runs/183")] = run_obj(id=183, status="running", phase="tests")
    fake.responses[("GET", "/runs/182")] = BG_RUNNING

    result = runner.invoke(cli.app, ["daemon", "status"])

    assert result.exit_code == 0
    assert result.output.strip() == ("daemon running (pid 123, version 1.2) · foreground: run 183 (tests), 1 queued "
                                     "· background: run 182 (tests, 2 workers), 2 queued")


def test_daemon_status_without_lanes_keeps_the_old_line(fake):
    fake.responses[("GET", "/health")] = {"ok": True, "pid": 123, "version": "1.1"}  # an older daemon

    result = runner.invoke(cli.app, ["daemon", "status"])

    assert result.output.strip() == "daemon running (pid 123, version 1.1)"


def test_restart_when_idle_names_every_running_run(fake):
    fake.responses[("POST", "/shutdown")] = {"ok": True, "when_idle": True, "restart": True, "running": 183,
                                             "fetching": False, "pid": 5, "running_runs": [183, 182]}
    result = runner.invoke(cli.app, ["daemon", "restart", "--when-idle"])
    assert "daemon restarts when runs 183 and 182 finish" in result.output

    fake.responses[("POST", "/shutdown")] = {"ok": True, "when_idle": False, "restart": False, "running": 183,
                                             "fetching": False, "pid": 5, "running_runs": [183, 182]}
    result = runner.invoke(cli.app, ["daemon", "stop"])
    assert "daemon stopped; runs 183 and 182 were cancelled" in result.output

    fake.responses[("POST", "/shutdown")] = {"ok": True, "when_idle": True, "restart": False, "running": 183,
                                             "fetching": False, "pid": 5}  # before running_runs
    result = runner.invoke(cli.app, ["daemon", "stop", "--when-idle"])
    assert "daemon stops when run 183 finishes" in result.output


def test_hook_reads_the_pending_baselines_held(fake, tmp_path):
    repo, refs = hook_repo(tmp_path)
    fake.final = run_obj("failed", labels={"unlabelled": 1}, counts={"fail": 1})
    fake.responses[("GET", "/runs/7")] = fake.final
    fake.responses[("GET", "/baseline")] = {"pending": {"id": 9, "status": "queued", "args": {"background": True},
                                                        "held": "memory"}}
    fake.cfg = hook_cfg(tmp_path, hook="block", hook_timeout=30)  # no hours configured: only `held` says

    started = time.monotonic()
    result = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo), "--json"], input=refs)

    assert time.monotonic() - started < 10
    out = json.loads(result.stdout)
    assert result.exit_code == 0 and out["decision"] == "warn" and "memory" in out["reason"]


def test_with_an_older_daemon_the_hook_reads_the_gates_from_the_config(fake, tmp_path):
    """A daemon from before two lanes sends no `held`: the hook checks the hours itself, as it used to."""
    import datetime as dt

    repo, refs = hook_repo(tmp_path)
    fake.final = run_obj("failed", labels={"unlabelled": 1}, counts={"fail": 1})
    fake.responses[("GET", "/runs/7")] = fake.final
    fake.responses[("GET", "/baseline")] = {"pending": {"id": 9, "status": "queued", "args": {"background": True}}}
    now = dt.datetime.now()  # noqa: DTZ005 - background_hours are local time
    later = (now.hour * 60 + now.minute + 120) % 1440
    fake.cfg = hook_cfg(tmp_path, hook="block", hook_timeout=30, background_hours=(later, (later + 60) % 1440))

    started = time.monotonic()
    result = runner.invoke(cli.app, ["hook", "run", "--repo", str(repo), "--json"], input=refs)

    assert time.monotonic() - started < 10
    out = json.loads(result.stdout)
    assert result.exit_code == 0 and out["decision"] == "warn" and "background" in out["reason"]
