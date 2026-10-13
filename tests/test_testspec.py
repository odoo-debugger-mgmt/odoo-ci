from odoo_ci.manifest import scan_addons
from odoo_ci.testspec import (at_install_tags, changed_modules, module_for_path, specs_for_failures,
                              specs_for_modules, specs_without_modules, worker_tags)


def test_specs_for_modules():
    assert specs_for_modules(["a", "b"]) == ["/a", "/b"]


def test_specs_for_failures_are_precise_and_deduplicated():
    results = [
        {"test_id": "odoo.addons.m.tests.t.C.test_x", "module": "m", "klass": "C", "method": "test_x"},
        {"test_id": "setUpClass (odoo.addons.m.tests.t.D)", "module": "m", "klass": "D",
         "method": "setUpClass"},
        {"test_id": "log:odoo.addons.n.models", "module": "n", "klass": None, "method": None},
        {"test_id": "install", "module": None, "klass": None, "method": None},
        {"test_id": "odoo.addons.m.tests.t.C.test_x", "module": "m", "klass": "C", "method": "test_x"},
    ]
    specs, warnings = specs_for_failures(results)
    assert specs == ["/m:C.test_x", "/m:D", "/n"]
    assert warnings == ["cannot rerun install on its own; rerun its module or do a full run"]


def test_changed_modules_maps_paths_to_modules(tmp_path):
    tree = tmp_path / "client"
    for module in ("a", "psae-internal/inner"):
        (tree / module).mkdir(parents=True)
        (tree / module / "__manifest__.py").write_text("{}")
    (tree / "docs").mkdir()
    index = scan_addons([tree, tree / "psae-internal"])

    assert changed_modules(["a/models/x.py", "docs/readme.md", "README.md"], tree, index) == ["a"]
    assert changed_modules(["psae-internal"], tree, index) == ["inner"]  # submodule pointer moved
    assert changed_modules(["psae-internal/inner/x.py"], tree, index) == ["inner"]
    assert changed_modules(["gone/x.py"], tree, index) == []


def _tree_with_nested_container(tmp_path):
    tree = tmp_path / "client"
    for module in ("a", "dup", "psae-internal/inner", "odoo-ps/psae-internal/deep",
                   "odoo-ps/psae-internal/dup"):
        (tree / module).mkdir(parents=True)
        (tree / module / "__manifest__.py").write_text("{}")
    index = scan_addons([tree, tree / "psae-internal", tree / "odoo-ps" / "psae-internal"])
    return tree, index


def test_module_for_path_finds_nested_modules(tmp_path):
    tree, index = _tree_with_nested_container(tmp_path)
    assert module_for_path("odoo-ps/psae-internal/deep/models/x.py", tree, index) == "deep"
    assert module_for_path("psae-internal/inner/x.py", tree, index) == "inner"
    assert module_for_path("a/x.py", tree, index) == "a"
    # the root `dup` wins on the addons path; the nested copy is not the indexed module
    assert module_for_path("dup/x.py", tree, index) == "dup"
    assert module_for_path("odoo-ps/psae-internal/dup/x.py", tree, index) is None
    assert module_for_path("odoo-ps/README.md", tree, index) is None


def test_changed_modules_maps_a_moved_nested_submodule_pointer(tmp_path):
    tree, index = _tree_with_nested_container(tmp_path)
    assert changed_modules(["odoo-ps/psae-internal"], tree, index) == ["deep"]
    assert changed_modules(["odoo-ps/psae-internal/deep/x.py"], tree, index) == ["deep"]
    assert changed_modules(["", "."], tree, index) == []  # never "every root module"


def test_changed_modules_maps_a_moved_pointer_to_modules_in_its_sub_folders(tmp_path):
    tree = tmp_path / "client"
    for module in ("sub/m1", "sub/addons/m2"):
        (tree / module).mkdir(parents=True)
        (tree / module / "__manifest__.py").write_text("{}")
    index = scan_addons([tree, tree / "sub", tree / "sub" / "addons"])
    assert changed_modules(["sub"], tree, index) == ["m1", "m2"]


def test_worker_and_at_install_tags():
    assert worker_tags(["/a", "/b"], ("-/x",)) == "-at_install,/a,/b,-/x"
    assert worker_tags(["t"], (), at_install=True) == "t"
    assert at_install_tags(["a", "b"], ("-/x",)) == "/a,/b,-post_install,-/x"
    assert at_install_tags(None, ()) == "-post_install"


def test_specs_of_modules_odoo_did_not_install_are_dropped():
    specs = ["/sale", "/l10n_cl", "/l10n_cl:TestX.test_y", "/psae_x:TestA", "odooci_stray"]
    assert specs_without_modules(specs, {"l10n_cl"}) == ["/sale", "/psae_x:TestA", "odooci_stray"]
