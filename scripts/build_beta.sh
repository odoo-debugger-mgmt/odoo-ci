#!/usr/bin/env bash
# Build a beta bundle: the wheel, pinned dependencies, the tester README, the guide, the JSON contract
# and the agent skill, as <out>/odoo-ci-<version>-<commit>/ and a .tar.gz of it.
# Usage: scripts/build_beta.sh <output dir>
# Builds only from a clean tree (tracked files), so the bundle is exactly the named commit.
set -euo pipefail

out=${1:?usage: scripts/build_beta.sh <output dir>}
repo=$(cd "$(dirname "$0")/.." && pwd)

if [ -n "$(git -C "$repo" status --porcelain --untracked-files=no)" ]; then
    echo "build_beta: commit your changes first (the bundle is named after HEAD)" >&2
    exit 1
fi
if grep -q FEEDBACK_CHANNEL "$repo/docs/beta.md"; then
    echo "build_beta: docs/beta.md still says FEEDBACK_CHANNEL: say where testers send feedback" >&2
    exit 1
fi

version=$(python3 -c 'import sys, tomllib; print(tomllib.load(open(sys.argv[1], "rb"))["project"]["version"])' \
          "$repo/pyproject.toml")
commit=$(git -C "$repo" rev-parse --short HEAD)
name="odoo-ci-$version-$commit"
mkdir -p "$out"
out=$(cd "$out" && pwd)
stage="$out/$name"
rm -rf "$stage" "$stage.tar.gz"
mkdir -p "$stage/docs" "$stage/skill/odoo-ci"

uv build --wheel --out-dir "$stage" "$repo"
uv export --project "$repo" --frozen --no-hashes --no-emit-project --quiet -o "$stage/constraints.txt"
cp "$repo/docs/beta.md" "$stage/README.md"
cp "$repo/docs/guide.md" "$repo/docs/cli-json.md" "$stage/docs/"
cp "$repo/skill/odoo-ci/SKILL.md" "$stage/skill/odoo-ci/"
tar -czf "$stage.tar.gz" -C "$out" "$name"
echo "$stage.tar.gz"
