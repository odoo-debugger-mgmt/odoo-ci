import sys
from pathlib import Path

import pytest
from packaging.markers import default_environment

from odoo_ci import venvcheck


def info(packages: dict[str, str], python_version: str = "3.12") -> venvcheck.VenvInfo:
    markers = {**default_environment(), "python_version": python_version,
               "python_full_version": f"{python_version}.0"}
    return venvcheck.VenvInfo(markers=markers, packages=packages)


def script(path: Path, body: str) -> Path:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


def test_probe_lists_the_packages_of_a_real_interpreter():
    found = venvcheck.probe(Path(sys.executable))
    assert found.packages["packaging"]  # odoo-ci's own venv has it
    assert found.markers["python_version"] == f"{sys.version_info[0]}.{sys.version_info[1]}"


def test_probe_failure_raises(tmp_path):
    with pytest.raises(venvcheck.VenvProbeError):
        venvcheck.probe(script(tmp_path / "exits", "exit 1"))
    with pytest.raises(venvcheck.VenvProbeError):
        venvcheck.probe(script(tmp_path / "talks", "echo hello"))
    with pytest.raises(venvcheck.VenvProbeError):
        venvcheck.probe(tmp_path / "missing")


def test_missing_and_different_packages_are_gaps():
    reqs = venvcheck.parse_requirements("lxml==5.2.1\nWerkzeug==3.0.1\nwebsocket-client\npytz\n")
    gaps = venvcheck.compare(info({"lxml": "5.3.0", "werkzeug": "3.0.1", "pytz": "2024.1"}), reqs,
                             "odoo/requirements.txt")
    assert [(g.name, g.spec, g.have) for g in gaps] == [("lxml", "lxml==5.2.1", "5.3.0"),
                                                       ("websocket-client", "websocket-client", None)]
    assert {g.source for g in gaps} == {"odoo/requirements.txt"}
    assert venvcheck.describe(gaps) == "lacks websocket-client; lxml 5.3.0 (wants ==5.2.1)"


def test_markers_are_evaluated_for_the_venvs_python():
    text = ("Jinja2==3.0.3 ; python_version <= '3.10'\nJinja2==3.1.2 ; python_version > '3.10'\n"
            "pypiwin32 ; sys_platform == 'win32'\n")
    reqs = venvcheck.parse_requirements(text)
    assert venvcheck.compare(info({"jinja2": "3.0.3"}, "3.10"), reqs, "x") == []
    assert [g.spec for g in venvcheck.compare(info({"jinja2": "3.0.3"}, "3.12"), reqs, "x")] == ["Jinja2==3.1.2"]


def test_lines_that_are_not_requirements_are_skipped():
    text = ("# comment\n\n-r base.txt\n-e .\n--index-url https://x\nhttps://x/y.whl\n%%garbage%%\n"
            "polib==1.1.1  # pinned\nodoo_upgrade @ git+https://github.com/odoo/upgrade-util@master\n")
    assert [r.name for r in venvcheck.parse_requirements(text)] == ["polib", "odoo_upgrade"]
    gaps = venvcheck.compare(info({"polib": "1.1.1"}), venvcheck.parse_requirements(text), "repo")
    assert [(g.name, g.spec, g.have) for g in gaps] == [
        ("odoo_upgrade", "odoo_upgrade @ git+https://github.com/odoo/upgrade-util@master", None)]


def test_a_url_requirement_only_needs_presence():
    reqs = venvcheck.parse_requirements("odoo_upgrade @ git+https://x/u@master\n")
    assert venvcheck.compare(info({"odoo-upgrade": "0.0.0"}), reqs, "repo") == []


def test_names_are_compared_canonically():
    reqs = venvcheck.parse_requirements("PyPDF2==2.12.1\npdfminer.six\nBabel==2.10.3\npsycopg[binary]>=3\n")
    assert venvcheck.compare(info({"pypdf2": "2.12.1", "pdfminer-six": "1", "babel": "2.10.3", "psycopg": "3.2"}),
                             reqs, "x") == []


def test_probe_canonicalizes_names(tmp_path):
    out = '{"markers": {"python_version": "3.12"}, "packages": {"PyPDF2": "2.12.1", "pdfminer.six": "1"}}'
    found = venvcheck.probe(script(tmp_path / "python", f"echo '{out}'"))
    assert found.packages == {"pypdf2": "2.12.1", "pdfminer-six": "1"}


def test_local_and_unparseable_versions_do_not_count_as_different():
    reqs = venvcheck.parse_requirements("lxml==5.2.1\nfoo==1.0\n")
    assert venvcheck.compare(info({"lxml": "5.2.1+ubuntu1", "foo": "not a version"}), reqs, "x") == []


def test_extras_add_setuptools_for_16_only():
    assert [str(r) for r in venvcheck.extra_requirements("18.0")] == venvcheck.RUNBOT_EXTRAS
    assert "setuptools<81" in [str(r) for r in venvcheck.extra_requirements("16.0")]
    assert "aiosmtpd" in venvcheck.RUNBOT_IMAGE_PACKAGES


def test_describe_limits_each_kind():
    gaps = [venvcheck.Gap(n, n, None, "x") for n in "abcdefg"]
    assert venvcheck.describe(gaps, limit=5) == "lacks a, b, c, d, e and 2 more"
    assert venvcheck.describe(gaps) == "lacks a, b, c, d, e, f, g"
