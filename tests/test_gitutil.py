import os
import time

import pytest

from odoo_ci.errors import GitError, GitTimeout
from odoo_ci.gitutil import (
    auth_hint,
    changed_paths,
    content_key,
    export_tree,
    fetch,
    ls_remote,
    merge_base,
    remote_env,
    remote_urls,
    remotes,
    rev_parse,
    show_file,
    tracked_dirs,
    untracked_files,
    upstream_status,
)
from tests.helpers import (add_origin, commit_all, fake_ssh, git, make_repo, manifest, ssh_clone, with_ssh,
                           write_files)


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


def test_a_low_priority_export_runs_niced(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "repo", {"a/__manifest__.py": manifest()})
    sha = git(repo, "rev-parse", "HEAD")
    bin_dir = tmp_path / "bin"  # a `git` that logs its niceness, then runs the real one
    bin_dir.mkdir()
    log = tmp_path / "nice.log"
    wrapper = bin_dir / "git"
    wrapper.write_text(f"#!/bin/sh\nnice >> {log}\nPATH={os.environ['PATH']} exec git \"$@\"\n")
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    export_tree(repo, sha, tmp_path / "out", low_priority=True)
    export_tree(repo, sha, tmp_path / "out2")

    niced = log.read_text().split()
    assert niced[0] == "19" and niced[-1] == "0"
    assert (tmp_path / "out/a/__manifest__.py").exists()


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


def test_remote_env_never_prompts_and_keeps_the_users_ssh_command(tmp_path):
    repo = make_repo(tmp_path / "r", {"f": "1"})
    env = remote_env(repo, {"PATH": "/bin", "GIT_ASKPASS": "/usr/bin/ksshaskpass"})
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_ASKPASS"] == "" and env["SSH_ASKPASS"] == ""
    assert env["GIT_SSH_COMMAND"] == "ssh -o BatchMode=yes -o ConnectTimeout=20" and env["PATH"] == "/bin"
    assert remote_env(repo, {"GIT_SSH_COMMAND": "ssh -i ~/.ssh/work"})["GIT_SSH_COMMAND"] == \
        "ssh -i ~/.ssh/work -o BatchMode=yes -o ConnectTimeout=20"
    git(repo, "config", "core.sshCommand", "ssh -i ~/.ssh/client")
    assert remote_env(repo, {})["GIT_SSH_COMMAND"].startswith("ssh -i ~/.ssh/client -o BatchMode=yes")
    assert remote_env(repo, {"GIT_SSH_COMMAND": "mine"})["GIT_SSH_COMMAND"].startswith("mine -o")
    assert remote_env(repo, {"LC_ALL": "de_DE.UTF-8"})["LC_ALL"] == "C"  # git's messages stay English


def test_fetch_passes_the_fail_fast_options_to_ssh(tmp_path):
    clone = ssh_clone(tmp_path)
    fetch(clone, "origin/main", environ=with_ssh(fake_ssh(tmp_path, 'exec bash -c "$CMD"')))
    assert "-o BatchMode=yes -o ConnectTimeout=20" in (tmp_path / "ssh.log").read_text()


def test_a_prompting_remote_fails_at_once_with_the_agent_hint(tmp_path):
    clone = ssh_clone(tmp_path)
    # a prompt would read the terminal: the fetch has none (new session), so opening it fails
    ssh = fake_ssh(tmp_path, 'read -r answer </dev/tty 2>/dev/null || '
                             '{ echo "git@github.com: Permission denied (publickey)." >&2; exit 255; }')
    start = time.monotonic()
    with pytest.raises(GitError) as info:
        fetch(clone, "origin/main", timeout=30, environ=with_ssh(ssh))
    assert time.monotonic() - start < 10
    assert str(info.value) == "git@github.com: Permission denied (publickey)."
    assert "the daemon has no SSH agent" in info.value.hint and "odoo-ci daemon stop" in info.value.hint


def test_a_silent_remote_times_out_and_leaves_no_process_behind(tmp_path):
    clone = ssh_clone(tmp_path)
    start = time.monotonic()
    with pytest.raises(GitTimeout, match="timed out after 0.025 min"):
        fetch(clone, "origin/main", timeout=1.5, environ=with_ssh(fake_ssh(tmp_path, "sleep 60")))
    assert time.monotonic() - start < 8  # the sleeping ssh child holds git's pipes: it must be killed too


def test_a_timeout_carries_a_hint_naming_the_config_key_and_the_manual_fetch(tmp_path):
    clone = ssh_clone(tmp_path)
    with pytest.raises(GitTimeout) as info:
        fetch(clone, "origin/main", timeout=1.5, environ=with_ssh(fake_ssh(tmp_path, "sleep 60")))
    assert str(info.value) == "timed out after 0.025 min"
    assert info.value.hint == ("raise fetch_timeout_minutes in [general] of the odoo-ci config, or run "
                               f"`git -C {clone} fetch origin main` once yourself")


def test_a_timeout_sends_sigterm_first_so_ssh_can_clean_up(tmp_path):
    clone = ssh_clone(tmp_path)
    marker = tmp_path / "got-term"
    ssh = fake_ssh(tmp_path, f"trap 'echo term > {marker}; exit 0' TERM\nsleep 60 &\nwait")
    with pytest.raises(GitTimeout):
        fetch(clone, "origin/main", timeout=1.5, environ=with_ssh(ssh))
    assert marker.exists()


@pytest.mark.parametrize("stderr, environ, daemon, expected", [
    ("Permission denied (publickey).", {}, True, "the daemon has no SSH agent"),
    ("Permission denied (publickey).", {"SSH_AUTH_SOCK": "/s"}, True, "could not authenticate without a prompt"),
    ("fatal: could not read Username for 'https://github.com': terminal prompts disabled", {"SSH_AUTH_SOCK": "/s"},
     True, "could not authenticate without a prompt"),
    ("Host key verification failed.", {}, True, "host key"),
    ("fatal: couldn't find remote ref 18.0", {}, True, None),
    ("Permission denied (publickey).", {}, False, "this shell has no SSH agent"),
    ("Permission denied (publickey).", {"SSH_AUTH_SOCK": "/s"}, False, "in this shell"),
])
def test_auth_hint(stderr, environ, daemon, expected):
    hint = auth_hint(stderr, environ, daemon)
    assert hint is None if expected is None else expected in hint


def test_ls_remote_finds_only_the_exact_branch_and_writes_nothing(tmp_path):
    repo = make_repo(tmp_path / "r", {"f": "1"})
    add_origin(repo, tmp_path / "o.git", ["18.0", "dev/17.0"])
    (repo / ".git" / "FETCH_HEAD").unlink(missing_ok=True)  # add_origin's own fetch wrote it
    refs = git(repo, "for-each-ref")
    assert ls_remote(repo, "origin/18.0") is True
    assert ls_remote(repo, "origin/17.0") is False          # dev/17.0 only tail-matches
    assert git(repo, "for-each-ref") == refs and not (repo / ".git" / "FETCH_HEAD").exists()
    assert remotes(repo) == ["origin"]


def test_ls_remote_never_prompts_and_its_hint_is_about_this_shell(tmp_path):
    clone = ssh_clone(tmp_path)
    ssh = fake_ssh(tmp_path, 'read -r answer </dev/tty 2>/dev/null || '
                             '{ echo "git@github.com: Permission denied (publickey)." >&2; exit 255; }')
    start = time.monotonic()
    with pytest.raises(GitError) as info:
        ls_remote(clone, "origin/main", environ=with_ssh(ssh))
    assert time.monotonic() - start < 10
    assert str(info.value) == "git@github.com: Permission denied (publickey)."
    assert "this shell has no SSH agent" in info.value.hint and "daemon" not in info.value.hint
    assert "-o BatchMode=yes -o ConnectTimeout=20" in (tmp_path / "ssh.log").read_text()


def test_a_silent_remote_times_out_in_ls_remote(tmp_path):
    clone = ssh_clone(tmp_path)
    start = time.monotonic()
    with pytest.raises(GitTimeout, match="no answer in 1.5 s"):
        ls_remote(clone, "origin/main", timeout=1.5, environ=with_ssh(fake_ssh(tmp_path, "sleep 60")))
    assert time.monotonic() - start < 8


def test_remote_urls_maps_names_to_fetch_urls(tmp_path):
    repo = make_repo(tmp_path / "r", {"f": "1"})
    assert remote_urls(repo) == {}
    git(repo, "remote", "add", "origin", "git@github.com:me/odoo.git")
    git(repo, "remote", "add", "odoo", "https://github.com/odoo/odoo.git")
    assert remote_urls(repo) == {"origin": "git@github.com:me/odoo.git", "odoo": "https://github.com/odoo/odoo.git"}
