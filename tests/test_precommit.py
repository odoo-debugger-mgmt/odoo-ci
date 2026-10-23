from odoo_ci.runner import run_precommit
from tests.helpers import make_repo, manifest


def fake_precommit(tmp_path, code, output="trailing-whitespace....Failed"):
    tool = tmp_path / "bin" / "pre-commit"
    tool.parent.mkdir()
    tool.write_text(f"#!/bin/sh\necho \"$@\" > args\ngit ls-files > files\necho '{output}'\nexit {code}\n")
    tool.chmod(0o755)
    return lambda name: str(tool) if name == "pre-commit" else None


def repo_with_config(tmp_path):
    return make_repo(tmp_path / "r", {"m/__manifest__.py": manifest(), "m/__init__.py": "",
                                      ".pre-commit-config.yaml": "repos: []\n"})


def test_a_failing_precommit_is_an_error_result(tmp_path):
    repo = repo_with_config(tmp_path)
    (repo / "m" / "dirty.py").write_text("x = 1   \n")  # not committed: runbot checks the pushed commit

    result = run_precommit(repo, "HEAD", tmp_path / "work", tmp_path / "data", which=fake_precommit(tmp_path, 1))

    assert result["test_id"] == "precommit" and result["status"] == "error"
    assert "pre-commit run --all-files failed" in result["message"]
    assert "trailing-whitespace....Failed" in result["log_tail"]
    assert not (repo / "args").exists()  # never run in the checkout
    assert not (tmp_path / "work").exists()  # the export is removed


def test_a_passing_precommit_and_a_repo_without_config_report_nothing(tmp_path):
    repo = repo_with_config(tmp_path)
    assert run_precommit(repo, "HEAD", tmp_path / "w", tmp_path / "d", which=fake_precommit(tmp_path, 0)) is None
    bare = make_repo(tmp_path / "bare", {"m/__manifest__.py": manifest()})
    assert run_precommit(bare, "HEAD", tmp_path / "w2", tmp_path / "d", which=lambda name: None) is None


def test_missing_precommit_is_a_warning(tmp_path):
    repo = repo_with_config(tmp_path)
    result = run_precommit(repo, "HEAD", tmp_path / "w", tmp_path / "d", which=lambda name: None)
    assert isinstance(result, str) and "pre-commit" in result and "install" in result
