import sys
import tomllib
from pathlib import Path

import pytest

from odoo_ci import entry


def test_a_python_without_sqlite3_gets_one_readable_line(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "sqlite3", None)  # `import sqlite3` now fails
    with pytest.raises(SystemExit) as caught:
        entry.main()
    assert caught.value.code == 2
    err = capsys.readouterr().err
    assert "has no sqlite3 module" in err and "uv tool install --reinstall --managed-python" in err


def test_the_console_script_is_the_guarded_entry():
    data = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    assert data["project"]["scripts"]["odoo-ci"] == "odoo_ci.entry:main"
