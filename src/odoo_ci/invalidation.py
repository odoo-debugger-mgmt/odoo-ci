"""What an Odoo source update touches, for a project's scope (spec §9): a template or baseline built
on the old sources stays valid when the update changes nothing in the scope and no framework file."""
from __future__ import annotations

import re

from .config import Config
from .errors import GitError
from .gitutil import git

IGNORED = re.compile(r"^(\.github/|\.tx/|doc/|README|LICENSE|CONTRIBUTING|COPYRIGHT|SECURITY)")


def _module(repo: str, path: str) -> str | None:
    """The module a path belongs to; None for a framework file."""
    parts = path.split("/")
    if repo == "odoo":
        if len(parts) > 2 and parts[0] == "addons":
            return parts[1]
        if len(parts) > 3 and parts[:2] == ["odoo", "addons"]:
            return parts[2]
        return None
    return parts[0] if len(parts) > 1 else None


def affected(cfg: Config, version: str, old: dict[str, str], new: dict[str, str], scope: set[str]) -> list[str]:
    """Why moving from snapshot `old` to `new` (source name → sha) can change what a project built on
    `old` would get: one reason per changed framework file or module in `scope`, `[]` when nothing
    in the scope moved. Only reads the source repos (`git diff`)."""
    reasons: list[str] = []
    sources = cfg.versions[version].sources
    for name in sorted(set(old) | set(new)):
        before, after = old.get(name), new.get(name)
        if before == after:
            continue
        if before is None or after is None or name not in sources:
            reasons.append(f"{name}: {'added' if before is None else 'removed'} as a source")
            continue
        try:
            # both sides of a rename (a file moved out of a module changes it), names unquoted
            paths = git(sources[name].path, "-c", "core.quotePath=false", "diff", "--name-only", "--no-renames",
                        before, after).splitlines()
        except GitError:
            reasons.append(f"{name}: cannot compare {before[:8]}..{after[:8]}")
            continue
        seen: set[str] = set()
        for path in paths:
            if IGNORED.match(path):
                continue
            module = _module(name, path)
            if module is None:
                key, reason = "framework", f"{name}: framework ({path})"
            elif module in scope:
                key, reason = module, f"{name}: {module} ({path})"
            else:
                continue
            if key not in seen:
                seen.add(key)
                reasons.append(reason)
    return reasons
