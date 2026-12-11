# odoo-ci beta (0.2.0b1)

A local runbot for Odoo PS client repos. It runs the tests psxrunbot runs, on your machine, from a
cached database, in parallel workers, and tells you which failures are yours and which already fail
on the base branch. This is a beta: please use it on your real branches and tell us what breaks or
surprises you (see "Feedback" at the end).

## What you need
- Linux, [`uv`](https://docs.astral.sh/uv/), git.
- A local PostgreSQL where your user can create databases. odoo-ci only creates and drops databases
  named `odooci_*`.
- Per Odoo version you test (16.0–19.0): a checkout of `odoo` and of `enterprise` on that version's
  branch, and a venv for it. `odoo-ci config init` finds them by content (under `~/odoo-dev`, `~/odoo`,
  `~/Dev`, `~/src`, `~/work`) and prints the command that creates whatever is missing.
- Chrome or Chromium, for tours and JS tests.
- Disk: about 6 GB per Odoo version for source snapshots, plus template databases in PostgreSQL. An
  install that tests four versions uses about 27 GB.

odoo-ci never modifies your checkouts. It reads them, runs `git fetch`, and exports trees with
`git archive`.

## Install

From the repository (needs read access to it):

```bash
uv tool install --managed-python --python 3.12 git+ssh://git@github.com/odoo-debugger-mgmt/odoo-ci@v0.2.0b1
```

Or from a bundle folder (`odoo-ci-0.2.0b1-<commit>`), which pins every dependency:

```bash
uv tool install --managed-python --python 3.12 ./odoo_ci-0.2.0b1-py3-none-any.whl -c constraints.txt
```

Then, once:

```bash
odoo-ci --version       # odoo-ci 0.2.0b1
odoo-ci config init     # writes ~/.config/odoo-ci/config.toml from the checkouts it finds
odoo-ci doctor          # checks the setup; every problem comes with the command that fixes it
odoo-ci sources fetch   # fetches odoo, enterprise and design-themes for each configured version
```

## Try it

```bash
cd ~/path/to/psae-some-client
git switch some-branch           # a branch with changes against its base (e.g. 18.0)
odoo-ci doctor --repo .          # its last line says what to do next
odoo-ci run                      # the tests your change can affect, followed live
odoo-ci failure <id>             # one failure in full (ids are printed by `run`)
odoo-ci rerun-failed <run-id>    # only the failures, after a fix
odoo-ci run --full               # everything runbot runs (about as long as a runbot build)
odoo-ci explain <run-id>         # why these tests were selected
odoo-ci dashboard                # runs and failures in your browser
```

The first run of a repo builds a template database (a few minutes); later runs reuse it.

**Baselines.** To tell your failures from those that already fail on the base branch, odoo-ci runs
the base branch in the background ("baselines"). They run in a separate, low-priority background
lane with 2 workers, beside your own runs, so they never make you wait. `odoo-ci baseline run` asks
for one now; if one of the project is already running in the background, it asks whether to replace
it or keep it (`--replace` / `--keep`). To run baselines only at night or when you are away, set
`background_hours` and `background_idle_minutes` in `[general]` (see the guide).

`docs/guide.md` is the full guide: the daily loop, reading results, per-repo settings and
troubleshooting. `docs/cli-json.md` is the `--json` contract for scripts and agents, and
`skill/odoo-ci/SKILL.md` is a skill for AI coding agents (it also says how to run odoo-ci from a
sandboxed agent shell).

## Upgrade

```bash
uv tool install --reinstall --managed-python --python 3.12 <the same source, with the new tag or wheel>
odoo-ci daemon restart --when-idle   # the daemon picks up the new code once nothing is running
```

## Remove

```bash
odoo-ci hook uninstall                       # in each repo where you installed the pre-push hook
odoo-ci daemon stop
psql -d postgres -Atc "SELECT datname FROM pg_database WHERE datname LIKE 'odooci\_%'" | xargs -r -n1 dropdb
rm -rf ~/.local/share/odoo-ci ~/.config/odoo-ci
uv tool uninstall odoo-ci
```

## Known issues in this beta
- Your runs use a quarter of your cores as workers, at most 3. A full run takes longer than with more
  workers but leaves the machine usable; to change it, set `workers = N` in `[general]` of
  `~/.config/odoo-ci/config.toml`, then `odoo-ci daemon restart --when-idle`.
- The default of 2 background workers has not been measured on many machines yet. If your own runs
  feel slow while a baseline runs, set `background_workers = 1` in `[general]`.
- `odoo-ci status N` shows a background baseline that waits (for its hours, idle time or memory) as
  `queued`, without the reason; the `status` list and `baseline status` show it.
- Client submodules are not mounted, as on psxrunbot; `doctor --repo` says which modules that leaves
  out.

## Feedback
Open an issue at <https://github.com/odoo-debugger-mgmt/odoo-ci/issues>, one per problem or
suggestion. Please include:
1. `odoo-ci --version`;
2. the output of `odoo-ci doctor --json` right after `config init`, even if everything is green;
3. anything that surprised you or failed: the command and its output;
4. for a run whose result disagrees with psxrunbot: the run id and the psxrunbot build URL.
