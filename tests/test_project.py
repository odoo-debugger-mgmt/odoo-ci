import pytest

from odoo_ci.config import SourceRepo, VersionConfig
from odoo_ci.errors import ProjectError
from odoo_ci.project import (RepoSettings, detect_version, load_settings, resolve_base_ref,
                              resolve_project)
from tests.helpers import add_origin, git, make_config, make_repo, manifest


def cfg_for(tmp_path, *versions):
    return make_config(tmp_path / "data", {
        v: VersionConfig(v, tmp_path / "venv", {"odoo": SourceRepo("odoo", tmp_path / "odoo", f"origin/{v}")})
        for v in versions
    })


def test_version_from_branch_prefix(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest()}, branch="18.0-123-feature-abc")
    assert detect_version(repo) == "18.0"


def test_version_from_gitmodules_when_branch_has_no_prefix(tmp_path):
    files = {".gitmodules": '[submodule "psae-internal"]\n\tpath = psae-internal\n'
                            '\turl = git@github.com:odoo-ps/psae-internal.git\n\tbranch = 18.0\n',
             "a/__manifest__.py": manifest()}
    repo = make_repo(tmp_path / "r", files, branch="4828617-record-rules-salm")
    assert detect_version(repo) == "18.0"


def test_version_from_manifests_as_last_resort(tmp_path):
    files = {"a/__manifest__.py": manifest(version="17.0.1.0.0"),
             "b/__manifest__.py": manifest(version="17.0.2.0.0")}
    repo = make_repo(tmp_path / "r", files, branch="feature")
    assert detect_version(repo) == "17.0"


def test_version_undetectable_is_an_error(tmp_path):
    repo = make_repo(tmp_path / "r", {"README": "x"}, branch="feature")
    with pytest.raises(ProjectError, match="Odoo version"):
        detect_version(repo)


def test_base_ref_prefers_staging_then_version_branch(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest()}, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["18.0"])
    assert resolve_base_ref(repo, "18.0", RepoSettings()) == "origin/18.0"
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/staging")
    git(repo, "fetch", "-q", "origin")
    assert resolve_base_ref(repo, "18.0", RepoSettings()) == "origin/staging"


def test_base_ref_from_settings_must_exist(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest()}, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["18.0"])
    assert resolve_base_ref(repo, "18.0", RepoSettings(base_branch="18.0")) == "origin/18.0"
    with pytest.raises(ProjectError, match="base branch origin/dev"):
        resolve_base_ref(repo, "18.0", RepoSettings(base_branch="dev"))


def test_resolve_project_reads_settings_and_checks_version_is_configured(tmp_path):
    files = {"a/__manifest__.py": manifest(), ".odoo-ci.toml": 'exclude_modules = ["a"]\ndemo = false\n'}
    repo = make_repo(tmp_path / "psae-acme", files, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])

    project = resolve_project(repo / "a", cfg_for(tmp_path, "18.0"))

    assert project.root == repo and project.name == "psae-acme"
    assert project.version == "18.0" and project.base_ref == "origin/staging"
    assert project.settings.exclude_modules == ("a",) and project.settings.demo is False
    with pytest.raises(ProjectError, match="Odoo 18.0 is not configured"):
        resolve_project(repo, cfg_for(tmp_path, "17.0"))


def test_submodules_setting_defaults_off(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    assert load_settings(root).submodules is False
    (root / ".odoo-ci.toml").write_text("submodules = true\n")
    assert load_settings(root).submodules is True


def test_resolve_project_registers_the_repo_as_a_filesystem_root(tmp_path, monkeypatch):
    from odoo_ci import project as project_mod

    repo = make_repo(tmp_path / "psae-acme", {"a/__manifest__.py": manifest()}, branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    registered = []
    monkeypatch.setattr(project_mod, "add_filesystem_roots", registered.extend)

    resolve_project(repo, cfg_for(tmp_path, "18.0"))

    assert registered == [repo]
