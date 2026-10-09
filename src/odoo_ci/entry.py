"""Console entry point: checks odoo-ci's own Python before importing anything that needs sqlite3."""
from __future__ import annotations

import sys

NO_SQLITE = ("odoo-ci: this Python ({python}) has no sqlite3 module, which odoo-ci needs\n"
             "  fix: reinstall odoo-ci with uv's own Python: uv tool install --reinstall --managed-python "
             "--python 3.12 <path to the odoo-ci repo>")


def main() -> None:
    try:
        import sqlite3  # noqa: F401
    except ImportError:
        print(NO_SQLITE.format(python=sys.executable), file=sys.stderr)
        raise SystemExit(2)
    from .cli import app
    app()
