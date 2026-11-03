import os
import subprocess

from odoo_ci import layout


def make_tree(root, *dirs, venvs=()):
    for name in dirs:
        (root / name / ".git").mkdir(parents=True)
    for name in venvs:
        (root / name / "bin").mkdir(parents=True)
        (root / name / "bin" / "python").write_text("")


def test_detect_finds_the_usual_layout_across_roots(tmp_path):
    make_tree(tmp_path, "odoo-18.0", "enterprise-18.0", "odoo-17.0", venvs=["venv-18.0"])
    other = tmp_path / "other"
    make_tree(other, "design-themes-18.0", "odoo-18.0")
    found = layout.detect([tmp_path, other, tmp_path / "missing"])
    assert found == {
        "17.0": {"venv": None, "sources": {"odoo": tmp_path / "odoo-17.0"}},
        "18.0": {"venv": tmp_path / "venv-18.0",
                 "sources": {"odoo": tmp_path / "odoo-18.0", "enterprise": tmp_path / "enterprise-18.0",
                             "design-themes": other / "design-themes-18.0"}},
    }


# --- find_checkouts -------------------------------------------------------------------------

RELEASE = "version_info = ({}, {}, 0, FINAL, 0, '')\n"
MARKERS = {"odoo": "odoo/release.py", "enterprise": "web_enterprise/__manifest__.py",
           "design-themes": "theme_common/__manifest__.py"}


def fake_checkout(path, kind, release=("18", "0"), branch=None):
    marker = path / MARKERS[kind]
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(RELEASE.format(*release) if kind == "odoo" else "{}\n")
    subprocess.run(["git", "init", "-q", "-b", branch or "main", str(path)], check=True)
    if branch is None:
        (path / ".git" / "HEAD").write_text("0" * 40 + "\n")


def test_each_common_layout_is_found_with_its_version(tmp_path):
    home = tmp_path
    fake_checkout(home / "odoo-dev/odoo-17.0", "odoo", ("17", "0"))
    fake_checkout(home / "odoo-dev/enterprise-17.0", "enterprise")
    fake_checkout(home / "odoo/18.0/odoo", "odoo")
    fake_checkout(home / "odoo/18.0/enterprise", "enterprise")
    fake_checkout(home / "src/odoo19/odoo", "odoo", ("19", "0"))
    fake_checkout(home / "src/odoo19/enterprise", "enterprise")
    found, skipped = layout.find_checkouts([home / "odoo-dev", home / "odoo", home / "src"])
    assert {(c.kind, c.version, c.path) for c in found} == {
        ("odoo", "17.0", home / "odoo-dev/odoo-17.0"), ("enterprise", "17.0", home / "odoo-dev/enterprise-17.0"),
        ("odoo", "18.0", home / "odoo/18.0/odoo"), ("enterprise", "18.0", home / "odoo/18.0/enterprise"),
        ("odoo", "19.0", home / "src/odoo19/odoo"), ("enterprise", "19.0", home / "src/odoo19/enterprise")}
    assert skipped == []
    assert [c.order for c in found] == sorted(c.order for c in found)
    assert found[0].root == home / "odoo-dev"


def test_enterprise_version_comes_from_the_path_then_the_branch_then_a_sibling(tmp_path):
    fake_checkout(tmp_path / "a/enterprise18", "enterprise")
    fake_checkout(tmp_path / "b/enterprise", "enterprise", branch="18.0-fix-x")
    fake_checkout(tmp_path / "c/odoo", "odoo")
    fake_checkout(tmp_path / "c/enterprise", "enterprise")
    found, skipped = layout.find_checkouts([tmp_path])
    assert skipped == []
    assert {(c.path.relative_to(tmp_path).as_posix(), c.version) for c in found if c.kind == "enterprise"} == {
        ("a/enterprise18", "18.0"), ("b/enterprise", "18.0"), ("c/enterprise", "18.0")}


def test_a_path_and_branch_that_disagree_skip_the_checkout(tmp_path):
    path = tmp_path / "enterprise-18.0"
    fake_checkout(path, "enterprise", branch="17.0")
    found, skipped = layout.find_checkouts([tmp_path])
    assert found == []
    assert skipped == [layout.Skipped("enterprise", path, "on branch 17.0 but in a folder named 18.0")]


def test_no_version_is_skipped_and_saas_or_old_versions_are_unsupported(tmp_path):
    fake_checkout(tmp_path / "enterprise", "enterprise")
    fake_checkout(tmp_path / "old/odoo", "odoo", ("15", "0"))
    fake_checkout(tmp_path / "saas/odoo", "odoo", ("'saas~18'", "1"))
    fake_checkout(tmp_path / "old/enterprise", "enterprise")
    found, skipped = layout.find_checkouts([tmp_path])
    assert found == []
    by_path = {s.path.relative_to(tmp_path).as_posix(): s for s in skipped}
    assert by_path["enterprise"] == layout.Skipped("enterprise", tmp_path / "enterprise", "version unknown")
    assert by_path["old/odoo"].reason == "Odoo 15.0 is not supported (16.0 and later)"
    assert by_path["saas/odoo"].reason == "Odoo saas~18.1 is not supported (16.0 and later)"
    assert by_path["old/enterprise"] == layout.Skipped(
        "enterprise", tmp_path / "old/enterprise", "Odoo 15.0 is not supported (16.0 and later)", unsupported=True)
    assert [s.unsupported for s in skipped if s.kind == "odoo"] == [True, True]


def test_release_version_reads_the_series_as_text(tmp_path):
    fake_checkout(tmp_path / "a", "odoo", ("18", "0"))
    fake_checkout(tmp_path / "b", "odoo", ("'saas~18'", "1"))
    assert layout.release_version(tmp_path / "a") == "18.0"
    assert layout.release_version(tmp_path / "b") == "saas~18.1"
    assert layout.release_version(tmp_path / "missing") is None
    (tmp_path / "a/odoo/release.py").write_text("nothing here\n")
    assert layout.release_version(tmp_path / "a") is None


def test_the_walk_prunes_client_repos_venvs_hidden_and_deep_folders(tmp_path):
    client = tmp_path / "client"
    fake_checkout(client / "sub", "enterprise")  # inside a client repo (a git checkout without a marker)
    (client / ".git").mkdir(parents=True, exist_ok=True)
    (tmp_path / "venv/bin").mkdir(parents=True)
    (tmp_path / "venv/bin/python").write_text("")
    fake_checkout(tmp_path / "venv/odoo-18.0", "odoo")
    fake_checkout(tmp_path / ".cache/odoo", "odoo")
    fake_checkout(tmp_path / "node_modules/odoo", "odoo")
    fake_checkout(tmp_path / "a/b/c/d/odoo", "odoo")
    fake_checkout(tmp_path / "a/b/odoo", "odoo")  # depth 3: found
    fake_checkout(tmp_path / "a/b/c/odoo", "odoo")  # depth 4: too deep
    ent = tmp_path / "x/enterprise-18.0"
    fake_checkout(ent, "enterprise")
    fake_checkout(ent / "web_enterprise/nested/odoo-17.0", "odoo")
    (tmp_path / "mod").mkdir()
    (tmp_path / "mod/__manifest__.py").write_text("{}")
    fake_checkout(tmp_path / "mod/odoo", "odoo")
    found, skipped = layout.find_checkouts([tmp_path])
    assert [c.path for c in found] == [tmp_path / "a/b/odoo", ent]
    assert skipped == []


def test_unreadable_folders_symlink_loops_and_duplicate_roots_are_harmless(tmp_path):
    fake_checkout(tmp_path / "odoo-18.0", "odoo")
    (tmp_path / "locked").mkdir()
    (tmp_path / "loop").symlink_to(tmp_path)
    (tmp_path / "broken").symlink_to(tmp_path / "nowhere")
    (tmp_path / "alias").symlink_to(tmp_path / "odoo-18.0")
    os.chmod(tmp_path / "locked", 0)
    try:
        found, skipped = layout.find_checkouts([tmp_path, tmp_path, tmp_path / "missing"])
    finally:
        os.chmod(tmp_path / "locked", 0o755)
    assert len(found) == 1
    assert found[0].path.resolve() == (tmp_path / "odoo-18.0").resolve()
    assert skipped == []


def test_enterprise_15_is_unsupported_from_its_path_or_its_branch(tmp_path):
    fake_checkout(tmp_path / "enterprise-15.0", "enterprise", branch="15.0")
    fake_checkout(tmp_path / "x/enterprise", "enterprise", branch="15.0")
    fake_checkout(tmp_path / "y/enterprise-15.0", "enterprise")
    found, skipped = layout.find_checkouts([tmp_path])
    assert found == []
    assert len(skipped) == 3
    for s in skipped:
        assert (s.unsupported, s.reason) == (True, "Odoo 15.0 is not supported (16.0 and later)")


def test_path_versions_ignore_lookalikes(tmp_path):
    home = tmp_path / "home"
    for name in ("odoo-dev", "psae-2023", "port8069", "18.1", "enterprise-18.1", "enterprise-12",
                 "enterprise-2026-12-clone", "odoo-v11-fix"):
        assert layout.path_version(home / name, home) is None
    assert layout.path_version(home / "enterprise-15.0", home) == "15.0"
    assert layout.path_version(home / "enterprise18", home) == "18.0"


def test_a_dated_folder_does_not_hide_the_branch_version(tmp_path):
    path = tmp_path / "home/enterprise-2026-12-clone"
    fake_checkout(path, "enterprise", branch="18.0")
    found, skipped = layout.find_checkouts([tmp_path / "home"])
    assert [(c.kind, c.version, c.path) for c in found] == [("enterprise", "18.0", path)]
    assert skipped == []
