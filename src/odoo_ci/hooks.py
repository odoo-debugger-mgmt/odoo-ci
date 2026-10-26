"""The git pre-push hook: install/uninstall it, and decide whether a run lets a push go."""
from __future__ import annotations

import shutil
from pathlib import Path

from .errors import ProjectError
from .gitutil import git

MARKER = "# installed by odoo-ci"
HOOK_SCRIPT = f"""#!/bin/sh
{MARKER}: tests the commit being pushed (odoo-ci hook run).
# Skip once: git push --no-verify, or ODOOCI_HOOK=off git push. Remove: odoo-ci hook uninstall.
[ "${{ODOOCI_HOOK:-}}" = "off" ] && exit 0
if ! command -v odoo-ci >/dev/null 2>&1; then
    echo "odoo-ci is not on PATH: pre-push check skipped" >&2
    exit 0
fi
root=$(git rev-parse --show-toplevel) || exit 0
# git sets GIT_DIR for hooks in a linked worktree: do not hand it on to odoo-ci (and its daemon)
unset $(git rev-parse --local-env-vars)
exec odoo-ci hook run --repo "$root"
"""
BACKUP_SUFFIX = ".odoo-ci-backup"


def hooks_dir(repo: Path) -> Path:
    """Where git looks for hooks (`core.hooksPath` honoured)."""
    path = Path(git(repo, "rev-parse", "--git-path", "hooks"))
    return path if path.is_absolute() else repo / path


def _ours(path: Path) -> bool:
    return path.is_file() and not path.is_symlink() and MARKER in path.read_text(errors="replace")


def _shared_hooks_path(repo: Path) -> str | None:
    """The config file setting core.hooksPath when it is not the repository's own (global, system):
    a hook there is every repository's."""
    origin = git(repo, "config", "--show-origin", "--get", "core.hooksPath", check=False)
    if not origin.startswith("file:"):
        return None
    source = Path(origin[len("file:"):].split("\t", 1)[0])
    own = Path(git(repo, "rev-parse", "--git-path", "config"))
    own = own if own.is_absolute() else repo / own
    common = Path(git(repo, "rev-parse", "--git-common-dir"))
    common = common if common.is_absolute() else repo / common
    if not source.is_absolute():
        source = repo / source
    return None if source.resolve() in {own.resolve(), (common / "config").resolve(),
                                        (common / "config.worktree").resolve()} else str(source)


def install_hook(repo: Path, *, force: bool = False) -> Path:
    """Write the pre-push hook. A hook that is not odoo-ci's is kept unless `force`, which saves it
    beside as `pre-push.odoo-ci-backup` first."""
    path = hooks_dir(repo) / "pre-push"
    shared = _shared_hooks_path(repo)
    if shared and not force:
        raise ProjectError(f"core.hooksPath comes from {shared}: a hook there applies to every repository "
                           "using that config", hint="odoo-ci hook install --force to install it there anyway")
    if (path.exists() or path.is_symlink()) and not _ours(path):
        if not force:
            raise ProjectError(f"{path} exists and is not odoo-ci's",
                               hint="odoo-ci hook install --force (it keeps a copy as "
                                    f"pre-push{BACKUP_SUFFIX})")
        if path.exists():
            shutil.copy2(path, path.with_name(path.name + BACKUP_SUFFIX))  # with its mode: git skips a hook without +x
    if path.is_symlink():  # never write through a link into the file it points to
        path.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HOOK_SCRIPT)
    path.chmod(0o755)
    return path


def uninstall_hook(repo: Path) -> bool:
    """Remove odoo-ci's pre-push hook, putting back the hook `install --force` saved; any other hook
    stays. Whether one was removed."""
    path = hooks_dir(repo) / "pre-push"
    if not _ours(path):
        return False
    path.unlink()
    backup = path.with_name(path.name + BACKUP_SUFFIX)
    if backup.is_file():
        backup.rename(path)
    return True


ZERO_SHA = "0" * 40
MODES = ("warn", "block")


def read_push_refs(stdin_text: str, head: str) -> tuple[bool, str | None]:
    """From the refs git gives a pre-push hook (`<local ref> <local sha> <remote ref> <remote sha>`
    per line): whether to run, and a note when HEAD (what gets tested) is not what is pushed."""
    # the remote ref says what the push updates: a tag brings no code to test, a branch does
    pushed = [line.split()[1] for line in stdin_text.splitlines()
              if len(line.split()) == 4 and not line.split()[2].startswith("refs/tags/")]
    pushed = [sha for sha in pushed if sha != ZERO_SHA]  # deleting a remote branch pushes nothing
    if not pushed:
        return False, None
    if head in pushed:
        return True, None
    return True, "you push another commit than HEAD: odoo-ci tests HEAD"


def decide(run: dict, mode: str) -> tuple[str, str]:
    """`pass`, `warn` or `block` for a finished run, with why. With `mode` "warn" nothing blocks.
    Failures that are yours, or may be (`new`, `changed`, `unlabelled`), and a run in error
    block; failures of the base branch and warnings never do."""
    labels = run.get("labels") or {}
    status = run["status"]
    if status == "passed":
        return "pass", f"run {run['id']} passed"
    if status in ("cancelled", "aborted"):
        return "warn", f"run {run['id']} was {status}: nothing checked"
    if status == "error":
        counts = run.get("counts") or {}
        if not counts.get("fail") and not counts.get("error"):  # odoo-ci itself failed (PostgreSQL, sources)
            return "warn", f"run {run['id']} could not run (see odoo-ci status {run['id']}); not your code"
        problem = f"run {run['id']} could not run its tests (see odoo-ci status {run['id']})"
    else:
        mine = {key: labels.get(key, 0) for key in ("new", "changed", "unlabelled") if labels.get(key)}
        if not mine:
            return "pass", f"run {run['id']}: only failures of the base branch"
        problem = f"run {run['id']}: " + ", ".join(f"{n} {key}" for key, n in mine.items())
    return ("block" if mode == "block" else "warn"), problem
