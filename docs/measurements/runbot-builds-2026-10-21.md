# psxrunbot builds, 2026-10-21

Why: `config.DEFAULT_EXCLUDE_TESTS` is a snapshot of the tests psxrunbot excludes. It was taken on
2026-10-01 for 18.0 only. This note refreshes it for 16.0–19.0 and records how psxrunbot now splits a
branch into builds (17.0–19.0).

Logs are under `https://psrunbotNN.odoo.com/runbot/static/build/<id>-<v>/logs/`. Those folders have
directory listings and no Cloudflare check. `psxrunbot.odoo.com` build pages do have one: curl gets a
"Checking your browser" page. Line 2 of each `.txt` log is the command.

## Excluded tests

The exclusions are the `-` tags that runbot's known errors add to every test build
(`_disabling_tags`, appended after the step's own tags: `build_config.py:822-839`). The at_install
builds carry the same ones (806586, 806967).

| version | build | log | date | exclusions |
|---|---|---|---|---|
| 16.0 | 789683 (psrunbot11) | `all_at_install.txt` | 2026-10-01 | none (`--test-tags -post_install`) |
| 17.0 | 806587 (psrunbot12), batch 692616 | `test_post_install.txt` | 2026-10-21 | `-/sale_management/tests/test_sale_ui.py:TestUi.test_04_portal_sale_signature_without_name_tour` |
| 18.0 | 806968 (psrunbot12), batch 692772 | `test_post_install.txt` | 2026-10-21 | the same three as on 2026-10-01 (step0.md) |
| 19.0 | 806845 (psrunbot11), batch 692724 | `test_post_install.txt` | 2026-10-21 | none |

- 16.0 did not use the build layout below (as of 2026-10-01). Its evidence is three weeks older than the others.
- Odoo 17.0's tag selector accepts the `.py` path form (`odoo/tests/tag_selector.py`), and the test exists
  in `sale_management/tests/test_sale_ui.py`.

## Build layout (17.0–19.0)

A branch is now tested by up to five builds. Their ids are close but not adjacent (builds of other batches
interleave), and they can sit on different hosts. Each row's examples are one batch per version, in the order
19.0, 18.0, 17.0; a test build's `restore.txt` names the install_all build it restores (`wget …/build/<id>-<v>/logs/<id>-<v>-all.zip`):

| build | command | examples |
|---|---|---|
| `install_all` | `-i <client roots>`, no tests. The DB is zipped as `<id>-<v>-all.zip` | 806842 (psrunbot11), 806956 (psrunbot12), 806583 (psrunbot11) |
| `test_at_install` | fresh DB, `-i <roots> --test-tags -post_install,<excl>` | 806844, 806967, 806586 |
| `test_post_install` | restores the install_all zip (its `restore.txt`); `--test-tags -:WebSuite.test_unit_desktop,-at_install,/<every module on the addons path>,<excl>` | 806845, 806968, 806587 |
| `test_js_suite` | restores the same zip; `--test-tags :WebSuite.test_unit_desktop,<excl>` | 806846, 806971, 806588 |
| `precommit` | `pre-commit run --all-files` when the repo has `.pre-commit-config.yaml`, else skipped | 806585 (17.0, skipped) |

- **The desktop JS suite runs in a build of its own.** It is not excluded: `-:WebSuite.test_unit_desktop` in
  the post_install build only moves it to `test_js_suite`. odoo-ci already runs it as a shard of its own
  (`sharding._leaves`). `test_unit_desktop` does not exist in 16.0/17.0 (their `web/tests/test_js.py` has
  `test_js`), so the 17.0 tags carry it without effect.
- **The `/module` list changes nothing today.** In Odoo, `/module` without a tag means "standard tests of that
  module". The list holds every module on the addons path: 1229 / 1344 / 1437 for 17.0 / 18.0 / 19.0, the same
  as odoo + enterprise + client. psxrunbot builds it in its step config (`make_module_test_tags`,
  `build_config.py:96`). Runbot also has a `keep_modified_modules` filter that would restrict it to modified
  modules (backlog).
- **The post_install DB is a fresh install of the head** (restored from `install_all`). This confirms gap 3 of
  `runbot-coverage.md` for 17.0–19.0.
- **pre-commit:** none of the 18 client repos in `~/Dev/custom` has a `.pre-commit-config.yaml` (2026-10-21).
- On 2026-10-01 (the step0 logs in `~/Dev/.other/claude-session-recovery/runbot-logs/`), the post_install
  command had neither `-:WebSuite.test_unit_desktop` nor the `/module` list.

## How to refresh

1. Find a recent post_install build per version (a build id from a batch page, or a URL from a colleague).
2. `curl -s https://psrunbotNN.odoo.com/runbot/static/build/<id>-<v>/logs/test_post_install.txt | sed -n 2p`.
   The host number varies (11, 12, 13 so far). A 404 on the folder means another host.
3. The exclusions are the `-` tags other than `-at_install`, `-post_install` and `-:WebSuite.test_unit_desktop`.
   They come after the `/<module>` list.
4. The batch's other builds have nearby ids, but not adjacent ones, and may be on another host. The post_install
   build's `restore.txt` (line 2) names its install_all build. Its at_install and JS-suite builds are a few ids
   away: check that their `-i` list and `restore.txt` match.
