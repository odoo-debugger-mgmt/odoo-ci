from types import SimpleNamespace

from odoo_ci.index import ModuleIndex
from odoo_ci.index import TestClass as IndexedClass  # alias: pytest would try to collect TestClass
from odoo_ci.manifest import scan_addons
from odoo_ci.testspec import (at_install_specs, at_install_tags, changed_modules, module_for_path,
                              spec_modules, specs_for_failures, specs_for_modules,
                              specs_without_modules, runbot_invalid_tags, untaggable, worker_tags)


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
    assert worker_tags(["t"], ()) == "-at_install,t"  # tags mode too: at_install tests run fresh
    assert at_install_tags(["/a", "/b:C"], ("-/x",)) == "/a,/b:C,-post_install,-/x"
    assert at_install_tags(None, ()) == "-post_install"


def test_specs_of_modules_odoo_did_not_install_are_dropped():
    specs = ["/sale", "/l10n_cl", "/l10n_cl:TestX.test_y", "/psae_x:TestA", "odooci_stray"]
    assert specs_without_modules(specs, {"l10n_cl"}) == ["/sale", "/psae_x:TestA", "odooci_stray"]


def index_of(**classes):
    """`m=[("C", post_install), …]` → the index of module m with those test classes."""
    return {m: ModuleIndex(m, (), tuple(IndexedClass(m, k, post, True, False, ()) for k, post in cs))
            for m, cs in classes.items()}


def test_spec_modules_reads_the_module_of_each_inclusion_item():
    assert spec_modules(["/a", "/b:C.test_x,-/c", "post_install/d:D", "odooci_stray", "-/e"]) == \
        {"a", "b", "d"}


def test_at_install_specs_drop_what_the_index_says_is_post_install_only():
    tests = index_of(a=[("AtInstall", False), ("Post", True)], b=[("Post", True)])

    assert at_install_specs(["/a", "/b"], tests) == ["/a"]
    assert at_install_specs(["/a:AtInstall.test_x", "/a:Post.test_y"], tests) == ["/a:AtInstall.test_x"]
    assert at_install_specs(["/b", "/b:Post"], tests) == []


def test_at_install_specs_keep_what_the_index_cannot_rule_out():
    tests = index_of(a=[("Post", True)])

    assert at_install_specs(["/a:Dynamic.test_x"], tests) == ["/a:Dynamic.test_x"]  # class not indexed
    assert at_install_specs(["/unknown"], tests) == ["/unknown"]  # module not indexed
    assert at_install_specs(["/unknown,-/a:Post"], tests) == ["/unknown", "-/a:Post"]
    assert at_install_specs([], tests) == []


def test_exclusions_alone_select_every_standard_test():
    # Odoo's TagsSelector adds `standard` when a spec has only exclusions
    assert at_install_specs(["-/a:Post"], index_of(a=[("Post", True)])) is None


def test_a_raw_tag_needs_every_client_module():
    assert at_install_specs(["odooci_stray"], {}) is None
    assert at_install_specs(["/a,post_install"], index_of(a=[("C", False)])) is None


def test_a_module_odoo_cannot_name_in_test_tags_gets_no_spec(tmp_path):
    """Odoo's TagsSelector takes `\\w+` module names: `/psae-x` is logged as `Invalid tag` by every
    module load and selects nothing (feedback 2026-11-11: 140 errors per run)."""
    assert specs_for_modules(["a", "psae-sol-pol-history", "b"]) == ["/a", "/b"]
    for name in ("with_tests-x", "no-tests"):
        (tmp_path / name).mkdir()
    (tmp_path / "with_tests-x" / "tests").mkdir()
    index = {name: SimpleNamespace(path=tmp_path / name) for name in ("with_tests-x", "no-tests", "ok")}
    assert untaggable(["ok", "no-tests", "with_tests-x"], index) == (["no-tests", "with_tests-x"], ["with_tests-x"])


def test_runbot_logs_an_invalid_tag_for_each_untaggable_module_from_17_0():
    """psxrunbot's post_install build names every module on the addons path (`/<module>`, 17.0+ since
    2026-10, runbot-builds-2026-10-21.md): Odoo logs `Invalid tag` as an ERROR and the build is red."""
    assert runbot_invalid_tags("18.0", ["ok", "psae-x"]) == ["Invalid tag /psae-x"]
    assert runbot_invalid_tags("17.0", ["psae-x"]) == ["Invalid tag /psae-x"]
    assert runbot_invalid_tags("16.0", ["psae-x"]) == []  # its post_install build names no module
    assert runbot_invalid_tags("saas~17.2", ["psae-x"]) == ["Invalid tag /psae-x"]
