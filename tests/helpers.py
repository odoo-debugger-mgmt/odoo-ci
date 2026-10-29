"""Builders for throwaway git repos and configs used across tests."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from odoo_ci.config import Config, PostgresConfig, VersionConfig


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return proc.stdout.strip()


def write_files(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def commit_all(repo: Path, msg: str) -> str:
    git(repo, "add", "-A")
    git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


def make_repo(path: Path, files: dict[str, str], branch: str = "main") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", branch)
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "user.name", "test")
    write_files(path, files)
    commit_all(path, "initial")
    return path


def uninit_clone(tmp_path: Path, files: dict[str, str], sub_files: dict[str, str],
                 sub_path: str = "psae-internal", branch: str = "main") -> Path:
    """A clone of a repo (`files`, on `branch`) whose submodule at `sub_path` (`sub_files`) is not
    initialized: `git clone` without --recurse-submodules leaves its folder empty."""
    sub = make_repo(tmp_path / "sub", sub_files)
    parent = make_repo(tmp_path / "parent", files, branch=branch)
    git(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), sub_path)
    commit_all(parent, "add submodule")
    git(tmp_path, "clone", "-q", str(parent), "clone")
    return tmp_path / "clone"


def add_origin(repo: Path, bare: Path, branches: list[str]) -> None:
    """Create a bare `origin` for `repo` and push HEAD to each of `branches`."""
    git(bare.parent, "init", "-q", "--bare", bare.name)
    git(repo, "remote", "add", "origin", str(bare))
    for branch in branches:
        git(repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    git(repo, "fetch", "-q", "origin")


def manifest(**fields) -> str:
    data = {"name": "Test", "version": "1.0", "depends": ["base"]}
    data.update(fields)
    return repr(data)


def make_config(data_dir: Path, versions: dict[str, VersionConfig] | None = None, **overrides) -> Config:
    values = dict(
        data_dir=data_dir,
        workers=2,
        daemon_port=18975,
        http_port_base=28069,
        run_timeout=3600,
        max_templates=3,
        fetch_interval_hours=24,
        postgres=PostgresConfig(),
        versions=versions or {},
    )
    values.update(overrides)
    return Config(**values)


def build_client_repo(tmp: Path, fixtures_dir: Path, version: str) -> Path:
    """A client repo holding the fixture modules, with origin/staging at HEAD."""
    files = {}
    addons = fixtures_dir / "addons"
    for path in addons.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            files[str(path.relative_to(addons))] = path.read_text()
    repo = make_repo(tmp / "psae-fixture", files, branch=f"{version}-fixture")
    add_origin(repo, tmp / "psae-fixture-origin.git", ["staging"])
    return repo


def fake_ssh(tmp_path, body: str) -> str:
    """A GIT_SSH_COMMAND that logs its arguments, then runs `body` (bash); `$CMD` is git's remote command."""
    script = tmp_path / "fakessh"
    script.write_text(f'#!/bin/bash\necho "$@" >> {tmp_path}/ssh.log\nCMD="${{@: -1}}"\n{body}\n')
    script.chmod(0o755)
    return str(script)


def with_ssh(ssh: str) -> dict[str, str]:
    """This environment (PATH for git and the script) with `ssh` as the ssh command and no SSH agent."""
    keep = {k: v for k, v in os.environ.items() if k not in ("SSH_AUTH_SOCK", "GIT_SSH_COMMAND", "GIT_SSH")}
    return {**keep, "GIT_SSH_COMMAND": ssh}


def ssh_clone(tmp_path):
    """A clone whose origin is `fake:<bare>` (an ssh-style URL), and the bare repo."""
    src = make_repo(tmp_path / "src", {"f": "1"})
    add_origin(src, tmp_path / "o.git", ["main"])
    git(tmp_path, "clone", "-q", str(tmp_path / "o.git"), "clone")
    git(tmp_path / "clone", "remote", "set-url", "origin", f"fake:{tmp_path / 'o.git'}")
    return tmp_path / "clone"
