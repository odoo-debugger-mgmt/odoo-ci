"""Split test specs across parallel workers so they finish at about the same time."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from .index import ModuleIndex
from .manifest import ModuleInfo


def lpt(weights: dict[str, float], n: int) -> list[list[str]]:
    """Longest-processing-time-first: heaviest key goes to the currently lightest bin."""
    bins: list[list[str]] = [[] for _ in range(max(1, n))]
    loads = [0.0] * len(bins)
    for key in sorted(weights, key=lambda k: (-weights[k], k)):
        i = loads.index(min(loads))
        bins[i].append(key)
        loads[i] += weights[key]
    return [b for b in bins if b]


TEST_WEIGHT, BROWSER_WEIGHT = 2.0, 10.0  # about seconds; measured on aimshee's first full run (row 9 review)
# test classes that run a whole JS suite in one test: seconds on aimshee (parity check, 2026-10-23)
SUITE_SECONDS = {("web", "WebSuite"): 900.0, ("web", "MobileWebSuite"): 450.0}


def class_weight(test) -> float:
    """A post_install test class's first-run weight: a known JS suite's duration, else per test method."""
    return SUITE_SECONDS.get((test.module, test.klass)) or (BROWSER_WEIGHT if test.browser else TEST_WEIGHT) * test.tests


def heuristic_weight(module_dir: Path, entry: ModuleIndex | None = None) -> float:
    """A module's weight without duration history: its post_install test methods when the static
    index knows them (workers never run at_install tests), a browser test (tour, JS suite) weighing
    about five plain ones, else every `def test_` in its tests."""
    if entry is not None:
        return 0.5 + sum(class_weight(t) for t in entry.tests if t.post_install)
    tests = module_dir / "tests"
    if not tests.is_dir():
        return 0.5
    count = sum(f.read_text(errors="ignore").count("def test_") for f in tests.rglob("*.py"))
    return 0.5 + 2.0 * count


def _leaves(module: str, tests: dict[tuple[str, str, str], float], target: float,
            entry: ModuleIndex | None = None) -> dict[str, float]:
    """Units for a module being split: one per class, or one per method for a class over target.
    Without per-test history (a first run), one per post_install class of the static index `entry`."""
    classes: dict[str, dict[str, float]] = {}
    for (m, klass, method), seconds in tests.items():
        if m == module and not method.startswith(("setUp", "tearDown")):  # a setUpClass error row is no test
            classes.setdefault(klass, {})[method] = seconds
    if not classes and entry is not None:
        return {f"/{module}:{t.klass}": class_weight(t) for t in entry.tests if t.post_install and t.tests}
    leaves: dict[str, float] = {}
    for klass, methods in classes.items():
        total = sum(methods.values())
        if total > target and len(methods) > 1:
            leaves.update({f"/{module}:{klass}.{method}": s for method, s in methods.items()})
        else:
            leaves[f"/{module}:{klass}"] = total
    return leaves


def plan_shards(specs: list[str], workers: int, history: dict[str, float],
                index: dict[str, ModuleInfo],
                tests: dict[tuple[str, str, str], float] | None = None,
                test_index: Mapping[str, ModuleIndex] | None = None) -> list[list[str]]:
    """Specs per worker. `history`: module durations; `tests`: per-test durations (to split a
    module heavier than half a share by class); `test_index`: weights of modules without history."""
    by_module: dict[str, list[str]] = {}
    for spec in specs:
        by_module.setdefault(spec.lstrip("/").split(":")[0], []).append(spec)
    weights = {m: history.get(m) or (heuristic_weight(index[m].path, (test_index or {}).get(m))
                                     if m in index else 1.0)
               for m in by_module}
    target = sum(weights.values()) / max(1, workers)
    # Keys: a module name (whole module, rendered as its specs) or, for a split
    # module, a tag spec: "/m" (remainder) and "/m:Class" or "/m:Class.method".
    units: dict[str, float] = {}
    split: dict[str, list[str]] = {}
    for m, weight in weights.items():
        leaves = {}
        if workers > 1 and weight > target / 2 and by_module[m] == [f"/{m}"]:
            leaves = _leaves(m, tests or {}, target, (test_index or {}).get(m))
        if len(leaves) > 1:
            split[m] = sorted(leaves)
            units.update(leaves)
            units[f"/{m}"] = max(0.0, weight - sum(leaves.values()))
        else:
            units[m] = weight
    shards = []
    for group in lpt(units, workers):
        here = set(group)
        tags: list[str] = []
        for key in group:
            if not key.startswith("/"):
                tags += by_module[key]
                continue
            m = key[1:].split(":")[0]
            if key == f"/{m}":
                tags.append(key)
                tags += [f"-{leaf}" for leaf in split[m] if leaf not in here]
            elif f"/{m}" not in here:
                tags.append(key)
        shards.append(tags)
    return shards
