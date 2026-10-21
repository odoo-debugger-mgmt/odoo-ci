# odoo-ci — notes for agents

A local, change-aware copy of psxrunbot (Odoo PS's CI) for client repos. One daemon
(FastAPI on 127.0.0.1) runs Odoo tests from cached template databases in parallel workers.
CLI `odoo-ci` (Typer, `--json` everywhere) is its client. Python package in `src/odoo_ci/`.

## Read first
- Design: `docs/superpowers/specs/2026-10-02-odoo-ci-design.md` (phase status at the end).
- Evidence behind the design: `docs/measurements/step0.md` (real runbot logs, parity, replay).
- JSON contract (stable — add fields, never change meaning): `docs/cli-json.md`.
- Deferred work: `docs/backlog.md`; order and timeline: `docs/roadmap.md`. Latest handoff:
  `docs/handoff/` (newest file).
- Plans: `docs/superpowers/plans/` (executed with the superpowers skills; checkbox steps).

## Layout
`config.py` (config.toml, per-version sources/venv, `exclude_tests`) · `manifest.py`, `scope.py`
(module index, dependency closure) · `gitutil.py`, `project.py` (resolve a repo: version,
base ref, `.odoo-ci.toml`) · `sources.py` (`git archive` exports of odoo/enterprise per commit)
· `store.py` (SQLite) · `bootstrap.py` (runs *inside the project venv*; patches Odoo's test
result class to stream NDJSON events) · `pgdb.py`, `odoo_cmd.py`, `worker.py` (DBs, odoo-bin
args, one Odoo process) · `templates.py` (template DB per key) · `testspec.py`, `sharding.py`,
`runner.py` (one run end to end) · `daemon/` (app, executor, fetcher) · `cli.py`, `client.py`.

## Develop
```bash
uv sync --extra dev --managed-python --python 3.12   # pyenv's 3.12.3 here lacks sqlite3
uv run --extra dev python -m pytest -q              # unit + PostgreSQL tests
ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 \
  ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata \
  uv run --extra dev python -m pytest -q             # + real Odoo (~20 min: run in the background)
```
Other versions: add `ODOOCI_TEST_VERSION=16.0|17.0|19.0` with that version's paths (test data:
`~/Dev/.other/odoo-ci-testdata-<v>`). `python -m pytest` because the `.venv` was created before the
repo moved here (its script shebangs still name `~/Dev/odoo-ci`); `--extra dev` keeps pytest installed.

## Rules
- TDD: write the test, watch it fail for the right reason, then the code. Bugs get a failing test first.
- Commit after each task; messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  Stage files explicitly (never `git add -A`: `.mcp.json` and `.claude/` are local). Push only when the user asks.
- Never modify developer checkouts (odoo, enterprise, client repos): read-only git, `git fetch`,
  `git archive` only. Experiments on a client repo go in a clone (e.g. under `~/Dev/.other/odoo-ci-smoke`).
- Every database odoo-ci creates or drops starts with `odooci_`.
- `bootstrap.py` imports only the stdlib at module level. Static analysis never imports Odoo.

## Runbot behaviour the code relies on (from real logs, see step0.md)
- A branch is tested as separate builds: **at_install** (fresh DB, `-i <repo-root modules>
  --test-tags -post_install`) and **post_install** (installed DB, `--test-tags -at_install`).
  Without `-at_install`, Odoo 16–19 also run at_install tests on an existing DB.
  odoo-ci never does that: prepare installs/updates without tests, workers always pass
  `-at_install`, and at_install tests run in a fresh-database part (`runner.at_install_plan`).
  On an installed DB, columns of modules loaded later break their INSERTs (NOT NULL).
- Per-version excluded tests (`DEFAULT_EXCLUDE_TESTS` in config.py; three for 18.0).
- Client **submodules are not mounted** (addons path = repo + odoo + enterprise).
- Runbot's image has `websocket-client`, `phonenumbers`, `pdfminer.six`; without
  `websocket-client` Odoo silently *skips* every tour and JS suite.
- Odoo exit codes: 0 ok, 1 some test failed, 255 could not initialize (install failure).
- Odoo 18+ auto-installs country-specific `l10n_*` modules only for companies in that country;
  never compute "modules to install" as `scope - installed` (see `scope.modules_to_install`).
- Tests that freeze time (freezegun) log fake timestamps and nonsense setUp/tearDown durations.

## This machine / sandbox
- Sandboxed shell cannot write `~/.cache`, `~/.config`, `~/.local`: put scratch data under
  `~/Dev/...` (test data `ODOOCI_TEST_DATA`, configs via `ODOOCI_CONFIG`). Temp files: `$TMPDIR`.
- GitHub (SSH and API) is blocked inside the sandbox; read-only `gh` calls need the sandbox off.
  PyPI works with `allowed_domains` pypi.org / files.pythonhosted.org.
- Odoo sources: `~/odoo-dev/odoo-<v>`, `~/odoo-dev/enterprise-<v>`, venvs `~/odoo-dev/venv-<v>`
  (created by uv: no pip — use `uv pip install --python ~/odoo-dev/venv-<v>/bin/python …`).
- Client repos: `~/Dev/custom/<repo>` (psae-aimshee, psae-al-gheena-pharma).
- The user installs odoo-ci with `uv tool install --managed-python --python 3.12 /home/odoo/Dev/.other/odoo-ci`
  and runs it outside the sandbox; their config is `~/.config/odoo-ci/config.toml`.
- This repo and its scratch data live under `~/Dev/.other/` (`odoo-ci`, `odoo-ci-testdata*`,
  `odoo-ci-phase3`, `odoo-ci-smoke`). Runbot's source, for reference: `~/Dev/.other/runbot`
  (read-only; findings in `docs/backlog.md`).
