import os
import stat
import subprocess

import pytest

from odoo_ci.errors import ProjectError
from odoo_ci.hooks import HOOK_SCRIPT, MARKER, hooks_dir, install_hook, uninstall_hook
from tests.helpers import git, make_repo


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "psae-x", {"README.md": "x\n"}, branch="18.0-x")


def test_install_writes_an_executable_hook(repo):
    path = install_hook(repo)

    assert path == repo / ".git" / "hooks" / "pre-push"
    assert stat.S_IMODE(path.stat().st_mode) == 0o755
    text = path.read_text()
    assert MARKER in text and "odoo-ci hook run" in text


def test_install_refuses_a_foreign_hook_and_backs_it_up_with_force(repo):
    foreign = hooks_dir(repo) / "pre-push"
    foreign.parent.mkdir(parents=True, exist_ok=True)
    foreign.write_text("#!/bin/sh\necho mine\n")

    with pytest.raises(ProjectError, match="pre-push"):
        install_hook(repo)
    assert foreign.read_text() == "#!/bin/sh\necho mine\n"

    install_hook(repo, force=True)
    assert MARKER in foreign.read_text()
    assert (foreign.parent / "pre-push.odoo-ci-backup").read_text() == "#!/bin/sh\necho mine\n"
    assert install_hook(repo) == foreign  # our own hook is replaced without --force


def test_install_honours_core_hooks_path(repo):
    git(repo, "config", "core.hooksPath", ".githooks")

    path = install_hook(repo)

    assert path == repo / ".githooks" / "pre-push"


def test_uninstall_removes_only_odoo_cis_hook(repo):
    assert uninstall_hook(repo) is False
    path = install_hook(repo)
    assert uninstall_hook(repo) is True and not path.exists()
    path.write_text("#!/bin/sh\necho mine\n")
    assert uninstall_hook(repo) is False and path.exists()


def test_hook_script_is_posix(tmp_path):
    script = tmp_path / "pre-push"
    script.write_text(HOOK_SCRIPT)
    assert subprocess.run(["sh", "-n", str(script)], capture_output=True).returncode == 0
    assert HOOK_SCRIPT.startswith("#!/bin/sh\n") and "[[" not in HOOK_SCRIPT


from odoo_ci.hooks import decide, read_push_refs  # noqa: E402


def run(status, **labels):
    return {"id": 7, "status": status, "labels": labels}


@pytest.mark.parametrize("given, mode, expected", [
    (run("passed"), "block", "pass"),
    (run("failed", baseline=2), "block", "pass"),
    (run("failed", new=1), "block", "block"),
    (run("failed", new=1), "warn", "warn"),
    (run("failed", changed=1, baseline=1), "block", "block"),
    (run("failed", unlabelled=1), "block", "block"),
    ({**run("error"), "counts": {"error": 1}}, "block", "block"),  # e.g. an install failure: the code
    ({**run("error"), "counts": {"error": 1}}, "warn", "warn"),
    (run("error"), "block", "warn"),  # no failing result: odoo-ci itself failed, never a reason to block
    (run("cancelled"), "block", "warn"),
])
def test_decide(given, mode, expected):
    decision, reason = decide(given, mode)
    assert decision == expected and reason


HEAD = "a" * 40
ZERO = "0" * 40


def test_read_push_refs():
    assert read_push_refs(f"refs/heads/x {HEAD} refs/heads/x {'b' * 40}\n", HEAD) == (True, None)
    assert read_push_refs(f"refs/heads/x {ZERO} refs/heads/x {'b' * 40}\n", HEAD) == (False, None)  # a deletion
    assert read_push_refs("", HEAD) == (False, None)
    run_it, note = read_push_refs(f"refs/heads/y {'c' * 40} refs/heads/y {ZERO}\n", HEAD)
    assert run_it and "HEAD" in note  # pushing another ref: HEAD is what gets tested


def test_a_hook_under_git_passes_no_git_environment_on(repo, tmp_path):
    """git sets GIT_DIR for hooks in a linked worktree; the daemon `hook run` may start must not
    inherit it (its git calls would all go to that repo)."""
    from tests.helpers import add_origin

    add_origin(repo, tmp_path / "origin.git", ["staging"])
    worktree = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", str(worktree), "-b", "18.0-wt")
    install_hook(worktree)
    shim = tmp_path / "bin" / "odoo-ci"
    shim.parent.mkdir()
    shim.write_text(f"#!/bin/sh\nenv > {tmp_path / 'env.txt'}\necho \"$@\" > {tmp_path / 'args.txt'}\n")
    shim.chmod(0o755)
    env = {**os.environ, "PATH": f"{shim.parent}:{os.environ['PATH']}"}
    subprocess.run(["git", "-C", str(worktree), "push", "-q", "origin", "HEAD:refs/heads/x"], env=env, check=True,
                   capture_output=True)

    seen = (tmp_path / "env.txt").read_text()
    assert "GIT_DIR=" not in seen and "GIT_INDEX_FILE=" not in seen
    assert (tmp_path / "args.txt").read_text().split() == ["hook", "run", "--repo", str(worktree)]


def test_daemon_environment_drops_git_repository_variables():
    from odoo_ci.client import daemon_env

    env = daemon_env({"PATH": "/bin", "GIT_DIR": "/r/.git/worktrees/wt", "GIT_INDEX_FILE": "i",
                      "GIT_WORK_TREE": "/r", "GIT_PREFIX": "sub/", "GIT_SSH_COMMAND": "ssh -i k"})
    assert env == {"PATH": "/bin", "GIT_SSH_COMMAND": "ssh -i k"}


def test_install_force_replaces_a_symlinked_hook_without_writing_through_it(repo):
    target = repo / "scripts" / "pre-push"
    target.parent.mkdir()
    target.write_text("#!/bin/sh\necho team hook\n")
    link = hooks_dir(repo) / "pre-push"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)

    install_hook(repo, force=True)

    assert target.read_text() == "#!/bin/sh\necho team hook\n"
    assert not link.is_symlink() and MARKER in link.read_text()


def test_a_global_hooks_path_needs_force(repo, tmp_path, monkeypatch):
    global_config = tmp_path / "gitconfig"
    global_config.write_text(f"[core]\n\thooksPath = {tmp_path / 'global-hooks'}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))

    with pytest.raises(ProjectError, match="every repository"):
        install_hook(repo)
    assert install_hook(repo, force=True) == tmp_path / "global-hooks" / "pre-push"


def test_uninstall_puts_the_saved_hook_back(repo):
    foreign = hooks_dir(repo) / "pre-push"
    foreign.parent.mkdir(parents=True, exist_ok=True)
    foreign.write_text("#!/bin/sh\necho mine\n")
    install_hook(repo, force=True)

    assert uninstall_hook(repo) is True
    assert foreign.read_text() == "#!/bin/sh\necho mine\n"
    assert not (foreign.parent / "pre-push.odoo-ci-backup").exists()


def test_the_restored_hook_stays_executable(repo):
    foreign = hooks_dir(repo) / "pre-push"
    foreign.parent.mkdir(parents=True, exist_ok=True)
    foreign.write_text("#!/bin/sh\necho mine\n")
    foreign.chmod(0o755)
    install_hook(repo, force=True)
    uninstall_hook(repo)
    assert os.access(foreign, os.X_OK)
