import json
import sys
from pathlib import Path

import pytest
from packaging.markers import default_environment

from odoo_ci import venvcheck
from odoo_ci.sources import Snapshot, SourceRev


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


def test_a_bom_does_not_hide_the_first_requirement():
    text = "\ufeffpolib==1.1.1\r\nbabel==2.9.1\r\n"
    assert [str(r) for r in venvcheck.parse_requirements(text)] == ["polib==1.1.1", "babel==2.9.1"]


def test_pip_compile_output_is_read():
    text = ("babel==2.9.1 \\\n"
            "    --hash=sha256:aaa \\\n"
            "    --hash=sha256:bbb\n"
            "    # via -r requirements.in\n"
            "polib==1.1.1\t# pinned\n"
            "lxml==5.2.1 --hash=sha256:ccc ; python_version >= \"3.8\"\n")
    assert [str(r) for r in venvcheck.parse_requirements(text)] == [
        "babel==2.9.1", "polib==1.1.1", 'lxml==5.2.1; python_version >= "3.8"']


def test_hash_in_a_url_is_not_a_comment():
    text = "pkg @ https://example.com/pkg.zip#egg=pkg\n"
    assert [r.url for r in venvcheck.parse_requirements(text)] == ["https://example.com/pkg.zip#egg=pkg"]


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


def fake_python(tmp_path: Path, packages: dict[str, str]) -> Path:
    """A venv python that answers the probe with this machine's markers and `packages`."""
    out = json.dumps({"markers": default_environment(), "packages": packages})
    (tmp_path / "probe.json").write_text(out)
    return script(tmp_path / "python", f"cat {tmp_path / 'probe.json'}")


EXTRAS = {"websocket-client": "1", "phonenumbers": "8", "pdfminer.six": "1"}


def test_venv_warning_lists_gaps_from_every_file_and_the_extras(tmp_path):
    odoo_req = tmp_path / "odoo-requirements.txt"
    odoo_req.write_text("lxml==5.2.1\npolib==1.1.1\n")
    repo_req = tmp_path / "repo-requirements.txt"
    repo_req.write_text("odoo_upgrade @ git+https://x/u@master\n")
    python = fake_python(tmp_path, {"lxml": "5.3.0", "polib": "1.1.1", "phonenumbers": "8", "pdfminer.six": "1"})
    text = venvcheck.venv_warning(python, [("odoo/requirements.txt", odoo_req),
                                           ("the repo's requirements.txt", repo_req)], "18.0")
    assert text.startswith("the project venv differs from what runbot installs: "
                           "lacks websocket-client, odoo_upgrade; lxml 5.3.0 (wants ==5.2.1).")
    assert "Without websocket-client every browser test (tours, JS suites) is skipped here." in text
    assert "Other versions than runbot's can change test results." in text
    assert text.endswith(f"Install: uv pip install --python {python} websocket-client lxml==5.2.1 "
                         "'odoo_upgrade @ git+https://x/u@master'")  # runbot's install order: image, then files
    assert "\n" not in text


def test_venv_warning_only_explains_what_applies(tmp_path):
    req = tmp_path / "requirements.txt"
    req.write_text("polib==1.1.1\n")
    python = fake_python(tmp_path, EXTRAS)
    text = venvcheck.venv_warning(python, [("odoo/requirements.txt", req)], "18.0")
    assert text == ("the project venv differs from what runbot installs: lacks polib. "
                    f"Install: uv pip install --python {python} polib==1.1.1")


def test_venv_warning_is_none_for_a_matching_venv(tmp_path):
    req = tmp_path / "requirements.txt"
    req.write_text("polib==1.1.1\npypiwin32 ; sys_platform == 'win32'\n")
    python = fake_python(tmp_path, {**EXTRAS, "polib": "1.1.1"})
    assert venvcheck.venv_warning(python, [("odoo/requirements.txt", req)], "18.0") is None


def test_venv_warning_when_the_probe_fails(tmp_path):
    python = script(tmp_path / "python", "exit 3")
    assert venvcheck.venv_warning(python, [], "18.0").startswith("could not list the project venv's packages: ")


def test_requirement_files_finds_each_source_and_the_tree(tmp_path):
    odoo, enterprise, tree = (tmp_path / name for name in ("odoo", "enterprise", "tree"))
    for path in (odoo, enterprise, tree):
        path.mkdir()
    (odoo / "requirements.txt").write_text("polib\n")
    (tree / "requirements.txt").write_text("odoo_upgrade\n")
    snapshot = Snapshot("18.0", {"odoo": SourceRev("odoo", "a" * 40, odoo),
                                 "enterprise": SourceRev("enterprise", "b" * 40, enterprise)})
    assert venvcheck.requirement_files(snapshot, tree) == [
        ("odoo/requirements.txt", odoo / "requirements.txt"),
        ("the repo's requirements.txt", tree / "requirements.txt")]


def test_markers_that_cannot_be_evaluated_do_not_apply():
    text = 'foo ; python_version ~= "3"\nbar ; "x" in extras\nbaz ; platform_release >= "5"\n'
    assert venvcheck.compare(info({}), venvcheck.parse_requirements(text), "x") == []


def test_venv_warning_never_raises(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("surprise")

    monkeypatch.setattr(venvcheck, "compare_all", boom)
    python = fake_python(tmp_path, EXTRAS)
    assert venvcheck.venv_warning(python, [], "18.0") == "could not check the project venv: surprise"


def test_a_later_file_overrides_a_pin_as_pip_install_r_in_order_does(tmp_path):
    odoo_req = tmp_path / "odoo.txt"
    odoo_req.write_text("xlrd==1.2.0\npolib==1.1.1\n")
    repo_req = tmp_path / "repo.txt"
    repo_req.write_text("xlrd==2.0.1\npolib==1.1.1\n")
    files = [("odoo/requirements.txt", odoo_req), ("the repo's requirements.txt", repo_req)]
    assert venvcheck.venv_warning(fake_python(tmp_path, {**EXTRAS, "xlrd": "2.0.1", "polib": "1.1.1"}),
                                  files, "18.0") is None
    (tmp_path / "python").unlink()
    python = fake_python(tmp_path, EXTRAS)
    text = venvcheck.venv_warning(python, files, "18.0")
    assert "lacks xlrd, polib." in text
    assert text.endswith(f"Install: uv pip install --python {python} xlrd==2.0.1 polib==1.1.1")


def test_probe_keeps_the_first_of_two_installs_like_import_does(tmp_path, monkeypatch):
    for folder, dist, version in (("a", "foo_pkg-1.0.dist-info", "1.0"), ("b", "Foo.Pkg-2.0.dist-info", "2.0")):
        meta = tmp_path / folder / dist
        meta.mkdir(parents=True)
        (meta / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {dist.split('-')[0]}\nVersion: {version}\n")
    monkeypatch.setenv("PYTHONPATH", f"{tmp_path / 'a'}:{tmp_path / 'b'}")
    assert venvcheck.probe(Path(sys.executable)).packages["foo-pkg"] == "1.0"


def blocked_metadata_python(tmp_path, pkg_resources: str | None) -> Path:
    """An interpreter where `import importlib.metadata` fails, as on Python 3.7."""
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text("import sys\nsys.modules['importlib.metadata'] = None\n")
    if pkg_resources is not None:
        (site / "pkg_resources.py").write_text(pkg_resources)
    return script(tmp_path / "python", f'PYTHONPATH={site} exec {sys.executable} "$@"')


def test_probe_falls_back_to_pkg_resources(tmp_path):
    python = blocked_metadata_python(tmp_path, (
        "class D:\n    def __init__(self, n, v): self.project_name, self.version = n, v\n"
        "working_set = [D('Foo_Bar', '1.0'), D('foo-bar', '2.0'), D('polib', '1.1.1')]\n"))
    found = venvcheck.probe(python)
    assert found.packages == {"foo-bar": "1.0", "polib": "1.1.1"}
    assert found.markers["python_version"]


def test_probe_without_metadata_or_pkg_resources_says_why(tmp_path):
    python = blocked_metadata_python(tmp_path, None)
    with pytest.raises(venvcheck.VenvProbeError, match="no importlib.metadata.*no pkg_resources"):
        venvcheck.probe(python)


def test_reportlab_4_needs_rl_renderpm():
    assert "rl-renderPM" in venvcheck.image_packages(info({"reportlab": "4.1.0"}))
    assert "rl-renderPM" not in venvcheck.image_packages(info({"reportlab": "3.6.12"}))
    assert venvcheck.image_packages(info({})) == venvcheck.RUNBOT_IMAGE_PACKAGES
