import pytest

from odoo_ci.manifest import scan_addons
from odoo_ci.scope import client_modules
from odoo_ci.uncommitted import (STORED, Uncommitted, asset_matches, find_uncommitted, stored_json,
                                  uncommitted_warning)
from tests.helpers import make_repo, manifest, write_files


def found(repo):
    return find_uncommitted(repo, client_modules(repo), scan_addons([repo]))


def module_repo(tmp_path, files=None, **fields):
    return make_repo(tmp_path / "r", {"m/__init__.py": "", "m/__manifest__.py": manifest(**fields),
                                      **(files or {})})


def test_untracked_and_ignored_files_in_module_folders_are_found(tmp_path):
    repo = module_repo(tmp_path, {".gitignore": "*.csv\n"})
    write_files(repo, {"m/x.txt": "", "m/d.csv": "", "docs/notes.md": ""})
    assert found(repo) == [Uncommitted("m/d.csv", True, "other", ""), Uncommitted("m/x.txt", False, "other", "")]


def test_bytecode_and_editor_noise_are_dropped(tmp_path):
    repo = module_repo(tmp_path)
    write_files(repo, {"m/__pycache__/a.cpython-312.pyc": "", "m/a.pyc": "", "m/.idea/w.xml": "",
                       "m/a.py.swp": "", "m/a.py~": "", "m/a.py.orig": ""})
    assert found(repo) == []


def test_files_in_the_manifest_data_or_demo_break_the_install(tmp_path):
    repo = module_repo(tmp_path, data=["views/v.xml"], demo=["demo/d.xml"])
    write_files(repo, {"m/views/v.xml": "", "m/demo/d.xml": ""})
    assert found(repo) == [Uncommitted("m/demo/d.xml", False, "install", "in m's manifest `demo`"),
                           Uncommitted("m/views/v.xml", False, "install", "in m's manifest `data`")]


def test_an_imported_python_file_breaks_the_install(tmp_path):
    repo = module_repo(tmp_path, {"m/models/__init__.py": "from . import a\n", "m/models/a.py": ""})
    write_files(repo, {"m/models/__init__.py": "from . import a, b\nfrom .c import X\n",
                       "m/models/b.py": "", "m/models/c/__init__.py": "X = 1\n"})
    why = "imported by m/models/__init__.py"
    assert found(repo) == [Uncommitted("m/models/b.py", False, "install", why),
                           Uncommitted("m/models/c/__init__.py", False, "install", why)]


def test_a_python_file_nobody_imports_is_other(tmp_path):
    repo = module_repo(tmp_path, {"m/models/__init__.py": "from . import a\n", "m/models/a.py": ""})
    write_files(repo, {"m/models/scratch.py": ""})
    assert found(repo) == [Uncommitted("m/models/scratch.py", False, "other", "")]


def test_an_imported_test_file_changes_runbots_tests(tmp_path):
    repo = module_repo(tmp_path, {"m/tests/__init__.py": "from . import test_a\n", "m/tests/test_a.py": "",
                                  "n/__init__.py": "", "n/__manifest__.py": manifest()})
    write_files(repo, {"m/tests/__init__.py": "from . import test_a, test_new\n", "m/tests/test_new.py": "",
                       "n/tests/__init__.py": "from . import test_n\n", "n/tests/test_n.py": ""})
    assert found(repo) == [
        Uncommitted("m/tests/test_new.py", False, "tests", "imported by m/tests/__init__.py"),
        Uncommitted("n/tests/__init__.py", False, "tests", "Odoo loads n's tests from it"),
        Uncommitted("n/tests/test_n.py", False, "tests", "imported by n/tests/__init__.py"),
    ]


def test_an_uncommitted_module_is_one_entry(tmp_path):
    repo = module_repo(tmp_path, depends=["n"])
    write_files(repo, {"n/__init__.py": "", "n/__manifest__.py": manifest(), "n/models.py": "",
                       "o/__init__.py": "", "o/__manifest__.py": manifest()})
    assert found(repo) == [
        Uncommitted("n/", False, "install", "module n is not committed; m depends on it"),
        Uncommitted("o/", False, "tests", "module o is not committed: runbot neither installs nor tests it"),
    ]


def test_files_matching_an_assets_glob_change_runbots_tests(tmp_path):
    repo = module_repo(tmp_path, assets={"web.assets_backend": ["m/static/src/**/*",
                                                                ("include", "web._assets_helpers")]})
    write_files(repo, {"m/static/src/js/a.js": "", "m/static/description/icon.png": ""})
    assert found(repo) == [
        Uncommitted("m/static/src/js/a.js", False, "tests", "in m's manifest `assets` (web.assets_backend)"),
        Uncommitted("m/static/description/icon.png", False, "other", ""),
    ]


@pytest.mark.parametrize("pattern, path, expected", [
    ("m/static/src/**/*", "m/static/src/js/a.js", True),
    ("m/static/src/*.js", "m/static/src/js/a.js", False),
    ("m/static/src/**/*.scss", "m/static/src/a.scss", True),
    ("m/static/src/a?.js", "m/static/src/ab.js", True),
    ("m/static/src/a.js", "m/static/src/a_js", False),
])
def test_asset_matches(pattern, path, expected):
    assert asset_matches(pattern, path) is expected


def test_unparseable_manifest_or_init_is_not_a_crash(tmp_path):
    repo = module_repo(tmp_path, {"m/models/__init__.py": "from . import a\n", "m/models/a.py": ""})
    write_files(repo, {"m/__manifest__.py": '{"data": [', "m/models/__init__.py": "from . import (",
                       "m/views/v.xml": "", "m/models/b.py": ""})
    # client_modules cannot read that manifest either: the runner fails before; doctor passes roots
    assert find_uncommitted(repo, ["m"], {}) == [Uncommitted("m/models/b.py", False, "other", ""),
                                                 Uncommitted("m/views/v.xml", False, "other", "")]


def test_warning_text_groups_paths_by_effect():
    text = uncommitted_warning([Uncommitted("m/data/a.csv", True, "install", "in m's manifest `data`"),
                                Uncommitted("m/static/img/a.png", False, "other", "")])
    assert text == (
        "runbot will not see 2 paths that are not committed (it tests the pushed commit):\n"
        "  breaks runbot's install: m/data/a.csv (in m's manifest `data`, ignored by .gitignore)\n"
        "  not seen: m/static/img/a.png\n"
        "  fix: `git add` them (ignored files need `git add -f`), or test what runbot sees with "
        "`odoo-ci run --committed`")


def test_warning_caps_each_group():
    text = uncommitted_warning([Uncommitted(f"m/f{i:02}.txt", False, "other", "") for i in range(13)])
    line = text.splitlines()[1]
    assert line.count("m/f") == 10 and line.endswith(", … and 3 more")
    assert text.startswith("runbot will not see 13 paths that are not committed")


def test_one_path_reads_singular():
    assert uncommitted_warning([Uncommitted("m/x.txt", False, "other", "")]).startswith(
        "runbot will not see 1 path that is not committed")


def test_no_warning_when_everything_is_committed():
    assert uncommitted_warning([]) is None


def test_node_modules_is_noise(tmp_path):
    repo = module_repo(tmp_path, {".gitignore": "node_modules/\n"})
    write_files(repo, {f"m/static/node_modules/pkg/f{i}.js": "" for i in range(5)})
    assert found(repo) == []


def test_stored_entries_are_capped_most_important_first():
    entries = [Uncommitted("m/a.py", False, "install", "x")] + \
              [Uncommitted(f"m/f{i:03}.txt", False, "other", "") for i in range(150)]
    stored = stored_json(entries)
    assert len(stored) == STORED == 100
    assert stored[0] == {"path": "m/a.py", "ignored": False, "effect": "install", "why": "x", "export_ignored": False}


def test_export_ignored_files_are_files_runbot_does_not_see(tmp_path):
    repo = module_repo(tmp_path, {".gitattributes": "m/data/** export-ignore\nm/data/keep.xml -export-ignore\n",
                                  "m/data/big.csv": "a", "m/data/keep.xml": "<odoo/>", "m/models.py": ""},
                       data=["data/big.csv"])
    assert found(repo) == [Uncommitted("m/data/big.csv", False, "install", "in m's manifest `data`",
                                       export_ignored=True)]
    text = uncommitted_warning(found(repo))
    assert "m/data/big.csv (in m's manifest `data`, export-ignore in .gitattributes)" in text


def test_a_file_read_by_code_or_shown_in_a_view_is_not_other(tmp_path):
    repo = module_repo(tmp_path, {
        "m/models.py": "def f():\n    return file_open('m/data/rates.csv')\n",
        "m/views/v.xml": '<odoo><img src="/m/static/img/logo.png"/></odoo>'})
    write_files(repo, {"m/data/rates.csv": "", "m/static/img/logo.png": "", "m/data/rates.csv.bak": ""})
    assert found(repo) == [Uncommitted("m/data/rates.csv", False, "tests", "referenced in m/models.py"),
                           Uncommitted("m/static/img/logo.png", False, "tests", "referenced in m/views/v.xml"),
                           Uncommitted("m/data/rates.csv.bak", False, "other", "")]


def test_a_directory_set_to_export_ignore_hides_its_files_and_a_module_is_one_entry(tmp_path):
    repo = make_repo(tmp_path / "r", {
        "m/__init__.py": "", "m/__manifest__.py": manifest(data=["data/x.xml"]), "m/data/x.xml": "<odoo/>",
        "m/static/lib/b.js": "", "wip/__init__.py": "", "wip/__manifest__.py": manifest(),
        ".gitattributes": "m/static/lib export-ignore\n/wip export-ignore\n"})
    got = found(repo)
    assert Uncommitted("m/static/lib/b.js", False, "other", "", export_ignored=True) in got
    assert Uncommitted("wip/", False, "tests", "module wip is not exported (export-ignore): runbot neither "
                       "installs nor tests it", export_ignored=True) in got
    assert not [f for f in got if f.path.startswith("wip/") and f.path != "wip/"]


def test_a_reference_needs_a_boundary_on_the_left(tmp_path):
    repo = module_repo(tmp_path, {"m/views/v.xml": '<odoo><img src="/web/static/img/logo.png"/>'
                                                     "<t t-esc=\"'other_m/data/rates.csv'\"/></odoo>"})
    write_files(repo, {"m/static/img/logo.png": "", "m/data/rates.csv": ""})
    assert [f.effect for f in found(repo)] == ["other", "other"]


def test_export_ignored_entries_say_so_and_get_no_git_add():
    text = uncommitted_warning([Uncommitted("m/data/big.csv", False, "install", "in m's manifest `data`",
                                            export_ignored=True)])
    assert "not committed" not in text.splitlines()[0] and "git archive leaves out" in text.splitlines()[0]
    assert "export-ignore" in text.splitlines()[-1] and "git add" not in text.splitlines()[-1]
