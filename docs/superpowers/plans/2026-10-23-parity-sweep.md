# Runbot parity (backlog sweep 5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** close the backlog's "Runbot parity", "Setup and configuration" and "From the runbot source / excluded
tests drift" items that odoo-ci can do alone.

**Spec:** `docs/superpowers/specs/2026-10-02-odoo-ci-design.md`; `docs/measurements/runbot-coverage.md` (gap 13);
runbot source `~/Dev/.other/runbot` (`commit.py` export, `dockerfile_data.xml`).

## Global Constraints
- Never modify developer checkouts: pre-commit runs on an export, never in the checkout.
- JSON contract: add fields, never change meaning.

## Review Focus
- `export-ignore` set through a pattern in a parent `.gitattributes`, or unset (`-export-ignore`) below it.
- A path referenced from code that is only a substring of another (`data/x.csv` vs `data/x.csv.bak`).
- pre-commit absent, a pre-commit that rewrites files, a hook that needs the network.
- An exclusion list read from a log whose command line has other `-` tags (`-at_install`, `-post_install`, `-:WebSuite…`).

---

### Task 1: committed files `git archive` leaves out
`gitutil.export_ignored(repo, paths) -> list[str]` (`git check-attr export-ignore -z --stdin` over the module
folders' tracked files, value `set`). `find_uncommitted` adds them as `Uncommitted(path, ignored=False, effect, why,
export_ignored=True)` classified like untracked files; the warning item says `export-ignore in .gitattributes`.
- [ ] `test_export_ignored_files_are_files_runbot_does_not_see`.

### Task 2: files the module's code refers to
A path still `other` after classification is `tests` when a committed text file of its module (`.py`, `.xml`, `.js`,
`.csv`, `.scss`) contains its path within the module or its `module/path` form: `referenced in <file>`.
- [ ] `test_a_file_read_by_code_or_shown_in_a_view_is_not_other`.

### Task 3: doctor: system tools and renderPM
`check_system_tools(which)`: WARN listing those of `faketime`, `ocrmypdf` missing (runbot's image has them,
`dockerfile_data.xml`), fix `sudo apt install …`. `image_packages(info)`: `RUNBOT_IMAGE_PACKAGES` plus `rl-renderPM`
when reportlab ≥ 4 (runbot's Ubuntu deb includes renderPM; reportlab 4 needs it for barcodes).
- [ ] `test_missing_system_tools_warn`, `test_reportlab_4_needs_rl_renderpm`.

### Task 4: refresh the excluded tests from a runbot build
`odoo-ci config exclusions SOURCE [--version V]`: SOURCE a build log URL or file; prints the `exclude_tests`
TOML for that version from the log's `--test-tags` (specs starting with `-/` or `-.`; not `-at_install`,
`-post_install`, `-:Suite…` build-split tags). `config.exclusions_from_log(text) -> list[str]`.
- [ ] `test_exclusions_are_read_from_a_build_command_line` (the parity logs' line), CLI test.

### Task 5: pre-commit, as psxrunbot's `precommit` build
When the client repo has `.pre-commit-config.yaml`, a run (not baseline/basecheck) runs `pre-commit run
--all-files` on an export of HEAD (`git archive` into the run dir, `git init` + `git add` there), with
`PRE_COMMIT_HOME` under the data dir. Exit ≠ 0 → a `precommit` error result with the output tail; pre-commit
missing → a run warning. `runner.run_precommit(tree: Path, data_dir: Path, run: Callable) -> dict | None`.
- [ ] `test_precommit_failure_is_an_error_result` (fake pre-commit on PATH), `test_no_config_no_precommit`,
  `test_missing_precommit_warns`.
