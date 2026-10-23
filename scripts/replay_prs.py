"""Replay fast-mode selection over merged PRs, Phase 3 rules vs classified changes (measurement only).

usage: uv run python scripts/replay_prs.py REPO PRS_JSON OUT_TSV ODOO_SRC [ADDONS_DIR ...] [--cache DIR]
PRS_JSON: `gh pr list -R OWNER/REPO --state merged --limit 60 --json number,headRefName,headRefOid,mergeCommit,title`.
REPO must be a scratch clone with the PR heads fetched (`git fetch origin '+refs/pull/*/head:refs/pr/*'`):
the script checks out each PR head and runs `git clean -fdx` there. It refuses a REPO without a
`.git/odoo-ci-scratch` file (`touch REPO/.git/odoo-ci-scratch`) unless --i-know-it-is-a-scratch-clone.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from odoo_ci.changes import analyse_changes
from odoo_ci.errors import OdooCiError
from odoo_ci.gitutil import changed_paths, export_tree, merge_base
from odoo_ci.index import load_index, model_members, orm_members
from odoo_ci.manifest import scan_addons
from odoo_ci.scope import client_modules, compute_scope
from odoo_ci.selector import select_tests
from odoo_ci.ui import reason_rule

BASE_BRANCHES = {"staging", "pre-production", "preproduction", "main", "master", "temp-staging",
                 "staging-backup", "production", "16.0", "17.0", "18.0", "19.0"}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def other_version(branch: str, version: str) -> str | None:
    """The Odoo version a branch name targets when it is not `version` (`19.0-123-x` on 18.0)."""
    m = re.match(r"(\d+\.\d+)-", branch)
    return m[1] if m and m[1] != version else None


RULES = ("a", "b", "b'", "c", "d", "e", "f", "g", "t")  # the TSV's per-rule columns: they sum to new_sel
RULE_LETTERS = {"changed": "a", "dependent": "a", "newly": "a", "model": "b", "view": "b'", "impact": "c",
                "browser": "e", "traced": "t", "other": "b"}


def rule_of(reason: str) -> str:
    """The spec's rule letter for a selection reason (ui.reason_rule names them)."""
    rule = reason_rule(reason)
    if rule == "checks":
        return next((letter for prefix, letter in (("checks every view", "d"), ("renders every report", "g")) if
                     reason.startswith(prefix)), "f")
    return RULE_LETTERS[rule]


def per_rule(selection, tests) -> Counter:
    count: Counter = Counter()
    for spec in selection.specs:
        if ":" in spec:
            count[rule_of(selection.reasons[spec][0])] += 1
        else:
            entry = tests.get(spec[1:])
            count[rule_of(selection.reasons[spec][0])] += sum(
                1 for t in (entry.tests if entry else ()) if t.post_install and t.standard)
    return count


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("prs", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("odoo", type=Path)
    parser.add_argument("addons", type=Path, nargs="*")
    parser.add_argument("--cache", type=Path, default=None)
    parser.add_argument("--version", default="18.0")
    parser.add_argument("--i-know-it-is-a-scratch-clone", dest="scratch", action="store_true",
                        help="REPO is a clone this script may reset (checkout -f, clean -fdx)")
    args = parser.parse_args()
    if not args.scratch and not (args.repo / ".git" / "odoo-ci-scratch").exists():  # inside .git: clean -fdx keeps it
        parser.error(f"{args.repo}: this script resets the repo (checkout -f, clean -fdx); pass a scratch clone with "
                     "a .git/odoo-ci-scratch file, or --i-know-it-is-a-scratch-clone")

    std = [*args.addons, args.odoo / "addons", args.odoo / "odoo" / "addons"]
    orm = orm_members(args.odoo)
    prs = [p for p in json.loads(args.prs.read_text())
           if p["headRefName"] not in BASE_BRANCHES and p["mergeCommit"]
           and other_version(p["headRefName"], args.version) is None]
    cols = ["pr", "title", "files", "total", "phase3_sel", "phase3_cov", "new_sel", "new_cov",
            *RULES, "additive_models", "error"]
    with args.out.open("w") as out:
        out.write("\t".join(cols) + "\n")
        for pr in sorted(prs, key=lambda p: p["number"]):
            row = {"pr": pr["number"], "title": pr["title"][:50]}
            try:
                git(args.repo, "-c", "advice.detachedHead=false", "checkout", "-qf", pr["headRefOid"])
                git(args.repo, "clean", "-qfdx")
                base = merge_base(args.repo, "HEAD", pr["mergeCommit"]["oid"] + "^1")
                index = scan_addons([args.repo, *std])
                roots = client_modules(args.repo)
                scope = compute_scope(roots, index)
                tmp = Path(tempfile.mkdtemp(prefix="replay-base-"))
                try:
                    export_tree(args.repo, base, tmp)
                    try:
                        base_scope = compute_scope(client_modules(tmp), scan_addons([tmp, *std]))
                    except OdooCiError:  # the base itself does not resolve: every added dep is new
                        base_scope = None
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
            except (subprocess.CalledProcessError, OdooCiError) as e:
                row["error"] = str(getattr(e, "stderr", "") or e).strip()[-100:]
                out.write("\t".join(str(row.get(c, "")) for c in cols) + "\n")
                continue
            tests = load_index({m: index[m] for m in scope if m in index}, args.cache,
                               cacheable=lambda info: not info.path.is_relative_to(args.repo))
            known = {m for e in tests.values() for m in e.models}
            paths = changed_paths(args.repo, base)
            before = select_tests(analyse_changes(args.repo, base, paths, index, known),
                                  tests, scope, roots, index, args.version, base_scope=base_scope)
            changes = analyse_changes(args.repo, base, paths, index, known,
                                      members=model_members(tests, orm),
                                      view_models={xmlid: model for e in tests.values() for xmlid, model in e.views})
            after = select_tests(changes, tests, scope, roots, index, args.version, base_scope=base_scope)
            rules = per_rule(after, tests)
            row.update(files=len(paths), total=after.total_classes,
                       phase3_sel=before.selected_classes, phase3_cov=round(before.coverage, 3),
                       new_sel=after.selected_classes, new_cov=round(after.coverage, 3),
                       additive_models=",".join(after.additive), **{r: rules[r] for r in RULES})
            out.write("\t".join(str(row.get(c, "")) for c in cols) + "\n")
            print(json.dumps(row), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
