"""Split test specs across parallel workers so they finish at about the same time."""
from __future__ import annotations

from pathlib import Path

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


def heuristic_weight(module_dir: Path) -> float:
    tests = module_dir / "tests"
    if not tests.is_dir():
        return 0.5
    count = sum(f.read_text(errors="ignore").count("def test_") for f in tests.rglob("*.py"))
    return 0.5 + 2.0 * count


def plan_shards(specs: list[str], workers: int, history: dict[str, float],
                index: dict[str, ModuleInfo]) -> list[list[str]]:
    by_module: dict[str, list[str]] = {}
    for spec in specs:
        by_module.setdefault(spec.lstrip("/").split(":")[0], []).append(spec)
    weights = {m: history.get(m) or (heuristic_weight(index[m].path) if m in index else 1.0)
               for m in by_module}
    return [[spec for m in group for spec in by_module[m]] for group in lpt(weights, workers)]
