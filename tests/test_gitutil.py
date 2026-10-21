from odoo_ci.gitutil import (
    changed_paths,
    content_key,
    export_tree,
    fetch,
    merge_base,
    rev_parse,
    show_file,
    tracked_dirs,
    untracked_files,
    upstream_status,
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


def test_changed_paths_keep_unusual_file_names(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest()})
    base = rev_parse(repo, "HEAD")
    write_files(repo, {"a/données.xml": "1", 'a/say "hi".py': "2"})
    commit_all(repo, "odd names")
    head = rev_parse(repo, "HEAD")
    write_files(repo, {"a/new é.py": "3"})
    assert changed_paths(repo, base, head=head) == ["a/données.xml", 'a/say "hi".py']
    assert changed_paths(repo, base) == ["a/données.xml", "a/new é.py", 'a/say "hi".py']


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


def test_changed_paths_between_commits_ignore_the_working_tree(tmp_path):
    repo = make_repo(tmp_path / "r", {"m/__manifest__.py": manifest(), "m/a.py": "1", "m/b.py": "1"})
    base = rev_parse(repo, "HEAD")
    write_files(repo, {"m/a.py": "2"})
    head = commit_all(repo, "change a")
    write_files(repo, {"m/b.py": "2", "m/c.py": "3"})
    assert changed_paths(repo, base, head=head) == ["m/a.py"]


def test_untracked_files_splits_untracked_and_ignored(tmp_path):
    repo = make_repo(tmp_path / "r", {".gitignore": "*.csv\n", "m/__manifest__.py": manifest(),
                                      "n/__manifest__.py": manifest()})
    write_files(repo, {"m/x.txt": "", "n/y.txt": "", "docs/z.md": "", "m/d.csv": ""})
    assert untracked_files(repo, ["m/", "n/"]) == (["m/x.txt", "n/y.txt"], ["m/d.csv"])
    assert untracked_files(repo, []) == ([], [])


def test_untracked_files_lists_odd_names_verbatim(tmp_path):
    repo = make_repo(tmp_path / "r", {"m/__manifest__.py": manifest()})
    names = ["m/a b.xml", "m/é.txt", 'm/q"uote.txt']
    write_files(repo, {name: "" for name in names})
    assert untracked_files(repo, ["m/"]) == (sorted(names), [])


def _pushed(tmp_path, branch="main"):
    repo = make_repo(tmp_path / "r", {"m/__manifest__.py": manifest()}, branch=branch)
    add_origin(repo, tmp_path / "origin.git", [branch])
    return repo


def test_upstream_counts_commits_ahead_and_behind(tmp_path):
    repo = _pushed(tmp_path)
    git(repo, "branch", "-q", "--set-upstream-to=origin/main")
    commit_all(repo, "one")
    commit_all(repo, "two")
    assert upstream_status(repo) == {"ref": "origin/main", "ahead": 2, "behind": 0}

    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(other))
    git(other, "config", "user.email", "t@example.com")
    git(other, "config", "user.name", "t")
    commit_all(other, "theirs")
    git(other, "push", "-q", "origin", "HEAD:main")
    git(repo, "fetch", "-q", "origin")
    assert upstream_status(repo) == {"ref": "origin/main", "ahead": 2, "behind": 1}


def test_upstream_falls_back_to_origin_branch_without_tracking_config(tmp_path):
    repo = _pushed(tmp_path)
    assert upstream_status(repo) == {"ref": "origin/main", "ahead": 0, "behind": 0}


def test_upstream_of_a_branch_never_pushed(tmp_path):
    repo = make_repo(tmp_path / "r", {"m/__manifest__.py": manifest()})
    assert upstream_status(repo) == {"ref": None, "ahead": None, "behind": None}


def test_upstream_whose_remote_branch_is_gone_falls_back(tmp_path):
    repo = _pushed(tmp_path, branch="feature")
    git(repo, "branch", "-q", "--set-upstream-to=origin/feature")
    git(repo, "update-ref", "-d", "refs/remotes/origin/feature")
    assert upstream_status(repo) == {"ref": None, "ahead": None, "behind": None}


def test_upstream_is_none_on_a_detached_head(tmp_path):
    repo = _pushed(tmp_path)
    git(repo, "checkout", "-q", "--detach")
    assert upstream_status(repo) is None


def test_tracked_dirs_lists_folders_and_submodules(tmp_path):
    sub = make_repo(tmp_path / "sub", {"inner/__manifest__.py": manifest()})
    repo = make_repo(tmp_path / "r", {"a/b/c.py": ""})
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "vendor/internal")
    commit_all(repo, "add submodule")
    write_files(repo, {"junk/x.py": ""})
    assert tracked_dirs(repo) == (frozenset({"a", "a/b", "vendor"}), frozenset({"vendor/internal"}))


def test_upstream_prefers_the_pushed_branch_over_the_base_branch_it_was_cut_from(tmp_path):
    repo = _pushed(tmp_path)
    git(repo, "checkout", "-q", "-b", "feat", "--track", "origin/main")  # git's default for checkout -b … origin/main
    commit_all(repo, "feature")
    assert upstream_status(repo) == {"ref": None, "ahead": None, "behind": None}  # feat never pushed
    git(repo, "push", "-q", "origin", "feat")  # without -u: @{u} stays origin/main
    git(repo, "fetch", "-q", "origin")
    assert upstream_status(repo) == {"ref": "origin/feat", "ahead": 0, "behind": 0}
