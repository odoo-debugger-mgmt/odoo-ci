# First-Run Path Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A new user follows one obvious path: `odoo-ci config init` → `odoo-ci doctor --repo .` → `odoo-ci run`.
Each setup command ends with one "next:" line saying what to do now, and the guide has a "First run" section the
README points to.

**Architecture:** `doctor.next_step` picks doctor's "next:" line from its checks: the fix of the first FAIL, or
`odoo-ci run` for the checked repo. `cli.doctor_command` prints it after the checklist and adds it to `--json`.
`config init`'s closing line becomes pasteable when run inside a client repo, and its `--json` gains `next` too. Docs:
a "First run" section in `docs/guide.md`, the README's install block points to it, and `docs/cli-json.md` documents
the new `next` fields.

**Tech Stack:** Python 3.12, Typer, rich, pytest.

**Spec:** `docs/superpowers/specs/2026-10-29-setup-flow-design.md`, section "E. First-run path and docs" (and Goal 5).

Work on a branch `first-run` from `main`.

## Global Constraints

- CLAUDE.md rules: TDD (failing test first); commit after each task, message ending
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; stage files explicitly (never `git add -A`).
- Non-interactive: a "next:" line is printed text, never a prompt.
- The JSON contract only grows: `doctor --json` and `config init --json` gain a `"next"` string; nothing else
  changes. Doctor's exit codes are unchanged (1 on any FAIL, else 0), and so are config init's.
- Spec texts: doctor all green → `odoo-ci run` in the repo; doctor with FAILs → the fix of the first FAIL, in
  doctor's order; `config init` → doctor.
- Doctor with no config already says "no config at <path>" with the fix "create it with `odoo-ci config init`, then
  check it with `odoo-ci doctor`" (`config.load_config`). That satisfies the spec's "no config: `odoo-ci config
  init`" check. Keep the text; Task 1 pins it with a test.
- README stays at most 45 lines (`tests/test_docs.py`).

## Calls this plan makes (check these)

- **No client repo checked:** "all green" can't mean `odoo-ci run` when doctor ran outside a client repo (no
  `--repo`, and the current folder is not one). The line is then
  `next: check a client repo: odoo-ci doctor --repo PATH`.
- **Warnings count as green:** WARNs never block the next step, as they never fail doctor.
- **Run in another repo:** after `doctor --repo PATH` for a repo other than the current folder, the line is
  `next: odoo-ci run --repo <PATH>` (shell-quoted).
- **`config init` inside a client repo:** when the current folder is in a client repo, its closing line becomes
  `next: odoo-ci doctor` (doctor checks the current repo by default). Elsewhere it stays the spec's
  `next: odoo-ci doctor --repo <a client repo>`. This closes the backlog item "the placeholder is not pasteable"
  where possible.
- Only `config init` and `doctor` get a "next:" line, the two setup commands the spec names.

## Review Focus

- **A FAIL whose `fix` is empty** (an unexpected check-itself-failed line has one; a future check might not) → the
  next line still says something useful: `next: fix "<name>": <detail>`. Test in Task 1.
- **`doctor --repo PATH` from inside another git repo** → the run line names PATH, not the current folder. Test in
  Task 1.
- **A repo path with a space** → `--repo` is shell-quoted in the next line. Test in Task 1.
- **`--json` purity** → the next line appears only as the `next` field, never as extra stdout text. Test in Task 1.
- **The current folder is a git repo but not a client repo** (doctor skips it) → treated as "no client repo
  checked". Test in Task 1.

---

### Task 1: "next:" lines for doctor and config init

**Files:**
- Modify: `src/odoo_ci/doctor.py` (`is_client_repo`, `next_step`; `check_repo` uses `is_client_repo`)
- Modify: `src/odoo_ci/cli.py` (`doctor_command`, the end of `config_init`, `_init_json`)
- Modify: `docs/cli-json.md` (Doctor and Config init sections: the `next` field, "since 2026-11-03")
- Test: `tests/test_doctor.py`, `tests/test_cli.py`

**Interfaces:**
- Produces:
  - `doctor.is_client_repo(path: Path) -> bool`: `any(path.glob("*/__manifest__.py"))`, the test `check_repo`
    already applies to an implied repo.
  - `doctor.next_step(checks: list[Check], repo: Path | None, cwd: Path) -> str` returns the command or text,
    without "next: ". `repo` is the checked client repo, or None when no client repo was checked:
    - first FAIL in `checks` order → its `fix`, else `fix "<name>": <detail>`;
    - otherwise, `repo` is None → `check a client repo: odoo-ci doctor --repo PATH`;
    - otherwise, `repo` is the git root of `cwd` → `odoo-ci run`;
    - otherwise → `odoo-ci run --repo <shlex.quote(str(repo))>`.
  - `doctor --json` → `{"ok", "checks", "next"}`; text mode prints `next: <step>` (bold) after `render_checks`.
  - `config init`: closing line `next: odoo-ci doctor` when `is_client_repo` of the current folder's git root, else
    `next: odoo-ci doctor --repo <a client repo>`. `config init --json` gains `"next"` with the same text, without
    "next: ". The nothing-written case (`action: "none"`) uses the step that fixes it:
    `run the commands in versions.*.notes, then odoo-ci config init`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_doctor.py
FAIL1, FAIL2 = doctor.Check("postgres", doctor.FAIL, "down", "start PostgreSQL"), doctor.Check("data", doctor.FAIL, "x", "y")

def test_next_step_is_the_fix_of_the_first_fail(tmp_path):
    ok = doctor.Check("config", doctor.OK, "c")
    assert doctor.next_step([ok, FAIL1, FAIL2], None, tmp_path) == "start PostgreSQL"
    assert doctor.next_step([doctor.Check("repo", doctor.FAIL, "broken")], None, tmp_path) == 'fix "repo": broken'

def test_next_step_when_green_runs_the_checked_repo(tmp_path):
    repo = make_repo(tmp_path / "psae acme", {"psae_x/__manifest__.py": manifest()})
    warn = doctor.Check("chrome", doctor.WARN, "no chrome", "install it")
    assert doctor.next_step([warn], repo, repo / "psae_x") == "odoo-ci run"
    assert doctor.next_step([warn], repo, tmp_path) == f"odoo-ci run --repo {shlex.quote(str(repo))}"
    assert doctor.next_step([warn], None, tmp_path) == "check a client repo: odoo-ci doctor --repo PATH"

def test_doctor_with_no_config_points_to_config_init(tmp_path):
    [check] = doctor.run_checks(tmp_path / "missing.toml", None)
    assert check.detail.startswith("no config at ") and "odoo-ci config init" in check.fix
    assert doctor.next_step([check], None, tmp_path).startswith("create it with `odoo-ci config init`")

# tests/test_cli.py
def test_doctor_ends_with_the_next_step_and_puts_it_in_json(monkeypatch, tmp_path): ...
    # monkeypatch cli.run_checks → [config ok, postgres FAIL]; output ends with "next: start PostgreSQL";
    # --json stdout parses and has "next" == "start PostgreSQL", and no "next:" text elsewhere on stdout
def test_doctor_in_a_git_repo_that_is_not_a_client_repo_says_to_check_one(monkeypatch, tmp_path): ...
def test_doctor_with_repo_elsewhere_names_it_in_the_run_line(monkeypatch, tmp_path): ...
def test_config_init_in_a_client_repo_says_odoo_ci_doctor(monkeypatch, tmp_path): ...
    # chdir into a client repo: last line "next: odoo-ci doctor"; elsewhere the placeholder line; --json "next"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_doctor.py tests/test_cli.py -k "next or doctor or config_init"`
Expected: FAIL — `AttributeError: module 'odoo_ci.doctor' has no attribute 'next_step'`.

- [ ] **Step 3: Implement** per the Interfaces. In `doctor_command`, the checked repo passed to `next_step` is
  `target` when `--repo` was given, or when the implied `target` passes `is_client_repo`; otherwise None.

- [ ] **Step 4: Run the tests**

Run: `uv run --extra dev python -m pytest -q tests/test_doctor.py tests/test_cli.py tests/test_docs.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/doctor.py src/odoo_ci/cli.py docs/cli-json.md tests/test_doctor.py tests/test_cli.py
git commit -m "doctor and config init end with one next: line (and a next field in --json)"
```

---

### Task 2: "First run" in the guide; README; record

**Files:**
- Modify: `docs/guide.md` (new `## First run` section right after `## What it does`), `README.md` (Install block),
  `tests/test_docs.py` (`GUIDE_SECTIONS` gains `"## First run"`; a test that the section names the three commands
  in order and the README mentions "First run")
- Modify: `docs/backlog.md` (the "next: placeholder not pasteable" line under "Config discovery (2026-11-03 review)":
  done inside a client repo, still a placeholder elsewhere), `docs/superpowers/specs/2026-10-29-setup-flow-design.md`
  (status line: E built, setup flow complete)
- Create: `docs/handoff/<date>-first-run-done.md`

**Interfaces:**
- Consumes: Task 1's exact next-line texts (quote them in the guide).

- [ ] **Step 1: Write the failing doc test**

```python
def test_guide_first_run_walks_the_three_commands_in_order():
    guide = (ROOT / "docs" / "guide.md").read_text()
    section = guide.split("## First run")[1].split("\n## ")[0]
    positions = [section.index(c) for c in ("odoo-ci config init", "odoo-ci doctor --repo", "odoo-ci run")]
    assert positions == sorted(positions) and "next:" in section
    assert "First run" in (ROOT / "README.md").read_text()
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run --extra dev python -m pytest -q tests/test_docs.py`
Expected: FAIL — `IndexError` (no "## First run").

- [ ] **Step 3: Write the section.** Three numbered steps, each saying what it checks and what its "next:" line
  tells you:
  1. `odoo-ci config init`: finds the checkouts and venvs, writes the config, runs doctor's checks on it;
  2. `odoo-ci doctor --repo .` in a client repo: config, PostgreSQL, each version's sources (enterprise required,
     remotes reachable without a prompt), venvs, Chrome, the data dir, the daemon (SSH agent), and the repo
     (base branch, dependencies, uncommitted files). Its "next:" line is the fix of the first FAIL, or
     `odoo-ci run`;
  3. `odoo-ci run`: the tests your change can affect.

  Then one line: re-run doctor after each fix until its next line says `odoo-ci run`. Point to Troubleshooting for
  each check. The README Install block shows the three commands, with "First run: `docs/guide.md`" beside it,
  within 45 lines.

- [ ] **Step 4: Full suite, a doctor run on the scratch config, docs; commit**

Run: `uv run --extra dev python -m pytest -q` (expected: all pass; main had 856 passed, 35 skipped).
Run: `ODOOCI_CONFIG=/home/odoo/Dev/.other/odoo-ci-smoke/config-discovery.toml uv run --extra dev python -c "from
odoo_ci.entry import main; main()" doctor` (expected: the checklist, then a "next:" line naming the first FAIL's fix:
in the sandbox, a remote check). Write the handoff: state, what E did, the run, the manual check for the user
(outside the sandbox: `odoo-ci doctor --repo ~/Dev/custom/psae-aimshee` ends with `next: odoo-ci run --repo …` once
green), and that the setup flow (A–E) is complete. Next: the other pending items in
`docs/handoff/2026-10-29-setup-flow-next.md`.

```bash
git add docs/guide.md README.md tests/test_docs.py docs/backlog.md \
        docs/superpowers/specs/2026-10-29-setup-flow-design.md docs/handoff/<date>-first-run-done.md
git commit -m "Guide: First run (config init, doctor, run); README points to it; handoff"
```
