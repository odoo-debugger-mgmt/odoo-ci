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
