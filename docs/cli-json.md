# odoo-ci JSON contract

Every command accepts `--json` and prints one JSON object on stdout. Errors print
`odoo-ci: <message>` on stderr and exit 2. Fields may be added; existing fields keep their
meaning.

## Run (`odoo-ci status N --json`, `odoo-ci run --wait --json`)

```json
{
  "id": 12, "mode": "changed", "status": "failed", "phase": null,
  "project_name": "psae-acme", "project_root": "/home/me/Dev/custom/psae-acme", "version": "18.0",
  "args": {"repo": "...", "mode": "changed", "modules": [], "tags": null, "from_run": null},
  "head_sha": "…", "base_sha": "…", "dirty": 1,
  "snapshot": {"odoo": "…", "enterprise": "…"},
  "tags_spec": "/psae_x,/psae_y", "workers": 2,
  "counts": {"pass": 40, "fail": 1, "error": 1, "skip": 2},
  "warnings": ["submodule psae-internal is not initialized …"],
  "error": null, "created_at": 1790000000.0, "started_at": 1790000001.0, "finished_at": 1790000100.0
}
```

- `status`: `queued` → `running` → `passed` | `failed` | `error` | `cancelled` | `aborted`.
- `phase` while running: `resolve`, `sources`, `template`, `prepare`, `tests`.
- `failed`: at least one `fail` or `error` result. `error`: the run could not complete (see `error`).

`odoo-ci run --json` without `--wait` prints `{"run_id": 12}`. `odoo-ci status --json` without an
id prints `{"runs": [<run>, …]}` (newest first).

## Results (`odoo-ci results N --json`, `odoo-ci failures N --json`)

```json
{"results": [{"id": 345, "run_id": 12, "test_id": "odoo.addons.sale.tests.test_sale.TestSale.test_x",
              "module": "sale", "klass": "TestSale", "method": "test_x", "status": "fail",
              "duration": 1.2, "message": "AssertionError: 1 != 2", "label": null, "worker": 0}]}
```

- `status`: `pass` | `fail` | `error` | `skip`.
- `test_id` `install`: the module install/upgrade failed before tests. `log:<logger>`: an ERROR
  log line outside an assertion (`klass`/`method`: the test running at the time, if any).
- `label` is reserved for Phase 5 (`new`, `baseline`, `flaky`).

## Result detail (`odoo-ci failure ID --json`)

All result fields plus `traceback`, `log_tail` (last lines of the worker log), `logfile` and
`screenshots` (PNG paths, tours only).

## Sources (`odoo-ci sources status --json`)

```json
{"versions": {"18.0": {"odoo": {"path": "/home/me/odoo-dev/odoo-18.0", "branch": "origin/18.0", "sha": "…"}}},
 "last_fetch": "1790000000.0", "last_fetch_results": {"18.0/odoo": "ok"}}
```

## Exit codes

`0` ok / run passed · `1` run failed · `2` error, run error/cancelled/aborted, bad usage ·
`3` `--wait` timed out (the run keeps going; poll `odoo-ci status N`).
