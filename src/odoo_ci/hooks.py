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
exec odoo-ci hook run --repo "$(git rev-parse --show-toplevel)"
"""
BACKUP_SUFFIX = ".odoo-ci-backup"


def hooks_dir(repo: Path) -> Path:
    """Where git looks for hooks (`core.hooksPath` honoured)."""
    path = Path(git(repo, "rev-parse", "--git-path", "hooks"))
    return path if path.is_absolute() else repo / path


def _ours(path: Path) -> bool:
    return path.is_file() and MARKER in path.read_text(errors="replace")


def install_hook(repo: Path, *, force: bool = False) -> Path:
    """Write the pre-push hook. A hook that is not odoo-ci's is kept unless `force`, which saves it
    beside as `pre-push.odoo-ci-backup` first."""
    path = hooks_dir(repo) / "pre-push"
    if path.exists() and not _ours(path):
        if not force:
            raise ProjectError(f"{path} exists and is not odoo-ci's",
                               hint="odoo-ci hook install --force (it keeps a copy as "
                                    f"pre-push{BACKUP_SUFFIX})")
        shutil.copy2(path, path.with_name(path.name + BACKUP_SUFFIX))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HOOK_SCRIPT)
    path.chmod(0o755)
    return path


def uninstall_hook(repo: Path) -> bool:
    """Remove odoo-ci's pre-push hook; any other hook stays. Whether one was removed."""
    path = hooks_dir(repo) / "pre-push"
    if not _ours(path):
        return False
    path.unlink()
    return True


ZERO_SHA = "0" * 40
MODES = ("warn", "block")


def read_push_refs(stdin_text: str, head: str) -> tuple[bool, str | None]:
    """From the refs git gives a pre-push hook (`<local ref> <local sha> <remote ref> <remote sha>`
    per line): whether to run, and a note when HEAD (what gets tested) is not what is pushed."""
    pushed = [line.split()[1] for line in stdin_text.splitlines() if len(line.split()) == 4]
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
        problem = f"run {run['id']} could not run its tests (see odoo-ci status {run['id']})"
    else:
        mine = {key: labels.get(key, 0) for key in ("new", "changed", "unlabelled") if labels.get(key)}
        if not mine:
            return "pass", f"run {run['id']}: only failures of the base branch"
        problem = f"run {run['id']}: " + ", ".join(f"{n} {key}" for key, n in mine.items())
    return ("block" if mode == "block" else "warn"), problem
