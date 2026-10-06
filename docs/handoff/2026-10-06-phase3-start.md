# Handoff — 2026-10-06: Phases 1–2 done, Phase 3 planned

## State
- **Built and verified (on `main`):** Step 0 measurements, Phases 1–2, runbot fidelity (Task 11b),
  class/method sharding (Task 12b). 130 tests pass, including real Odoo 18; the runner tests
  also pass on 16.0, 17.0 and 19.0.
- **Parity proven:** a full run on psae-aimshee PR #28 (sources pinned to runbot's commits)
  reproduced runbot's 91 post_install failures exactly, plus the 2 at_install failures, in
  29.6 min (runbot: 82 + 8 min). Details: `docs/measurements/step0.md` (`## Parity`).
- **The user's own install works.** odoo-ci is installed with uv's managed Python 3.12.14 and
  configured by `config init`. Its first real run (`changed` mode, psae-aimshee) passed with
  2 tests.
  - **The user fixed their venvs:** `venv-18.0` now has websocket-client, phonenumbers and
    pdfminer.six; `venv-16.0` has `setuptools<81`.
- **Spec phase order was revised after Step 0** (spec, *Delivery phases*). Next is Phase 3:
  static selection + `explain` + baseline labels (new/baseline).
- **Git:** `main` is 3 commits ahead of `origin/main` (backlog, spec phase status, Phase 3
  plan) plus this handoff. They are not pushed; push only when the user asks.

## Next: execute the Phase 3 plan
`docs/superpowers/plans/2026-10-05-odoo-ci-phase3-selection-baseline.md`: 9 tasks.
- Tasks 1–8 are unit-heavy plus a few real-Odoo runner tests.
- Task 9 measures:
  - a replay of the Step 0 PRs through the selector (needs `gh` clones of
    psae-sharjah-government and psae-alan-technology-llc);
  - a real fast → basecheck → background baseline loop on aimshee#28. The baseline takes
    about 30 min.
- Recommended executor: **native** (`superpowers:executing-plans`): the plan carries the full
  code and the tasks depend closely on each other. The final whole-branch review needs a
  reviewer. If the session must not spawn agents unless asked, ask the user, or self-review
  and say so.
- One deliberate deviation in the plan to keep visible: rule (b) selects **test classes that
  mention the touched model** (not whole modules). Task 9 measures it; do not "fix" it toward
  module-level without data.

## Useful artifacts (scratch, not in git)
| Path | What |
|---|---|
| `~/Dev/claude-session-recovery/runbot-logs/` | real psxrunbot logs (aimshee PR #28 at_install/post_install, staging-master, sharjah #115/#116, alan #44) |
| `~/Dev/odoo-ci-step0/` | Step 0 work dir: `env.sh`, `src/` (odoo/enterprise/aimshee exported at runbot's commits), `venv/` (overlay with runbot's test packages; no longer needed now that venv-18.0 has them), `replay/*.diff` (PR diffs), `execution-ledger.md` (rulings of the previous plan) |
| `~/Dev/odoo-ci-smoke/` | `config.toml` (al-gheena smoke), `config-parity.toml` (18.0 pinned to runbot commits `2bce6a999c4e` / `cbe7b36fe9d`, 5 workers), `psae-aimshee/` (clone at PR #28 head `8053638`), `parity-data/` (store + run dirs of parity runs 1–4) |
| `~/Dev/odoo-ci-testdata*` | `ODOOCI_TEST_DATA` dirs for the real-Odoo tests per version |
| PostgreSQL `odooci_tpl_*`, `odooci_m0_tpl` | cached templates from tests/smoke/Step 0; safe to drop when not needed. `odooci_run_3` may belong to the user's own daemon: leave it. |

## Lessons from executing the previous plan
- Long Odoo runs: start them with `run_in_background` (a plain `&` dies with the sandboxed shell)
  and wait with an `until` loop; do not run timed measurements while other Odoo tests run.
- `odoo-ci run --json` returns `{"run_id": N}`; `status`/`--wait` return the run with `id`.
- The executing-plans `task-done` script stops silently if the test command prints nothing:
  use a command with output (e.g. `grep -c`).
- Real-Odoo surprises found only by running for real (now fixed, keep them in mind):
  - l10n auto-install;
  - Odoo's metatests feeding errors to throwaway results (bootstrap);
  - `rerun-failed` filtering out at_install tests;
  - duplicate at_install results in full runs.
