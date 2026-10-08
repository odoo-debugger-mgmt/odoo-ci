"""Replay fast-mode selection on a real checkout (Phase 3 measurement; not product code).

usage: uv run python scripts/replay_selection.py REPO BASE VERSION ODOO_SRC [ADDONS_DIR ...]
           [--expect /module:Class ...]
BASE is a ref or commit: the PR's base (for a merged PR, the merge commit's first parent).
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from odoo_ci.changes import analyse_changes
from odoo_ci.errors import OdooCiError
from odoo_ci.gitutil import changed_paths, merge_base
from odoo_ci.index import load_index, model_members, orm_members
from odoo_ci.manifest import scan_addons
from odoo_ci.scope import client_modules, compute_scope
from odoo_ci.selector import select_tests


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("base")
    parser.add_argument("version")
    parser.add_argument("odoo", type=Path)
    parser.add_argument("addons", type=Path, nargs="*")
    parser.add_argument("--expect", action="append", default=[])
    args = parser.parse_args()

    index = scan_addons([args.repo, *args.addons, args.odoo / "addons", args.odoo / "odoo" / "addons"])
    roots = client_modules(args.repo)
    try:
        scope = compute_scope(roots, index)
    except OdooCiError as e:
        print(f"scope error (runbot fails to install the same way): {e}")
        return 1
    started = time.time()
    tests = load_index({m: index[m] for m in scope if m in index}, None, cacheable=lambda info: False)
    seconds = time.time() - started
    known = {model for entry in tests.values() for model in entry.models}
    base = merge_base(args.repo, "HEAD", args.base)
    members = model_members(tests, orm_members(args.odoo))
    changes = analyse_changes(args.repo, base, changed_paths(args.repo, base), index, known, members=members)
    selection = select_tests(changes, tests, scope, roots, index, args.version)

    print(f"scope {len(scope)} modules, indexed in {seconds:.1f} s; selected {len(selection.specs)} specs, "
          f"{selection.selected_classes}/{selection.total_classes} classes ({selection.coverage:.1%})")
    for note in changes.notes:
        print(f"note: {note}")
    for model, why in selection.additive.items():
        print(f"additive: {model} <- {why[0]}{f' (+{len(why) - 1} more)' if len(why) > 1 else ''}")
    for spec in selection.specs:
        print(f"  {spec}  <- {selection.reasons[spec][0]}")
    for wanted in args.expect:
        module_spec = wanted.split(":")[0]
        hit = wanted in selection.specs or module_spec in selection.specs
        print(f"{'HIT ' if hit else 'MISS'} {wanted}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
