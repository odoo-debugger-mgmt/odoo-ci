"""The build a beta tester has: `odoo-ci --version`, and one version in the package and the code."""
import tomllib
from pathlib import Path

from typer.testing import CliRunner

from odoo_ci import __version__, cli

ROOT = Path(__file__).resolve().parent.parent


def test_version_prints_the_build_and_exits_zero():
    result = CliRunner().invoke(cli.app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"odoo-ci {__version__}"


def test_the_package_and_the_code_name_the_same_version():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["version"] == __version__


def test_the_beta_build_is_versioned():
    assert __version__ == "0.2.0b2"
