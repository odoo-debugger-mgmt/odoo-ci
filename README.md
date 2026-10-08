# odoo-ci

A local, change-aware runbot for Odoo PS client repos. It installs a client repo's modules
and everything they depend on into a cached template database once, then runs Odoo tests
(changed modules, chosen modules, previous failures, or everything) in parallel workers and
keeps structured results that people and AI agents can read.

Design: `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`.

## Install

```bash
uv tool install --managed-python --python 3.12 /path/to/odoo-ci
odoo-ci config init          # imports Odoo 16–19 profiles from ~/Dev/odools.toml (--from to change)
odoo-ci sources fetch        # fetches origin/<version> of odoo/enterprise/design-themes
odoo-ci sources status
```

Requirements: Python ≥3.12 (for odoo-ci), local PostgreSQL where your user can create
databases, one venv per Odoo version, Chrome for tours. Config:
`~/.config/odoo-ci/config.toml` (or `ODOOCI_CONFIG`). Data: `~/.local/share/odoo-ci`.

Each Odoo venv also needs the test-only packages runbot's image has but Odoo's
`requirements.txt` does not list. Without `websocket-client`, Odoo silently **skips every
tour and JS suite**; odoo-ci warns when they are missing:

```bash
~/odoo-dev/venv-18.0/bin/python -m pip install websocket-client phonenumbers pdfminer.six
```

Runbot fidelity defaults: runbot's known-broken tests are excluded per version
(`exclude_tests` in config.toml; built-in for 18.0); full runs add an at_install part on a
fresh database, like runbot's at_install build; client submodules (e.g. `psae-internal`)
are **not** on the addons path, because runbot does not mount them. Set
`submodules = true` in the repo's `.odoo-ci.toml` if yours does.

## Use

```bash
cd ~/Dev/custom/psae-acme
odoo-ci run                      # fast: only the tests your change can affect, followed live (Ctrl-C detaches)
odoo-ci watch 12                 # follow a run again; odoo-ci status shows this repo's runs
odoo-ci explain 12               # why each test was selected
odoo-ci failures 12 --label new  # failures that are yours (baseline = already failing on the base branch)
odoo-ci failure 345              # traceback, log tail, screenshots
odoo-ci rerun-failed 12 --wait   # only the failures
odoo-ci run --full --wait        # everything runbot runs; do this before asking for review
odoo-ci baseline status          # the base-branch run used for the labels
```

The daemon starts on first use (`odoo-ci daemon status|start|stop`). It fetches the configured
Odoo sources once a day; runs always use exported snapshots of the tracked branches, never
your working checkouts of Odoo.

After each run the daemon labels failures `new` or `baseline` by comparing with a full run of
the base branch (`odoo-ci baseline …`), which it queues in the background when the sources or
the base commit change. Interactive runs always go first: a running baseline is paused and
requeued. Turn background baselines off with `background_baselines = false` in `[general]`.

Per-repo settings, optional, in `<repo>/.odoo-ci.toml`:

```toml
base_branch = "staging"         # default: origin/staging, then origin/<version>, main, master
modules = ["psae_x", "psae_y"]  # default: installable modules at the repo root
exclude_modules = []
demo = false                    # default: the Odoo version's own default
```

## AI agents

Agents use the CLI with `--json` (contract: `docs/cli-json.md`). The skill in
`skill/odoo-ci/SKILL.md` teaches the run → failures → fix → rerun loop; copy it into your
agent's skills directory or ship it with psae-ai.

## Development

```bash
uv sync --extra dev --managed-python --python 3.12
uv run pytest                                   # unit tests (+ PostgreSQL tests if psql is present)
ODOOCI_TEST_ODOO=~/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=~/odoo-dev/venv-18.0 uv run pytest   # + real Odoo
```
