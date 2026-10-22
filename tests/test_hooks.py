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
