from odoo_ci.manifest import scan_addons
from odoo_ci.sharding import heuristic_weight, lpt, plan_shards


def module(root, name, n_tests):
    d = root / name
    (d / "tests").mkdir(parents=True)
    (d / "__manifest__.py").write_text("{}")
    (d / "tests" / "test_x.py").write_text("\n".join(f"    def test_{i}(self): pass" for i in range(n_tests)))
    return d


def test_lpt_balances_longest_first_and_is_deterministic():
    weights = {"a": 10, "b": 7, "c": 5, "d": 4, "e": 1}
    assert lpt(weights, 2) == [["a", "d"], ["b", "c", "e"]]
    assert lpt(weights, 2) == lpt(dict(reversed(list(weights.items()))), 2)


def test_lpt_drops_empty_bins():
    assert lpt({"a": 1.0}, 4) == [["a"]]
    assert lpt({}, 3) == []


def test_heuristic_weight_counts_test_methods(tmp_path):
    assert heuristic_weight(module(tmp_path, "m", 3)) == 6.5
    (tmp_path / "bare").mkdir()
    assert heuristic_weight(tmp_path / "bare") == 0.5


def test_plan_shards_keeps_a_modules_specs_together_and_prefers_history(tmp_path):
    for name, n in (("a", 10), ("b", 2), ("c", 1)):
        module(tmp_path, name, n)
    index = scan_addons([tmp_path])
    specs = ["/a", "/b:C.test_x", "/b:D", "/c"]

    shards = plan_shards(specs, 2, {"c": 100.0}, index)

    assert shards == [["/c"], ["/a", "/b:C.test_x", "/b:D"]]


def test_plan_shards_with_unknown_module_and_one_worker(tmp_path):
    assert plan_shards(["/zzz", "/yyy"], 1, {}, {}) == [["/yyy", "/zzz"]]


def test_plan_shards_splits_a_module_heavier_than_its_share_down_to_methods():
    history = {"web": 100.0, "a": 20.0, "b": 20.0}
    tests = {("web", "Suite", "test_desktop"): 60.0, ("web", "Suite", "test_qunit"): 5.0,
             ("web", "Mobile", "test_mobile"): 30.0, ("web", "Small", "test_x"): 5.0}

    shards = plan_shards(["/web", "/a", "/b"], 3, history, {}, tests)

    assert shards == [["/web:Suite.test_desktop"], ["/web", "-/web:Suite.test_desktop"], ["/a", "/b"]]


def test_plan_shards_remainder_excludes_only_units_placed_elsewhere():
    tests = {("web", "A", "t1"): 40.0, ("web", "A", "t2"): 30.0, ("web", "B", "t"): 20.0}

    shards = plan_shards(["/web"], 2, {"web": 100.0}, {}, tests)

    assert shards == [["/web", "-/web:A.t2", "-/web:B"], ["/web:A.t2", "/web:B"]]


def test_plan_shards_does_not_split_without_history_one_worker_or_a_narrow_spec():
    tests = {("web", "A", "t1"): 40.0, ("web", "B", "t"): 40.0}
    assert plan_shards(["/web", "/a"], 2, {"web": 80.0, "a": 1.0}, {}, None) == [["/web"], ["/a"]]
    assert plan_shards(["/web"], 1, {"web": 80.0}, {}, tests) == [["/web"]]
    assert plan_shards(["/web:A", "/a"], 2, {"web": 80.0, "a": 1.0}, {}, tests) == [["/web:A"], ["/a"]]
    assert plan_shards(["/web", "/a"], 2, {"web": 80.0, "a": 1.0}, {}, {("web", "A", "t1"): 80.0}) \
        == [["/web"], ["/a"]]


def test_first_run_weight_counts_post_install_tests_only(tmp_path):
    from odoo_ci.index import ModuleIndex
    from odoo_ci.index import TestClass as IndexedClass

    entry = ModuleIndex("m", (), (IndexedClass("m", "TestPost", True, True, False, (), tests=3),
                                  IndexedClass("m", "TestAt", False, True, False, (), tests=10)))
    path = module(tmp_path, "m", 13)

    assert heuristic_weight(path, entry) == 0.5 + 2.0 * 3
    assert heuristic_weight(path) == 0.5 + 2.0 * 13
    at_only = ModuleIndex("m", (), (IndexedClass("m", "TestAt", False, True, False, (), tests=10),))
    assert heuristic_weight(path, at_only) == 0.5


def test_plan_shards_splits_above_half_a_share():
    # two workers, 100 s in all: a share is 50 s
    def a_tests(total):
        return {("a", f"A{i}", "t"): total / 3 for i in range(3)}

    split = plan_shards(["/a", "/b", "/c"], 2, {"a": 30.0, "b": 35.0, "c": 35.0}, {}, a_tests(30.0))  # 0.6 share
    kept = plan_shards(["/a", "/b", "/c"], 2, {"a": 20.0, "b": 40.0, "c": 40.0}, {}, a_tests(20.0))  # 0.4 share

    assert any(spec.startswith("/a:") for shard in split for spec in shard)
    assert not any(spec.startswith("/a:") for shard in kept for spec in shard)


def test_browser_tests_weigh_more_on_a_first_run(tmp_path):
    from odoo_ci.index import ModuleIndex
    from odoo_ci.index import TestClass as IndexedClass

    entry = ModuleIndex("web", (), (IndexedClass("web", "TestTours", True, True, True, (), tests=3),
                                    IndexedClass("web", "TestRoutes", True, True, False, (), tests=4)))

    assert heuristic_weight(module(tmp_path, "web", 7), entry) == 0.5 + 10.0 * 3 + 2.0 * 4


def test_web_suites_are_heavy_on_a_first_run_and_go_to_separate_workers(tmp_path):
    from odoo_ci.index import ModuleIndex
    from odoo_ci.index import TestClass as IndexedClass

    for name, n in (("web", 6), ("a", 30), ("b", 30)):
        module(tmp_path, name, n)
    index = scan_addons([tmp_path])
    entries = {
        "web": ModuleIndex("web", (), (IndexedClass("web", "WebSuite", True, True, True, (), tests=1),
                                       IndexedClass("web", "MobileWebSuite", True, True, True, (), tests=1),
                                       IndexedClass("web", "TestRoutes", True, True, False, (), tests=4))),
        "a": ModuleIndex("a", (), (IndexedClass("a", "TestA", True, True, False, (), tests=30),)),
        "b": ModuleIndex("b", (), (IndexedClass("b", "TestB", True, True, False, (), tests=30),)),
    }

    shards = plan_shards(["/web", "/a", "/b"], 3, {}, index, None, entries)

    suites = [shard for shard in shards if any(spec.startswith("/web:") and "WebSuite" in spec for spec in shard)]
    assert len(suites) == 2  # WebSuite and MobileWebSuite on different workers
    flat = [spec for shard in shards for spec in shard]
    assert flat.count("/web:WebSuite") == 1 and flat.count("/web:MobileWebSuite") == 1


def test_setupclass_rows_are_not_leaves():
    tests = {("web", "A", "t1"): 40.0, ("web", "A", "setUpClass"): 5.0, ("web", "B", "t"): 40.0}
    shards = plan_shards(["/web"], 2, {"web": 85.0}, {}, tests)
    assert not any("setUpClass" in spec for shard in shards for spec in shard)


def test_a_class_without_tests_is_no_leaf(tmp_path):
    from odoo_ci.index import ModuleIndex
    from odoo_ci.index import TestClass as IndexedClass

    module(tmp_path, "a", 30)
    module(tmp_path, "b", 1)
    entries = {"a": ModuleIndex("a", (), (IndexedClass("a", "Common", True, True, False, (), tests=0),
                                          IndexedClass("a", "TestA", True, True, False, (), tests=30)))}
    shards = plan_shards(["/a", "/b"], 2, {}, scan_addons([tmp_path]), None, entries)
    assert shards == [["/a"], ["/b"]]  # one real class: nothing to split
