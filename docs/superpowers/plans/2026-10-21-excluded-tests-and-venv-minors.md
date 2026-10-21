# Excluded Tests Refresh and Venv Minors — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `DEFAULT_EXCLUDE_TESTS` matches psxrunbot's builds of 2026-10-21 for every version, the evidence
is recorded, and four small venv/git inaccuracies are fixed: a BOM, pip-compile lines, a Python 3.7 venv
and non-ASCII file names in `changed_paths`.

**Architecture:** Data and docs change in `config.py` and `docs/measurements/`. `venvcheck.parse_requirements`
becomes tolerant of the BOM and pip-compile output, and `venvcheck.PROBE` falls back to `pkg_resources`.
`gitutil.changed_paths` reads NUL-separated output. No new modules, no JSON contract change.

**Tech Stack:** Python 3.12, `packaging`, git CLI, pytest, `uv`.

**Spec:** the design agreed in chat on 2026-10-21, recorded below. Background: `docs/handoff/2026-10-21-uncommitted-files-done.md`
("Handover: next step"), `docs/measurements/runbot-coverage.md` gaps 3, 4, 13, `docs/backlog.md` "Excluded tests drift".
Runbot source: `~/Dev/.other/runbot/runbot/models/build_config.py:96` (`make_module_test_tags`), `:822-839`
(step `test_tags` + `_disabling_tags` auto tags).

## Design decisions (agreed with the user on 2026-10-21)

- **Excluded tests per version** (the known-error auto tags of the builds below; at_install builds carry the same ones):
  - 16.0: none. Evidence: at_install build 789683 of 2026-10-01 (16.0 does not use the new build layout).
  - 17.0: `-/sale_management/tests/test_sale_ui.py:TestUi.test_04_portal_sale_signature_without_name_tour`
  - 18.0: unchanged, the three tags of 2026-10-01.
  - 19.0: none.
- **`-:WebSuite.test_unit_desktop` is not an exclusion.** psxrunbot (17.0–19.0) moved that suite into a build of
  its own; odoo-ci already runs it as its own shard. Nothing changes in sharding.
- **The `/module` list in the post_install tags** (every module on the addons path) changes nothing today:
  recorded in the measurements and the backlog only.
- **No refresh command now.** The backlog item keeps the recipe.
- **Venv minors:** BOM, pip-compile lines (tab before `#`, `--hash=…`, `\` continuations), Python 3.7 probe
  (fallback to `pkg_resources`, else a clear "cannot list" message), and the real-Odoo venv assertion no longer
  depends on `venv-18.0` being in sync.
- **`changed_paths` with `-z`** (deferred minor of the last handoff).

Calls made while planning (not discussed with the user; flag them in the handoff):
- The BOM is stripped once, in `parse_requirements`, which every requirement reader goes through (run warning,
  doctor's version check, doctor's repo check). `gitutil.show_file` stays unchanged ("unstripped" content).
- The Python 3.7 failure message comes from the probe itself (`SystemExit` text), so the existing
  "could not list the project venv's packages: …" warning and doctor FAIL carry it with no new code path.

## Evidence (for Task 1's measurements file)

Logs are on `https://psrunbotNN.odoo.com/runbot/static/build/<id>-<v>/logs/` (directory listings, no Cloudflare
check, unlike `psxrunbot.odoo.com` build pages). Line 2 of each `.txt` log is the command.

| version | build | log | date | exclusions found |
|---|---|---|---|---|
| 16.0 | 789683 (psrunbot11) | `all_at_install.txt` | 2026-10-01 | none (`--test-tags -post_install`) |
| 17.0 | 806587 (psrunbot12), batch 692616 | `test_post_install.txt` | 2026-10-21 | the sale_management tour |
| 18.0 | 806968 (psrunbot12), batch 692772 | `test_post_install.txt` | 2026-10-21 | the 3 of 2026-10-01 |
| 19.0 | 806845 (psrunbot11), batch 692724 | `test_post_install.txt` | 2026-10-21 | none |

Build layout of 17.0–19.0 (neighbouring build ids):

| build | command | examples |
|---|---|---|
| `install_all` | `-i <client roots>`, no tests; the DB is zipped (`<id>-<v>-all.zip`) | 806842 (19.0), 806959 (18.0) |
| `test_at_install` | fresh DB, `-i <roots> --test-tags -post_install,<excl>` | 806844, 806967, 806586 |
| `test_post_install` | restores the install_all zip; `-:WebSuite.test_unit_desktop,-at_install,/<every module on the addons path>,<excl>` | 806845, 806968, 806587 |
| `test_js_suite` | restores the same zip; `:WebSuite.test_unit_desktop,<excl>` | 806846, 806964 / 806971, 806588 |
| `precommit` | `pre-commit run --all-files` when the repo has `.pre-commit-config.yaml`, else skipped | 806585 (17.0, skipped) |

Notes for the file:
- In Odoo, `/module` without a tag means "standard tests of that module". All modules are listed
  (1229 / 1344 / 1437 for 17.0 / 18.0 / 19.0, the same as odoo + enterprise + client), so the effect is nil
  today. psxrunbot builds this list in its step config (`make_module_test_tags`). Runbot also has a
  `keep_modified_modules` filter that would restrict it to modified modules.
- `test_unit_desktop` does not exist in 16.0/17.0 (`web/tests/test_js.py` has `test_js` there), so the 17.0
  tags carry it without effect.
- The post_install DB is a fresh install of the head (restored from install_all), which confirms gap 3 for 17.0–19.0.
- None of the 18 client repos in `~/Dev/custom` has a `.pre-commit-config.yaml` (2026-10-21).
- On 2026-10-01 (step0 logs in `~/Dev/.other/claude-session-recovery/runbot-logs/`) the post_install
  command had neither `-:WebSuite.test_unit_desktop` nor the `/module` list.

## Global Constraints

- TDD: the failing test first, watched failing for the right reason.
- Commit after each task; stage files explicitly; messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `PROBE` runs inside the project venv: stdlib only, and it must stay valid Python 3.7 syntax (no walrus in
  f-strings or 3.8+ syntax; the probe already avoids f-strings).
- Never write in `~/Dev/custom` or `~/odoo-dev`.
- Tests: `uv run --extra dev python -m pytest -q`; real Odoo with the env vars of `CLAUDE.md`, as a background task.

## Review Focus

1. A pip-compile file's requirement followed by `--hash` lines and then an indented `# via` comment line: the
   requirement is read once, with its pin, and the comment is not glued to it (Task 2 test
   `test_pip_compile_output_is_read`).
2. A `#egg=` URL fragment (no whitespace before `#`) is not taken for a comment (Task 2 test
   `test_hash_in_a_url_is_not_a_comment`).
3. A requirements file with a BOM *and* CRLF line ends (Windows editors): the first requirement is read (Task 2
   test `test_a_bom_does_not_hide_the_first_requirement`).
4. A Python 3.8+ venv that also has `pkg_resources` keeps using `importlib.metadata`, so the first-of-two-installs
   rule is unchanged (the existing `test_probe_keeps_the_first_of_two_installs_like_import_does` stays green).
5. A changed file whose name has a space, a quote or non-ASCII characters is reported as is, and so its module
   counts as changed (Task 4 test `test_changed_paths_keep_unusual_file_names`).

---

### Task 1: Refresh the excluded tests and record the evidence

**Files:**
- Modify: `src/odoo_ci/config.py:18-26`
- Modify: `tests/test_config.py:90-110`
- Create: `docs/measurements/runbot-builds-2026-10-21.md`
- Modify: `docs/measurements/runbot-coverage.md` (Missing 3, 4, 13; Covered 1 and 2)
- Modify: `docs/backlog.md` ("Excluded tests drift"; new pre-commit and `keep_modified_modules` items)
- Modify: `docs/guide.md:9-10`

**Interfaces:**
- Produces: `DEFAULT_EXCLUDE_TESTS: dict[str, tuple[str, ...]]` with keys `"16.0"`, `"17.0"`, `"18.0"`, `"19.0"`.

- [ ] **Step 1: Update the test.** In `test_exclude_tests_default_per_version_and_explicit_override`, keep the
  18.0 and override assertions and replace `assert cfg.versions["17.0"].exclude_tests == ()` with:

```python
    assert cfg.versions["17.0"].exclude_tests == (
        "-/sale_management/tests/test_sale_ui.py:TestUi.test_04_portal_sale_signature_without_name_tour",)
    assert DEFAULT_EXCLUDE_TESTS["16.0"] == () and DEFAULT_EXCLUDE_TESTS["19.0"] == ()
```

- [ ] **Step 2: Run it and watch it fail** on the 17.0 assertion.
  Run: `uv run --extra dev python -m pytest -q tests/test_config.py -k exclude_tests`

- [ ] **Step 3: Update `DEFAULT_EXCLUDE_TESTS`.** All four keys. The comment above it says where the values come from
  (psxrunbot's known-error auto tags, as found in build logs) and points to `docs/measurements/runbot-builds-2026-10-21.md`.
  Each entry gets a short comment with its build id and date, e.g. `# build 806587, 2026-10-21`. 16.0's comment
  says the evidence is an at_install build of 2026-10-01. 18.0's three tags stay exactly as they are.

- [ ] **Step 4: Run the test again** (same command). Expected: PASS. Then run the whole unit suite: no other
  test should depend on 17.0 having no exclusions. If one does, fix it there.

- [ ] **Step 5: Write `docs/measurements/runbot-builds-2026-10-21.md`** from the "Evidence" section above:
  - the two tables;
  - the notes;
  - a "How to refresh" paragraph: find a recent post_install build per version; curl
    `https://psrunbotNN.odoo.com/runbot/static/build/<id>-<v>/logs/test_post_install.txt`; the `-` tags after
    `/<modules>` and other than `-at_install`/`-post_install`/`-:WebSuite.test_unit_desktop` are the exclusions.
    Neighbouring ids (±2) hold the batch's other builds. `psxrunbot.odoo.com` pages need a browser that passes Cloudflare.

  Match the tone of `step0.md`.

- [ ] **Step 6: Update the docs:**
  - **`runbot-coverage.md`:**
    - Missing 4: odoo-ci's line becomes "snapshot of 2026-10-21 for 16.0–19.0 (16.0 from 2026-10-01)".
    - Missing 3: add that 17.0–19.0 post_install restores an `install_all` build of the head [L, 2026-10-21].
    - Missing 13: psxrunbot runs a `precommit` build (pre-commit when the repo has a config) [L]; odoo-ci has no
      equivalent; none of the local client repos has a config.
    - Covered 1 and 2: name the `test_js_suite` build and the `/module` list (no effect today).
  - **`backlog.md`:**
    - "Excluded tests drift": the snapshot date becomes 2026-10-21, and the item gets the curl recipe
      (log hosts, no Cloudflare). Keep "maybe with a command that imports them".
    - New item: pre-commit parity (run `pre-commit` when the client repo has `.pre-commit-config.yaml`; 0 of 18 repos today).
    - New item: watch the post_install `/module` list; if psxrunbot switches to `keep_modified_modules`, runbot
      stops testing unmodified modules and odoo-ci's full runs test more than runbot does.
  - **`guide.md:10`:** "built in for 18.0" becomes "built in for 17.0 and 18.0".

- [ ] **Step 7: Run `tests/test_docs.py`** (it checks the docs against the code).
  Run: `uv run --extra dev python -m pytest -q tests/test_docs.py`. Expected: PASS.

- [ ] **Step 8: Commit** `src/odoo_ci/config.py tests/test_config.py docs/measurements/runbot-builds-2026-10-21.md docs/measurements/runbot-coverage.md docs/backlog.md docs/guide.md`
  with the message "Excluded tests: psxrunbot builds of 2026-10-21 for 16.0–19.0; build layout recorded".

### Task 2: Requirement files with a BOM or written by pip-compile

**Files:**
- Modify: `src/odoo_ci/venvcheck.py:99-111` (`parse_requirements`)
- Test: `tests/test_venvcheck.py`

**Interfaces:**
- Produces: `parse_requirements(text: str) -> list[Requirement]`, same signature; it now also accepts a leading
  `\ufeff`, comments after any whitespace, `--hash` options and `\` continuations.

- [ ] **Step 1: Write the failing tests:**

```python
def test_a_bom_does_not_hide_the_first_requirement():
    text = "\ufeffpolib==1.1.1\r\nbabel==2.9.1\r\n"
    assert [str(r) for r in venvcheck.parse_requirements(text)] == ["polib==1.1.1", "babel==2.9.1"]


def test_pip_compile_output_is_read():
    text = ("babel==2.9.1 \\\n"
            "    --hash=sha256:aaa \\\n"
            "    --hash=sha256:bbb\n"
            "    # via -r requirements.in\n"
            "polib==1.1.1\t# pinned\n"
            "lxml==5.2.1 --hash=sha256:ccc ; python_version >= \"3.8\"\n")
    assert [str(r) for r in venvcheck.parse_requirements(text)] == [
        "babel==2.9.1", "polib==1.1.1", 'lxml==5.2.1; python_version >= "3.8"']


def test_hash_in_a_url_is_not_a_comment():
    text = "pkg @ https://example.com/pkg.zip#egg=pkg\n"
    assert [r.url for r in venvcheck.parse_requirements(text)] == ["https://example.com/pkg.zip#egg=pkg"]
```

- [ ] **Step 2: Run them and watch them fail.**
  Run: `uv run --extra dev python -m pytest -q tests/test_venvcheck.py -k "bom or pip_compile or url_is_not"`.
  Expected: the BOM test fails because the first name is missing; the pip-compile test fails because `polib` is
  missing (the tab comment) and `babel` is missing (the continuation). The URL test may already pass; keep it as
  a guard.

- [ ] **Step 3: Implement the changes in `parse_requirements`:**
  - drop one leading `\ufeff`;
  - join each line ending in `\` with the next one;
  - remove comments with `re.sub(r"(^|\s)#.*", "", line)`;
  - remove `--hash` options with `re.sub(r"\s--hash[=\s]\S+", "", line)`;
  - then the existing skip rules: empty lines, lines starting with `-`, and lines that do not parse.

  Update the docstring: it now names pip-compile output and the BOM.

- [ ] **Step 4: Run the whole `tests/test_venvcheck.py`.** Expected: all PASS, including
  `test_lines_that_are_not_requirements_are_skipped`.

- [ ] **Step 5: Commit** `src/odoo_ci/venvcheck.py tests/test_venvcheck.py` with the message "venv check: read
  requirement files with a BOM or written by pip-compile".

### Task 3: The probe on a venv without importlib.metadata (Python 3.7)

**Files:**
- Modify: `src/odoo_ci/venvcheck.py:32-58` (`PROBE`)
- Test: `tests/test_venvcheck.py`

**Interfaces:**
- Consumes: `probe(python: Path) -> VenvInfo` and `VenvProbeError` (unchanged).
- Produces: in `PROBE`, `importlib.metadata` when it imports, else `pkg_resources.working_set` (`project_name`,
  `version`), else `SystemExit` with the message `cannot list packages: Python <x.y> has no importlib.metadata
  and the venv has no pkg_resources (setuptools)`.

- [ ] **Step 1: Write the failing tests.** They simulate Python 3.7 by blocking `importlib.metadata` in front of
  `PROBE`, with a fake `pkg_resources` on `PYTHONPATH`. The odoo-ci venv has no setuptools. Use the `script`
  helper in the style of the existing probe tests: a shell wrapper around `sys.executable`.

```python
def blocked_metadata_python(tmp_path, pkg_resources: str | None) -> Path:
    """An interpreter where `import importlib.metadata` fails, as on Python 3.7."""
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text("import sys\nsys.modules['importlib.metadata'] = None\n")
    if pkg_resources is not None:
        (site / "pkg_resources.py").write_text(pkg_resources)
    return script(tmp_path / "python", f'PYTHONPATH={site} exec {sys.executable} "$@"')


def test_probe_falls_back_to_pkg_resources(tmp_path):
    python = blocked_metadata_python(tmp_path, (
        "class D:\n    def __init__(self, n, v): self.project_name, self.version = n, v\n"
        "working_set = [D('Foo_Bar', '1.0'), D('foo-bar', '2.0'), D('polib', '1.1.1')]\n"))
    found = venvcheck.probe(python)
    assert found.packages == {"foo-bar": "1.0", "polib": "1.1.1"}
    assert found.markers["python_version"]


def test_probe_without_metadata_or_pkg_resources_says_why(tmp_path):
    python = blocked_metadata_python(tmp_path, None)
    with pytest.raises(venvcheck.VenvProbeError, match="no importlib.metadata.*no pkg_resources"):
        venvcheck.probe(python)
```

  If `sitecustomize` does not load in the test venv (`-I`/`-S` not used, so it should), put the block at the
  start of a `-c` wrapper instead. The test must still fail before the change for the right reason: the probe
  crashes on `import importlib.metadata`.

- [ ] **Step 2: Run them and watch them fail.** Expected: `VenvProbeError` mentioning `importlib.metadata` /
  `ModuleNotFoundError` for the first test, and a message without "pkg_resources" for the second.

- [ ] **Step 3: Change `PROBE`.** Import `importlib.metadata` in a `try`. On `ImportError`, iterate
  `pkg_resources.working_set`; if that import fails too, `raise SystemExit(<message above>)` with `%`-formatting
  of `platform.python_version_tuple()[:2]`. Keep the first-seen rule (same `key` normalisation) for both sources.
  Keep the file 3.7-compatible.

- [ ] **Step 4: Run the whole `tests/test_venvcheck.py`.** Expected: all PASS, including
  `test_probe_keeps_the_first_of_two_installs_like_import_does` and `test_probe_lists_the_packages_of_a_real_interpreter`.

- [ ] **Step 5: Commit** `src/odoo_ci/venvcheck.py tests/test_venvcheck.py` with the message "venv check:
  fall back to pkg_resources on Python 3.7, else say why".

### Task 4: `changed_paths` reads NUL-separated names

**Files:**
- Modify: `src/odoo_ci/gitutil.py:56-69`
- Test: `tests/test_gitutil.py`

**Interfaces:**
- Consumes: `_nul_split(text: str) -> list[str]` (existing, `gitutil.py`).
- Produces: `changed_paths(repo, base_sha, head=None) -> list[str]`, same signature. Names are no longer C-quoted.

- [ ] **Step 1: Write the failing test** in the style of `test_changed_paths_include_uncommitted_and_untracked`:

```python
def test_changed_paths_keep_unusual_file_names(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest()})
    base = rev_parse(repo, "HEAD")
    write_files(repo, {"a/données.xml": "1", 'a/say "hi".py': "2"})
    commit_all(repo, "odd names")
    head = rev_parse(repo, "HEAD")
    write_files(repo, {"a/new é.py": "3"})
    assert changed_paths(repo, base, head=head) == ["a/données.xml", 'a/say "hi".py']
    assert changed_paths(repo, base) == ["a/données.xml", "a/new é.py", 'a/say "hi".py']
```

- [ ] **Step 2: Run it and watch it fail.** Expected: the names come back quoted (`"a/donn\303\251es.xml"`).
  Run: `uv run --extra dev python -m pytest -q tests/test_gitutil.py -k changed_paths`

- [ ] **Step 3: Add `-z`** to the `git diff --name-only` and `git ls-files --others` calls, and split their
  output with `_nul_split` instead of `splitlines()`. The bytecode filter stays.

- [ ] **Step 4: Run `tests/test_gitutil.py tests/test_changes.py`.** Expected: all PASS.

- [ ] **Step 5: Remove the deferred minor** about `changed_paths` and `-z` from `docs/backlog.md`, if it is listed
  there (it is in the 2026-10-21 handoff's "Deferred minors").

- [ ] **Step 6: Commit** `src/odoo_ci/gitutil.py tests/test_gitutil.py` (plus `docs/backlog.md` if changed) with
  the message "changed_paths: NUL-separated names, so quoted and non-ASCII file names count".

### Task 5: Real-Odoo venv assertion, full verification, roadmap and handoff

**Files:**
- Modify: `tests/test_runner_odoo.py:75`
- Modify: `docs/roadmap.md` (tick row 2)
- Create: `docs/handoff/2026-10-2x-excluded-tests-done.md` (the date of the day it is written)

- [ ] **Step 1: Decouple the assertion.** Replace line 75 with a check that the venv check ran and did not misfire
  (probe or parse failure), whatever the state of `venv-18.0`:

```python
    venv = [w for w in run["warnings"] if "venv" in w]  # advisory, depends on how venv-18.0 is kept
    assert all(w.startswith("the project venv differs from what runbot installs:") for w in venv), venv
```

- [ ] **Step 2: Run the unit suite.** Run: `uv run --extra dev python -m pytest -q`. Expected: all pass. The skips
  are the real-Odoo tests.

- [ ] **Step 3: Run the real-Odoo suite (18.0) as a background task** with the env vars from `CLAUDE.md`.
  Expected: everything passes (455 on the last run, plus nothing new: no real-Odoo test is added here).

- [ ] **Step 4: Tick roadmap row 2** in `docs/roadmap.md`, with what was found (build layout, pre-commit) in one line.

- [ ] **Step 5: Write the handoff** in the format of `docs/handoff/2026-10-21-uncommitted-files-done.md`:
  - state;
  - the planning calls listed under "Design decisions";
  - test counts;
  - deferred minors;
  - "Next" (roadmap #3 "Baseline, different error");
  - the prompt for the next agent.

- [ ] **Step 6: Commit** `tests/test_runner_odoo.py docs/roadmap.md docs/handoff/<file>` with the message
  "Handoff: excluded tests refreshed, venv minors".
