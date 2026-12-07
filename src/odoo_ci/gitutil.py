"""Thin wrappers around the git CLI.

Never modifies a working tree: read-only commands, `fetch` and `archive` only.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import shlex
import signal
import subprocess
import threading
import time
from collections.abc import Mapping
from pathlib import Path

from .errors import GitError, GitTimeout
from .priority import low_priority_prefix


def git(repo: Path, *args: str, check: bool = True) -> str:
    # binary or non-UTF-8 content (fonts, images, legacy files) must not crash a caller
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed in {repo}: {proc.stderr.strip()}")
    return proc.stdout.strip()


def show_file(repo: Path, ref: str, path: str) -> str | None:
    """The content of `path` at `ref` (unstripped), or None when the ref or the file does not exist."""
    proc = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{path}"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=False)
    return proc.stdout if proc.returncode == 0 else None


def repo_root(path: Path) -> Path:
    try:
        return Path(git(path, "rev-parse", "--show-toplevel"))
    except GitError as e:
        raise GitError(f"{path} is not inside a git repository",
                       hint="run odoo-ci inside a client repo, or pass --repo PATH") from e


def rev_parse(repo: Path, ref: str) -> str | None:
    out = git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    return out or None


def current_branch(repo: Path) -> str | None:
    out = git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    return out or None


def merge_base(repo: Path, a: str, b: str) -> str:
    return git(repo, "merge-base", a, b)


def is_dirty(repo: Path) -> bool:
    return bool(git(repo, "status", "--porcelain"))


def changed_paths(repo: Path, base_sha: str, head: str | None = None) -> list[str]:
    """Paths differing between `base_sha` and the working tree, untracked files included;
    with `head`, between `base_sha` and that commit (the working tree plays no part).

    Bytecode is ignored: running Odoo from the working tree writes __pycache__ into it.
    """
    if head is not None:
        tracked = _nul_split(git(repo, "diff", "--name-only", "-z", "--no-renames", base_sha, head))
        untracked = []
    else:
        tracked = _nul_split(git(repo, "diff", "--name-only", "-z", "--no-renames", base_sha))  # a move changes both sides
        untracked = _nul_split(git(repo, "ls-files", "-z", "--others", "--exclude-standard"))
    return sorted({p for p in tracked + untracked
                   if p and "__pycache__" not in p.split("/") and not p.endswith(".pyc")})


def _nul_split(out: str) -> list[str]:
    return [p for p in out.split("\0") if p]


def untracked_files(repo: Path, pathspecs: list[str]) -> tuple[list[str], list[str]]:
    """(untracked, ignored) files under `pathspecs`, relative to the repo root, sorted."""
    if not pathspecs:  # no pathspec would mean the whole repo
        return [], []
    untracked = git(repo, "ls-files", "-z", "--others", "--exclude-standard", "--", *pathspecs)
    ignored = git(repo, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", *pathspecs)
    return sorted(_nul_split(untracked)), sorted(_nul_split(ignored))


def tracked_files(repo: Path, pathspecs: list[str]) -> list[str]:
    """Committed (indexed) files under `pathspecs`, relative to the repo root."""
    if not pathspecs:
        return []
    return sorted(_nul_split(git(repo, "ls-files", "-z", "--", *pathspecs)))


def export_ignored(repo: Path, paths: list[str]) -> set[str]:
    """Which of `paths` (files) and of their folders `git archive` leaves out: `export-ignore` set on the
    file or on a folder above it, as the committed .gitattributes says (runbot exports the commit with
    `git archive`, so it never sees them). Folders are returned with a trailing `/`."""
    if not paths:
        return set()
    folders = {"/".join(p.split("/")[:i]) for p in paths for i in range(1, p.count("/") + 1)}
    asked = sorted(folders) + sorted(paths)
    proc = subprocess.run(["git", "-C", str(repo), "check-attr", "-z", "--stdin", "--source", "HEAD",
                           "export-ignore"], input="\0".join(asked) + "\0", capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise GitError(f"git check-attr failed in {repo}: {proc.stderr.strip()}")
    fields = proc.stdout.split("\0")
    on = {fields[i] for i in range(0, len(fields) - 2, 3) if fields[i + 2] == "set"}
    out = {f"{f}/" for f in folders if f in on}
    for path in paths:
        parents = ["/".join(path.split("/")[:i]) for i in range(1, path.count("/") + 1)]
        if path in on or any(parent in on for parent in parents):
            out.add(path)
    return out


def upstream_status(repo: Path) -> dict | None:
    """How far HEAD is from the branch runbot builds, from local refs only (no fetch).

    Runbot builds the branch of the same name: `origin/<branch>`, else an upstream (`@{u}`) of
    that name on another remote. `git checkout -b feat origin/18.0` sets `@{u}` to the base
    branch, which runbot does not build for `feat`. None on a detached HEAD; `ref` None when
    the branch was never pushed.
    """
    branch = current_branch(repo)
    if branch is None:
        return None
    ref = None
    if rev_parse(repo, f"refs/remotes/origin/{branch}") is not None:
        ref = f"origin/{branch}"
    else:
        upstream = git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", check=False)
        if upstream.partition("/")[2] == branch and rev_parse(repo, upstream) is not None:
            ref = upstream
    counts = git(repo, "rev-list", "--left-right", "--count", f"{ref}...HEAD", check=False).split() if ref else []
    if len(counts) != 2:
        return {"ref": None, "ahead": None, "behind": None}
    behind, ahead = (int(n) for n in counts)
    return {"ref": ref, "ahead": ahead, "behind": behind}


def tracked_dirs(repo: Path) -> tuple[frozenset[str], frozenset[str]]:
    """(folders holding tracked entries, submodule paths) of the index, relative POSIX paths."""
    dirs: set[str] = set()
    gitlinks: set[str] = set()
    for entry in _nul_split(git(repo, "ls-files", "-z", "--stage")):
        meta, path = entry.split("\t", 1)
        if meta.split()[0] == "160000":
            gitlinks.add(path)
        parts = path.split("/")
        dirs.update("/".join(parts[:i]) for i in range(1, len(parts)))
    return frozenset(dirs), frozenset(gitlinks)


def submodules(repo: Path, sha: str) -> list[tuple[str, str]]:
    subs = []
    for line in git(repo, "ls-tree", "-r", sha).splitlines():
        meta, path = line.split("\t", 1)
        _mode, kind, obj = meta.split()
        if kind == "commit":
            subs.append((path, obj))
    return subs


def export_tree(repo: Path, sha: str, dest: Path, low_priority: bool = False) -> list[str]:
    """Write the files of `repo` at `sha` (and its submodules) into `dest`. Returns warnings.
    `low_priority`: git and tar run niced (the background lane's and the fetcher's exports)."""
    prefix = low_priority_prefix() if low_priority else []
    dest.mkdir(parents=True, exist_ok=True)
    archive = subprocess.Popen([*prefix, "git", "-C", str(repo), "archive", "--format=tar", sha],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    untar = subprocess.run([*prefix, "tar", "-x", "-C", str(dest)], stdin=archive.stdout, capture_output=True)
    archive.stdout.close()
    err = archive.stderr.read().decode().strip()
    archive.wait()
    if archive.returncode or untar.returncode:
        raise GitError(f"exporting {repo}@{sha[:12]} failed: {err or untar.stderr.decode().strip()}")

    warnings: list[str] = []
    for path, sub_sha in submodules(repo, sha):
        sub_repo = repo / path
        if not (sub_repo / ".git").exists():
            warnings.append(f"submodule {path} is not initialized in {repo}; "
                            "its modules are not available")
            continue
        if rev_parse(sub_repo, sub_sha) is None:
            warnings.append(f"submodule {path} commit {sub_sha[:12]} is missing locally "
                            f"(run `git submodule update` in {repo})")
            continue
        warnings += export_tree(sub_repo, sub_sha, dest / path, low_priority)
    return warnings


def remote_env(repo: Path, environ: Mapping[str, str]) -> dict[str, str]:
    """`environ` set up so a git call to a remote fails instead of prompting: no terminal or askpass
    prompts, and ssh in batch mode with a connect timeout (added to the user's ssh command, if any).
    `LC_ALL=C` keeps git's messages English, which the failure hints match on."""
    base = environ.get("GIT_SSH_COMMAND") or git(repo, "config", "--get", "core.sshCommand", check=False)
    if not base:
        base = shlex.quote(environ["GIT_SSH"]) if environ.get("GIT_SSH") else "ssh"
    return {**environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS": "", "LC_ALL": "C",
            "GIT_SSH_COMMAND": f"{base} -o BatchMode=yes -o ConnectTimeout=20"}


def auth_hint(stderr: str, environ: Mapping[str, str], daemon: bool = True) -> str | None:
    """What to do about an authentication failure in git's `stderr`, None for any other failure.
    `daemon` says whose environment failed: the daemon's, or the shell this process runs in."""
    if "Permission denied (publickey" in stderr and "SSH_AUTH_SOCK" not in environ:
        if not daemon:
            return "this shell has no SSH agent: start one and `ssh-add` your key, then check `ssh -T git@github.com`"
        return ("the daemon has no SSH agent; restart it from a shell where `ssh -T git@github.com` works "
                "(`odoo-ci daemon stop`)")
    if any(s in stderr for s in ("Permission denied (publickey", "terminal prompts disabled",
                                 "could not read Username", "Authentication failed")):
        if not daemon:
            return ("git could not authenticate without a prompt: check `ssh -T git@github.com` (or your HTTPS "
                    "credentials) in this shell")
        return ("git could not authenticate without a prompt: check `ssh -T git@github.com` (or your HTTPS "
                "credentials) in the shell that starts the daemon, then `odoo-ci daemon stop`")
    if "Host key verification failed" in stderr:
        return "the remote's host key is not known yet: run `ssh -T git@github.com` once in a shell to accept it"
    return None


_FETCH_BOILERPLATE = ("fatal: Could not read from remote repository.",
                      "Please make sure you have the correct access rights", "and the repository exists.")


def _stop_group(proc: subprocess.Popen) -> None:
    """SIGTERM to git's process group (ssh cleans up), SIGKILL after 3 s if git is still there; reap it."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)  # also reaches a child that outlived git
    except ProcessLookupError:
        pass
    proc.communicate()


_running: set[subprocess.Popen] = set()  # remote git calls in flight, each in its own session
_running_lock = threading.Lock()
_stopping = False  # set by stop_remote_git: the daemon is stopping


def stop_remote_git(grace: float = 3) -> None:
    """The daemon is stopping: end every remote git call in flight and start no new one. Each runs in
    its own session, so it would outlive the daemon. SIGTERM to each group (ssh cleans up), SIGKILL
    after `grace` s; the calling threads reap their git and see it fail."""
    global _stopping
    with _running_lock:
        _stopping = True
        procs = list(_running)
    for proc in procs:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while any(proc.poll() is None for proc in procs) and time.monotonic() < deadline:
        time.sleep(0.05)
    for proc in procs:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)  # also reaches a child that outlived git


def _remote_git(repo: Path, args: list[str], timeout: float | None, environ: Mapping[str, str]) -> tuple[int, str]:
    """(returncode, stderr) of `git -C repo *args`, which talks to a remote and so must never prompt.
    After `timeout` seconds git and its children (ssh) are killed and subprocess.TimeoutExpired is raised."""
    env = remote_env(repo, environ)
    with _running_lock:  # a call starting while the daemon stops is either refused or seen by stop_remote_git
        if _stopping:
            raise GitError(f"git {args[0]} not started: odoo-ci is stopping")
        proc = subprocess.Popen(["git", "-C", str(repo), *args],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace", env=env,
                                start_new_session=True)  # own process group: a timeout kills ssh too
        _running.add(proc)
    try:
        _, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop_group(proc)
        raise
    finally:
        with _running_lock:
            _running.discard(proc)
    return proc.returncode, stderr


def _git_reason(stderr: str, fallback: str) -> str:
    """The cause in a failed remote read: the last line of `stderr` that is not git's boilerplate."""
    lines = [line for line in stderr.splitlines() if line.strip() and line.strip() not in _FETCH_BOILERPLATE]
    return lines[-1].strip() if lines else fallback


def fetch(repo: Path, ref: str, timeout: float | None = None,
          environ: Mapping[str, str] | None = None) -> None:
    """`fetch(repo, "origin/18.0")` runs `git fetch origin 18.0`: remote-tracking refs only.

    Never prompts. After `timeout` seconds git and its children (ssh) are killed and GitTimeout is raised."""
    remote, _, branch = ref.partition("/")
    if not branch:
        raise GitError(f"{ref!r} is not a remote branch like origin/18.0")
    environ = os.environ if environ is None else environ
    try:
        code, stderr = _remote_git(repo, ["fetch", "--quiet", remote, branch], timeout, environ)
    except subprocess.TimeoutExpired:
        raise GitTimeout(f"timed out after {timeout / 60:g} min",
                         hint="raise fetch_timeout_minutes in [general] of the odoo-ci config, or run "
                              f"`git -C {repo} fetch {remote} {branch}` once yourself") from None
    if code != 0:
        raise GitError(_git_reason(stderr, f"git fetch failed (exit {code})"), hint=auth_hint(stderr, environ))


def ls_remote(repo: Path, ref: str, timeout: float = 20, environ: Mapping[str, str] | None = None) -> bool:
    """Whether the remote of `ref` ("origin/18.0") has that branch. Asks, writes nothing (no ref, no FETCH_HEAD).

    Never prompts. GitError when the remote cannot be read, GitTimeout when it does not answer in `timeout` s."""
    remote, _, branch = ref.partition("/")
    if not branch:
        raise GitError(f"{ref!r} is not a remote branch like origin/18.0")
    environ = os.environ if environ is None else environ
    try:  # a full ref pattern: `--heads <branch>` would also match dev/<branch>
        code, stderr = _remote_git(repo, ["ls-remote", "--exit-code", remote, f"refs/heads/{branch}"],
                                   timeout, environ)
    except subprocess.TimeoutExpired:
        raise GitTimeout(f"no answer in {timeout:g} s",
                         hint=f"check the network and the remote's URL (`git -C {repo} remote -v`), "
                              f"then `git -C {repo} ls-remote {remote}` in this shell") from None
    if code == 0:
        return True
    if code == 2:  # the remote answered, without that branch
        return False
    raise GitError(_git_reason(stderr, f"git ls-remote failed (exit {code})"),
                   hint=auth_hint(stderr, environ, daemon=False))


def remotes(repo: Path) -> list[str]:
    return git(repo, "remote").splitlines()


def remote_urls(repo: Path) -> dict[str, str]:
    """Remote name -> fetch URL; {} when there is none."""
    urls: dict[str, str] = {}
    for line in git(repo, "config", "--get-regexp", r"^remote\..*\.url$", check=False).splitlines():
        key, _, url = line.partition(" ")
        urls[key[len("remote."):-len(".url")]] = url.strip()
    return urls


def content_key(repo: Path, sha: str) -> str:
    """Hash of top-level directories and submodule pointers at `sha` (top-level files ignored)."""
    entries = [line for line in git(repo, "ls-tree", sha).splitlines()
               if line.split()[1] in ("tree", "commit")]
    return hashlib.sha256("\n".join(entries).encode()).hexdigest()[:16]
