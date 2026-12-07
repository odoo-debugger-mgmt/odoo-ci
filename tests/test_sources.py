import pytest

from odoo_ci.config import SourceRepo, VersionConfig
from odoo_ci.errors import SourceError
from odoo_ci.gitutil import fetch
from odoo_ci.project import Project, RepoSettings
from odoo_ci.sources import SourceManager
from tests.helpers import add_origin, commit_all, git, make_config, make_repo, manifest, write_files


@pytest.fixture
def setup(tmp_path):
    odoo = make_repo(tmp_path / "odoo", {
        "odoo-bin": "#!/usr/bin/env python3\n",
        "odoo/addons/base/__manifest__.py": manifest(depends=[]),
        "addons/sale/__manifest__.py": manifest(),
    }, branch="18.0")
    add_origin(odoo, tmp_path / "odoo.git", ["18.0"])
    ent = make_repo(tmp_path / "enterprise", {"accountant/__manifest__.py": manifest()}, branch="18.0")
    add_origin(ent, tmp_path / "ent.git", ["18.0"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", odoo, "origin/18.0"),
        "enterprise": SourceRepo("enterprise", ent, "origin/18.0"),
    })})
    return cfg, odoo, ent


def test_current_exports_the_tracked_branch_once(setup):
    cfg, odoo, _ = setup
    sm = SourceManager(cfg)

    snap = sm.current("18.0")

    assert snap.revs["odoo"].sha == git(odoo, "rev-parse", "origin/18.0")
    assert (snap.odoo_src / "odoo/addons/base/__manifest__.py").exists()
    assert snap.addons_dirs() == [snap.odoo_src / "addons", snap.revs["enterprise"].path]
    marker = snap.odoo_src / ".odoo-ci-export.json"
    before = marker.stat().st_mtime_ns
    assert sm.current("18.0").odoo_src == snap.odoo_src
    assert marker.stat().st_mtime_ns == before


def test_local_commits_and_edits_in_the_checkout_do_not_leak(setup):
    cfg, odoo, _ = setup
    write_files(odoo, {"addons/sale/__manifest__.py": "garbage"})
    commit_all(odoo, "local only, not on origin/18.0")
    write_files(odoo, {"addons/sale/dirty.py": "x"})

    snap = SourceManager(cfg).current("18.0")

    assert "garbage" not in (snap.odoo_src / "addons/sale/__manifest__.py").read_text()
    assert not (snap.odoo_src / "addons/sale/dirty.py").exists()


def test_new_upstream_commit_after_fetch_gives_a_new_snapshot(setup, tmp_path):
    cfg, _, _ = setup
    sm = SourceManager(cfg)
    first = sm.current("18.0")
    git(tmp_path, "clone", "-q", "-b", "18.0", str(tmp_path / "odoo.git"), "upstream")
    upstream = tmp_path / "upstream"
    git(upstream, "config", "user.email", "t@example.com")
    git(upstream, "config", "user.name", "t")
    write_files(upstream, {"addons/stock/__manifest__.py": manifest()})
    commit_all(upstream, "upstream change")
    git(upstream, "push", "-q", "origin", "HEAD:18.0")

    fetch(tmp_path / "odoo", "origin/18.0")
    second = sm.current("18.0")

    assert second.odoo_src != first.odoo_src and first.odoo_src.exists()
    assert (second.odoo_src / "addons/stock/__manifest__.py").exists()


def test_missing_tracked_branch_says_how_to_fix(setup):
    cfg, odoo, _ = setup
    cfg.versions["18.0"].sources["odoo"] = SourceRepo("odoo", odoo, "origin/nope")
    with pytest.raises(SourceError, match="odoo-ci sources fetch"):
        SourceManager(cfg).current("18.0")


def test_client_tree_export_reports_and_remembers_submodule_warnings(setup, tmp_path):
    cfg, _, _ = setup
    sub = make_repo(tmp_path / "sub", {"inner/__manifest__.py": manifest()})
    parent = make_repo(tmp_path / "parent", {"top/__manifest__.py": manifest()})
    git(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "internal")
    commit_all(parent, "add submodule")
    git(tmp_path, "clone", "-q", str(parent), "client")
    client = tmp_path / "client"
    project = Project(client, "client", "18.0", "origin/main", RepoSettings())
    sha = git(client, "rev-parse", "HEAD")
    sm = SourceManager(cfg)

    tree, warnings = sm.export_client_tree(project, sha)

    assert (tree / "top/__manifest__.py").exists()
    assert len(warnings) == 1 and "internal is not initialized" in warnings[0]
    assert sm.export_client_tree(project, sha) == (tree, warnings)



def test_a_client_export_is_redone_once_its_submodule_is_initialized(setup, tmp_path):
    """The missing-dependency error tells the user to initialize the submodule: the cached export of
    the same commit must not keep the empty folder."""
    cfg, _, _ = setup
    sub = make_repo(tmp_path / "sub", {"inner/__manifest__.py": manifest()})
    parent = make_repo(tmp_path / "parent", {"top/__manifest__.py": manifest()})
    git(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "internal")
    commit_all(parent, "add submodule")
    git(tmp_path, "clone", "-q", str(parent), "client")
    client = tmp_path / "client"
    project = Project(client, "client", "18.0", "origin/main", RepoSettings())
    sha = git(client, "rev-parse", "HEAD")
    sm = SourceManager(cfg)
    tree, _ = sm.export_client_tree(project, sha)
    assert not (tree / "internal/inner/__manifest__.py").exists()

    git(client, "-c", "protocol.file.allow=always", "submodule", "update", "-q", "--init", "internal")

    assert sm.export_client_tree(project, sha) == (tree, [])
    assert (tree / "internal/inner/__manifest__.py").exists()

def test_gc_removes_unreferenced_exports(setup):
    cfg, _, _ = setup
    sm = SourceManager(cfg)
    snap = sm.current("18.0")

    removed = sm.gc(keep={snap.odoo_src})

    assert snap.revs["enterprise"].path in removed
    assert not snap.revs["enterprise"].path.exists() and snap.odoo_src.exists()


def test_status_reports_tracked_commits(setup):
    cfg, odoo, _ = setup
    status = SourceManager(cfg).status()
    assert status["18.0"]["odoo"]["branch"] == "origin/18.0"
    assert status["18.0"]["odoo"]["sha"] == git(odoo, "rev-parse", "origin/18.0")



def test_source_gc_keeps_pinned_exports(setup):
    cfg, _, _ = setup
    sm = SourceManager(cfg)
    snap = sm.current("18.0", pin=True)
    paths = [rev.path for rev in snap.revs.values()]

    assert sm.gc(keep=set()) == []
    assert snap.odoo_src.exists()
    sm.unpin(paths)
    assert sorted(sm.gc(keep=set())) == sorted(paths)


def test_a_pinned_tree_is_reexported_to_a_new_folder(setup, tmp_path):
    """A run uses the export of its commit; when the export must be redone meanwhile (its submodule was
    initialized), the new one goes beside it, never over the folder the run reads."""
    cfg, _, _ = setup
    sub = make_repo(tmp_path / "sub", {"inner/__manifest__.py": manifest()})
    parent = make_repo(tmp_path / "parent", {"top/__manifest__.py": manifest()})
    git(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "internal")
    commit_all(parent, "add submodule")
    git(tmp_path, "clone", "-q", str(parent), "client")
    client = tmp_path / "client"
    project = Project(client, "client", "18.0", "origin/main", RepoSettings())
    sha = git(client, "rev-parse", "HEAD")
    sm = SourceManager(cfg)
    pinned, _ = sm.export_client_tree(project, sha, pin=True)
    git(client, "-c", "protocol.file.allow=always", "submodule", "update", "-q", "--init", "internal")

    again, warnings = sm.export_client_tree(project, sha)

    assert again == pinned.with_name(pinned.name + "-2") and warnings == []
    assert (again / "internal/inner/__manifest__.py").exists()
    assert not (pinned / "internal/inner/__manifest__.py").exists() and (pinned / "top").exists()
    assert sm.export_client_tree(project, sha) == (again, [])  # the valid -2 export is reused
