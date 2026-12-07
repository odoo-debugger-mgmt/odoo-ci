# odoo-ci

A local, change-aware runbot for Odoo PS client repos: it runs the tests psxrunbot runs, on your
machine, from a cached database, in parallel, and tells you which failures are yours.

## Install

```bash
uv tool install --managed-python --python 3.12 /path/to/odoo-ci
odoo-ci config init     # finds your odoo/enterprise checkouts by content, ends with doctor's checks
odoo-ci doctor --repo . # in a client repo: checks the setup; its last line says what to do next
odoo-ci run             # once doctor's next line says so
```

First run, step by step: `docs/guide.md`, section "First run". Beta testers: `docs/beta.md` (install from
a tag or a bundle, upgrade, remove, known issues, feedback as GitHub issues); `scripts/build_beta.sh <dir>`
builds the bundle from a clean commit.

## Use

```bash
cd ~/Dev/custom/psae-acme
odoo-ci run                      # the tests your change can affect, followed live
odoo-ci failure 345              # one of your failures in full
odoo-ci rerun-failed 12          # only the failures, after a fix
odoo-ci run --full               # everything runbot runs, before review
odoo-ci explain 12               # why these tests
```

- **User guide:** `docs/guide.md` (setup, the daily loop, reading results, troubleshooting).
- **JSON contract for agents:** `docs/cli-json.md`; skill: `skill/odoo-ci/SKILL.md`.
- **Design:** `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`.

## Development

```bash
uv sync --extra dev --managed-python --python 3.12
uv run pytest                                   # unit tests (+ PostgreSQL tests if psql is present)
ODOOCI_TEST_ODOO=~/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=~/odoo-dev/venv-18.0 uv run pytest   # + real Odoo
```
