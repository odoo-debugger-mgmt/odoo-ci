from odoo_ci.gitutil import (
    changed_paths,
    content_key,
    export_tree,
    fetch,
    merge_base,
    rev_parse,
    show_file,
)
from tests.helpers import add_origin, commit_all, git, make_repo, manifest, write_files


def test_changed_paths_include_uncommitted_and_untracked(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest(), "b/x.py": "1"})
    base = rev_parse(repo, "HEAD")
    write_files(repo, {"a/models.py": "2"})
    commit_all(repo, "change a")
    write_files(repo, {"b/x.py": "changed"})
    write_files(repo, {"c/new.py": "3"})
    write_files(repo, {"a/__pycache__/models.cpython-312.pyc": "bytecode"})
    assert changed_paths(repo, base) == ["a/models.py", "b/x.py", "c/new.py"]


def test_merge_base_and_fetch_update_only_remote_tracking_refs(tmp_path):
    a = make_repo(tmp_path / "a", {"f": "1"})
    add_origin(a, tmp_path / "origin.git", ["main"])
    b = tmp_path / "b"
    git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), "b")
    b_head = rev_parse(b, "HEAD")
    write_files(a, {"f": "2"})
    new = commit_all(a, "more")
    git(a, "push", "-q", "origin", "HEAD:main")

    fetch(b, "origin/main")

    assert rev_parse(b, "origin/main") == new
    assert rev_parse(b, "HEAD") == b_head
    assert merge_base(b, "HEAD", "origin/main") == b_head


def test_export_tree_includes_initialized_submodules(tmp_path):
    sub = make_repo(tmp_path / "sub", {"inner/__manifest__.py": manifest()})
    parent = make_repo(tmp_path / "parent", {"top/__manifest__.py": manifest()})
    git(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "internal")
    sha = commit_all(parent, "add submodule")

    warnings = export_tree(parent, sha, tmp_path / "out")

    assert warnings == []
    assert (tmp_path / "out/top/__manifest__.py").exists()
    assert (tmp_path / "out/internal/inner/__manifest__.py").exists()


def test_export_tree_warns_about_uninitialized_submodule(tmp_path):
    sub = make_repo(tmp_path / "sub", {"inner/__manifest__.py": manifest()})
    parent = make_repo(tmp_path / "parent", {"top/__manifest__.py": manifest()})
    git(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "internal")
    commit_all(parent, "add submodule")
    git(tmp_path, "clone", "-q", str(parent), "clone")  # no --recurse-submodules
    clone = tmp_path / "clone"

    warnings = export_tree(clone, rev_parse(clone, "HEAD"), tmp_path / "out")

    assert len(warnings) == 1 and "internal is not initialized" in warnings[0]
    assert (tmp_path / "out/top/__manifest__.py").exists()


def test_content_key_ignores_top_level_files_but_not_modules(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest(), "README.md": "x"})
    k1 = content_key(repo, rev_parse(repo, "HEAD"))
    write_files(repo, {"README.md": "changed"})
    k2 = content_key(repo, commit_all(repo, "readme"))
    write_files(repo, {"a/models.py": "1"})
    k3 = content_key(repo, commit_all(repo, "module"))
    assert k1 == k2 != k3


def test_show_file_reads_a_file_at_a_ref(tmp_path):
    repo = make_repo(tmp_path / "r", {"requirements.txt": "\npolib==1.1.1\n"})
    write_files(repo, {"requirements.txt": "changed\n"})  # the working tree does not matter
    assert show_file(repo, "HEAD", "requirements.txt") == "\npolib==1.1.1\n"
    assert show_file(repo, "HEAD", "missing.txt") is None
    assert show_file(repo, "origin/nowhere", "requirements.txt") is None
