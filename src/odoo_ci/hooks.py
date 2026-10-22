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
