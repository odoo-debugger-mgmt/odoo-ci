# Tracing overhead (roadmap row 15), 2026-10-22

Why: phase 6 (traced impact map) goes ahead only if a traced baseline costs less than 1.5× an untraced one
(threshold set before measuring, `docs/superpowers/plans/2026-10-22-traced-impact-map.md`).

Setup: `psae-aimshee` (scratch clone `~/Dev/.other/odoo-ci-phase3/repos/psae-aimshee`, base `origin/staging`), Odoo 18.0
and enterprise from `~/odoo-dev`, venv `venv-18.0` (Python 3.12.3). One Odoo process each, on fresh clones of the
same base template, run one after the other on an otherwise idle machine. Specs: the four client modules plus
`/sale` and `/stock` (255 post_install tests: 249 passed, 6 skipped in every variant). Script:
`~/Dev/.other/odoo-ci-coverage/measure_coverage.py` (coverage installed with `--target` beside the venv, with
`pysqlite3` because this Python has no `_sqlite3`).

| variant | wall time | ratio |
|---|---|---|
| plain | 244.6 s | 1.00 |
| odoo-ci tracer (`ODOOCI_TRACE_ROOTS`, `sys.monitoring` PY_START, DISABLE per code object, re-armed per test) | 223.1 s | 0.91 |
| `coverage run`, `dynamic_context = test_function`, `source` = client tree | 413.7 s | 1.69 |

- The tracer's cost is below the noise of one run (0.91: the traced run happened to be faster). It recorded 66
  client functions, 306 (test, function) pairs, 181 KB of events.
- Coverage costs 1.69× (line events in client code, context switches per test); `coverage json --show-contexts`
  then takes 0.1 s here; 767 (line, test) pairs over 33 files, 134 tests with a context.
- Decision: **go**, with the odoo-ci tracer, not coverage. `[general] trace` defaults to `true`. Function
  granularity (the spec's §8 choice) is what selection uses anyway.
- Caveat: one project, one subset of modules; a full baseline traces more code, but the per-test cost is one
  callback per distinct client function, so it stays proportional to the client code each test reaches.
