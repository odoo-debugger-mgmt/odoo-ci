"""Find Odoo checkouts and venvs laid out as <root>/odoo-<v>, enterprise-<v>, design-themes-<v>,
venv-<v>: what `odoo-ci config init` proposes when there is no odools.toml."""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

VERSIONS = ("16.0", "17.0", "18.0", "19.0")
DEFAULT_ROOTS = (Path("~/odoo-dev"), Path("~/Dev"), Path("~/src"))
SOURCE_DIRS = {"odoo": "odoo-{v}", "enterprise": "enterprise-{v}", "design-themes": "design-themes-{v}"}


def detect(roots: Iterable[Path]) -> dict[str, dict]:
    """{version: {"venv": Path | None, "sources": {name: Path}}} for every version whose odoo
    checkout is found; for each folder, the first root that has it wins."""
    roots = [Path(root).expanduser() for root in roots]
    found: dict[str, dict] = {}
    for version in VERSIONS:
        sources: dict[str, Path] = {}
        venv: Path | None = None
        for root in roots:
            for key, pattern in SOURCE_DIRS.items():
                path = root / pattern.format(v=version)
                if key not in sources and (path / ".git").exists():
                    sources[key] = path
            candidate = root / f"venv-{version}"
            if venv is None and (candidate / "bin" / "python").exists():
                venv = candidate
        if "odoo" in sources:
            found[version] = {"venv": venv, "sources": sources}
    return found
