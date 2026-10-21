# Venv Check Against requirements.txt Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** odoo-ci compares the project venv with what runbot installs: every `requirements.txt` in the build (Odoo's, enterprise's if any, the client repo's) plus runbot's three test packages. It reports missing packages and versions that differ from the pins, in one run warning and in `odoo-ci doctor`.

**Architecture:**
- A new module `venvcheck.py` lists the venv's packages with one subprocess. odoo-ci itself, never the venv, parses the requirement files with `packaging` and evaluates their markers against the venv's Python.
- It replaces `worker.missing_test_deps`. The runner adds one warning per run; doctor checks each version's sources and the repo's own file.

**Tech Stack:** Python 3.12, `packaging` (new runtime dependency), Typer, pytest, `uv`.

**Spec:** the backlog item "Broader venv check" (`docs/backlog.md`, "Setup and configuration") and runbot's `_make_pip_command` (`~/Dev/.other/runbot/runbot/models/build.py:1557`): `pip install -r <repo>/requirements.txt` for every commit of the build that has one. The design was agreed with the user in chat on 2026-10-20; it is recorded under Design decisions.

## Design decisions (agreed with the user on 2026-10-20)

- **Measured first:** the user's four venvs (16.0–19.0, Python 3.12) match Odoo's pins exactly: 41–44 applicable lines each, none missing, none different. So warning on a version difference is not noise. Listing a venv's packages takes about 80 ms (`importlib.metadata`), so we check on every run with no cache. That covers the backlog's "once per venv" concern.
- **What is checked:**
  - for a run, the `requirements.txt` at the root of each exported source (`odoo`, and `enterprise`/`design-themes` when they have one; today they do not) and of the client tree the run tests;
  - runbot's image extras that Odoo does not list: `websocket-client`, `phonenumbers`, `pdfminer.six`, checked for presence only;
  - for 16.0, `setuptools<81`, which provides `pkg_resources`.
  - Runbot's other image packages are checked by doctor only, never in runs (user's choice, 2026-10-21). The list is `RUNBOT_IMAGE_PACKAGES`: the `python3-*` packages of runbot's default image (`runbot/data/dockerfile_data.xml:74`) that Odoo 18 or enterprise imports and that are neither in Odoo's `requirements.txt` nor in the three test packages: `aiosmtpd`, `paramiko`, `xmlsec`, `dbfread`, `google-auth`, `PyJWT`, `mock`, `suds`. Without them, Odoo skips the tests that need them (e.g. `base` `TestIrMailServerSMTPD` without `aiosmtpd`). psxrunbot's own image may differ; the list comes from runbot's default.
- **Two outcomes per requirement:**
  - **missing:** not installed;
  - **differs:** installed, but its version is outside the specifier.
  - Markers are evaluated with the venv's own marker environment (its Python version and platform), so the venv is held to the pins for its Python.
  - URL requirements (`odoo_upgrade @ git+https://…`) are checked for presence only.
  - Lines that are not a requirement (`-r`, `-e`, `--index-url`, bare URLs) and lines that do not parse are skipped. They never fail anything.
- **Run: one warning (user's choice).** It is a single line in `run["warnings"]`, listing what is missing and what differs, and ending with the install command. Different versions are reported too, because runbot installs the pins and another `lxml` or `Werkzeug` can change results. There is no new JSON field: `warnings` are already free text.
- **Doctor:**
  - `<version> venv`: checks the sources' files at their configured branch (`git show <branch>:requirements.txt`, read-only), the extras, and 16.0's setuptools. It lists every gap. It is a WARN, except that 16.0 without `setuptools<81` stays a FAIL ("Odoo 16 cannot start").
  - A new check `<version> image packages`: presence of `RUNBOT_IMAGE_PACKAGES`. WARN `lacks aiosmtpd, paramiko (runbot's image has them: tests needing them are skipped here)` with the install command; OK `runbot's image packages installed`. Separate from `<version> venv`, so the venv check keeps meaning "what runbot installs for every build".
  - A new check `requirements`, with a repo, only when the repo has a `requirements.txt` at its root. It checks that file against the venv of the repo's version and is a WARN with the full list.
- **Fix command:** `worker.install_command(python, specs)`: pip when the venv has pip, else `uv pip install --python …`. `specs` is the exact requirement of each gap, without its marker (`lxml==5.2.1`, `websocket-client`, `'odoo_upgrade @ git+https://…'`; `shlex.quote` leaves `==` pins unquoted), so the command works from any directory.

## Global Constraints

- TDD: write the test, watch it fail for the right reason, then the code. Bugs get a failing test first.
- Commit after each task. Messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files explicitly; never `git add -A` (`.mcp.json`, `.claude/` are local).
- Never modify developer checkouts (odoo, enterprise, client repos under `~/Dev/custom`, anything under `~/odoo-dev`). Read their files only through `git show`/`git archive`, or through odoo-ci's own exports.
- The JSON contract `docs/cli-json.md` is stable: add fields and values, never change what an existing one means.
- `bootstrap.py` imports only the stdlib at module level. Static analysis never imports Odoo. The probe that runs inside the venv uses only the stdlib (the venv may not have `packaging`).
- Unit tests: `uv run --extra dev python -m pytest -q`.
- Real-Odoo tests: prefix with `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/.other/odoo-ci-testdata`.
  - Run them as a harness background task (`run_in_background`); the full suite takes 15–25 minutes.
  - The user's daemon shares PostgreSQL.
- Adding `packaging` needs PyPI: `uv lock` with `allowed_domains` `pypi.org`, `files.pythonhosted.org`.
- Work on a branch `venv-check` cut from `main`. Do not push.

## Review Focus

1. **A venv on another Python than runbot's** (e.g. 3.10 for 17.0). The markers pick the pins for that Python (`Jinja2==3.0.3`, not `3.1.2`), so the venv is not flagged for pins it cannot install. Test in Task 1 (`test_markers_are_evaluated_for_the_venvs_python`).
2. **Requirement files with lines odoo-ci cannot read:** inline `# comments`, `-r base.txt`, `-e .`, `--index-url …`, a bare URL, garbage. They are skipped and never crash a run or doctor. Test in Task 1 (`test_lines_that_are_not_requirements_are_skipped`).
3. **Package name spellings:** `PyPDF2` vs `pypdf2`, `pdfminer.six` vs `pdfminer-six`, `Babel` vs `babel` count as the same package. Test in Task 1 (`test_names_are_compared_canonically`).
4. **Odd installed versions:**
   - a local version (`5.2.1+ubuntu1`) satisfies `==5.2.1`;
   - a version `packaging` cannot parse counts as satisfying (we cannot tell), never as a crash.

   Test in Task 1 (`test_local_and_unparseable_versions_do_not_count_as_different`).
5. **A venv whose Python cannot be probed** during a run (broken interpreter, junk on stdout). The run goes on and gets one warning `could not list the project venv's packages: …`. Test in Task 2 (`test_venv_warning_when_the_probe_fails`).

---

### Task 1: `venvcheck` — probe the venv, compare it with requirements

**Files:**
- Create: `src/odoo_ci/venvcheck.py`
- Modify: `pyproject.toml` (`dependencies`: add `"packaging>=24"`), `uv.lock` (`uv lock`)
- Test: `tests/test_venvcheck.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class VenvInfo: markers: dict[str, str]; packages: dict[str, str]`. `packages` maps the canonical name (`packaging.utils.canonicalize_name`, applied by `probe` in odoo-ci, not in the venv) to the installed version string.
  - `def probe(python: Path) -> VenvInfo`. One `subprocess.run([python, "-c", PROBE])`. It raises `VenvProbeError(OdooCiError)` when the process fails or prints something that is not the expected JSON.
    - `PROBE` is a stdlib-only script. It prints JSON `{"markers": {...}, "packages": {name: version}}`.
    - `markers` has the keys of `packaging.markers.default_environment()`, computed the same way inside the venv.
    - The script must start with `import importlib.metadata` (doctor's fake python in Task 3 matches on that prefix).
  - `@dataclass(frozen=True) class Gap: name: str; spec: str; have: str | None; source: str`.
    - `name`: as written in the requirement.
    - `spec`: the requirement without its marker, e.g. `lxml==5.2.1`, `websocket-client`, `odoo_upgrade @ git+https://…` (`str(Requirement)` with the marker dropped).
    - `have`: the installed version, or `None` when missing.
    - `source`: a label of where the requirement comes from (e.g. `odoo/requirements.txt`, `runbot's image`).
  - `def parse_requirements(text: str) -> list[Requirement]`: skips blank, comment, option (`-…`) and unparseable lines, and strips inline `#` comments.
  - `def compare(info: VenvInfo, requirements: list[Requirement], source: str) -> list[Gap]`:
    - markers are evaluated with `info.markers | {"extra": ""}`;
    - extras (`psycopg[binary]`) are ignored;
    - versions are compared with `specifier.contains(have, prereleases=True)`;
    - a URL requirement or an empty specifier only needs presence;
    - an `InvalidVersion` counts as satisfying.
  - `RUNBOT_IMAGE_PACKAGES = ["aiosmtpd", "paramiko", "xmlsec", "dbfread", "google-auth", "PyJWT", "mock", "suds"]` (doctor only, Task 3).
  - `RUNBOT_EXTRAS = ["websocket-client", "phonenumbers", "pdfminer.six"]` and `def extra_requirements(version: str) -> list[Requirement]`: the extras, plus `setuptools<81` for `"16.0"`.
  - `def describe(gaps: list[Gap], limit: int | None = None) -> str`. Example: `lacks websocket-client, phonenumbers; lxml 5.3.0 (wants ==5.2.1)`. Missing packages come first, then differing ones, in requirement order. With `limit`, each kind shows at most `limit` names, then `and N more`.

- [ ] **Step 1: Add the dependency.** Add `"packaging>=24"` to `[project] dependencies`, then run `uv lock` (allowed domains above). Expected: `uv.lock` lists `packaging` under odoo-ci's dependencies.

- [ ] **Step 2: Write the failing tests** in `tests/test_venvcheck.py`, with a helper `info(packages: dict, python_version="3.12")`. It builds a `VenvInfo` whose markers come from `packaging.markers.default_environment()` with `python_version` overridden and `python_full_version` set to `f"{python_version}.0"`.

```python
def test_probe_lists_the_packages_of_a_real_interpreter():
    found = venvcheck.probe(Path(sys.executable))
    assert found.packages["packaging"]  # odoo-ci's own venv has it
    assert found.markers["python_version"] == "%d.%d" % sys.version_info[:2]

def test_probe_failure_raises(tmp_path):  # a script that exits 1, and one that prints "hello"
    ...  # both raise venvcheck.VenvProbeError

def test_missing_and_different_packages_are_gaps():
    reqs = venvcheck.parse_requirements("lxml==5.2.1\nWerkzeug==3.0.1\nwebsocket-client\npytz\n")
    gaps = venvcheck.compare(info({"lxml": "5.3.0", "werkzeug": "3.0.1", "pytz": "2024.1"}), reqs, "odoo/requirements.txt")
    assert [(g.name, g.spec, g.have) for g in gaps] == [("lxml", "lxml==5.2.1", "5.3.0"),
                                                       ("websocket-client", "websocket-client", None)]
    assert venvcheck.describe(gaps) == "lacks websocket-client; lxml 5.3.0 (wants ==5.2.1)"

def test_markers_are_evaluated_for_the_venvs_python():
    text = "Jinja2==3.0.3 ; python_version <= '3.10'\nJinja2==3.1.2 ; python_version > '3.10'\n" \
           "pypiwin32 ; sys_platform == 'win32'\n"
    reqs = venvcheck.parse_requirements(text)
    assert venvcheck.compare(info({"jinja2": "3.0.3"}, "3.10"), reqs, "x") == []
    assert [g.spec for g in venvcheck.compare(info({"jinja2": "3.0.3"}, "3.12"), reqs, "x")] == ["Jinja2==3.1.2"]

def test_lines_that_are_not_requirements_are_skipped():
    text = ("# comment\n\n-r base.txt\n-e .\n--index-url https://x\nhttps://x/y.whl\n%%garbage%%\n"
            "polib==1.1.1  # pinned\nodoo_upgrade @ git+https://github.com/odoo/upgrade-util@master\n")
    assert [r.name for r in venvcheck.parse_requirements(text)] == ["polib", "odoo_upgrade"]
    gaps = venvcheck.compare(info({"polib": "1.1.1"}), venvcheck.parse_requirements(text), "repo")
    assert [(g.name, g.have) for g in gaps] == [("odoo_upgrade", None)]

def test_names_are_compared_canonically():
    reqs = venvcheck.parse_requirements("PyPDF2==2.12.1\npdfminer.six\nBabel==2.10.3\npsycopg[binary]>=3\n")
    assert venvcheck.compare(info({"pypdf2": "2.12.1", "pdfminer-six": "1", "babel": "2.10.3", "psycopg": "3.2"}),
                             reqs, "x") == []

def test_local_and_unparseable_versions_do_not_count_as_different():
    reqs = venvcheck.parse_requirements("lxml==5.2.1\nfoo==1.0\n")
    assert venvcheck.compare(info({"lxml": "5.2.1+ubuntu1", "foo": "not a version"}), reqs, "x") == []

def test_extras_add_setuptools_for_16_only():
    assert [str(r) for r in venvcheck.extra_requirements("18.0")] == venvcheck.RUNBOT_EXTRAS
    assert "setuptools<81" in [str(r) for r in venvcheck.extra_requirements("16.0")]

def test_describe_limits_each_kind():
    gaps = [venvcheck.Gap(n, n, None, "x") for n in "abcdefg"]
    assert venvcheck.describe(gaps, limit=5) == "lacks a, b, c, d, e and 2 more"
```

- [ ] **Step 3: Run them to verify they fail.** Run: `uv run --extra dev python -m pytest tests/test_venvcheck.py -q`. Expected: FAIL, `ModuleNotFoundError: odoo_ci.venvcheck`.

- [ ] **Step 4: Implement `src/odoo_ci/venvcheck.py`** per the Interfaces block. Module docstring: why (runbot installs every repo's `requirements.txt` plus its image's test packages) and that the probe is stdlib-only.

- [ ] **Step 5: Run them to verify they pass**, then the whole unit suite. Run: `uv run --extra dev python -m pytest -q`. Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml uv.lock src/odoo_ci/venvcheck.py tests/test_venvcheck.py
git commit -m "venvcheck: compare a venv with requirements.txt and runbot's test packages"
```

### Task 2: One run warning for the venv

**Files:**
- Modify: `src/odoo_ci/venvcheck.py` (add `requirement_files`, `venv_warning`)
- Modify: `src/odoo_ci/runner.py:275-281` (replace the `missing_test_deps` block)
- Test: `tests/test_venvcheck.py`, `tests/test_runner_odoo.py`

**Interfaces:**
- Consumes: Task 1's `probe`, `parse_requirements`, `compare`, `extra_requirements`, `describe`, `VenvProbeError`; `worker.install_command(python, packages)`.
- Produces:
  - `def requirement_files(snapshot: Snapshot, tree: Path) -> list[tuple[str, Path]]`. Returns `(label, path)` for each existing `requirements.txt` at the root of `snapshot.revs[name].path` (label `f"{name}/requirements.txt"`, in `snapshot.revs` order) and at `tree` (label `the repo's requirements.txt`).
  - `def venv_warning(python: Path, files: list[tuple[str, Path]], version: str) -> str | None`. Returns `None` when nothing is missing or different. The text is exact:
    - `the project venv differs from what runbot installs: {describe(gaps, limit=5)}.`
    - then, when `websocket-client` is missing: ` Without websocket-client every browser test (tours, JS suites) is skipped here.`
    - then, when anything differs: ` Other versions than runbot's can change test results.`
    - then ` Install: {install_command(python, [g.spec for g in gaps])}`.
    - On `VenvProbeError`: `could not list the project venv's packages: {error}`.

- [ ] **Step 1: Write the failing tests** in `tests/test_venvcheck.py`. Use a `fake_python(tmp_path, packages)` helper: a shell script that prints the probe JSON. Markers come from `default_environment()`; packages are given.

```python
def test_venv_warning_lists_gaps_from_every_file_and_the_extras(tmp_path):
    odoo_req = tmp_path / "odoo-requirements.txt"; odoo_req.write_text("lxml==5.2.1\npolib==1.1.1\n")
    repo_req = tmp_path / "repo-requirements.txt"; repo_req.write_text("odoo_upgrade @ git+https://x/u@master\n")
    python = fake_python(tmp_path, {"lxml": "5.3.0", "polib": "1.1.1", "phonenumbers": "8", "pdfminer.six": "1"})
    text = venvcheck.venv_warning(python, [("odoo/requirements.txt", odoo_req),
                                           ("the repo's requirements.txt", repo_req)], "18.0")
    assert text.startswith("the project venv differs from what runbot installs: "
                           "lacks odoo_upgrade, websocket-client; lxml 5.3.0 (wants ==5.2.1).")
    assert "Without websocket-client" in text and "can change test results" in text
    assert text.endswith(f"Install: uv pip install --python {python} lxml==5.2.1 "
                         "'odoo_upgrade @ git+https://x/u@master' websocket-client")
    assert "\n" not in text

def test_venv_warning_is_none_for_a_matching_venv(tmp_path): ...  # all files and extras satisfied -> None

def test_venv_warning_when_the_probe_fails(tmp_path):
    python = tmp_path / "python"; python.write_text("#!/bin/sh\nexit 3\n"); python.chmod(0o755)
    assert venvcheck.venv_warning(python, [], "18.0").startswith("could not list the project venv's packages: ")

def test_requirement_files_finds_each_source_and_the_tree(tmp_path): ...
    # Snapshot with revs odoo (has requirements.txt) and enterprise (has none), tree with one:
    # [("odoo/requirements.txt", odoo/requirements.txt), ("the repo's requirements.txt", tree/requirements.txt)]
```

The `Install:` list keeps gap order (Odoo's file, the repo's file, then the extras), while `describe` puts missing packages before differing ones.

In `tests/test_runner_odoo.py::test_module_run_reports_every_outcome_and_cleans_up`, add an assertion. The suite's venv is the user's `venv-18.0`, which matches. Pin that the runner wires the check without false positives:

```python
    assert not any("venv" in w for w in run["warnings"])
```

- [ ] **Step 2: Run the unit tests to verify they fail.** Run: `uv run --extra dev python -m pytest tests/test_venvcheck.py -q`. Expected: FAIL, `AttributeError: … has no attribute 'venv_warning'`.

- [ ] **Step 3: Implement** `requirement_files` and `venv_warning` in `venvcheck.py`. In `runner._execute`, replace the `missing_test_deps` block (same place: after `if not specs: return "passed"`):

```python
        warning = venv_warning(env.python, requirement_files(snapshot, tree), project.version)
        if warning:
            self.store.add_warning(run_id, warning)
```

Remove the `missing_test_deps` import from `runner.py`. Keep `RUNBOT_TEST_DEPS` and `missing_test_deps` in `worker.py` (and their test) until Task 3, because `doctor.py` still uses them.

- [ ] **Step 4: Run the unit suite.** Run: `uv run --extra dev python -m pytest -q`. Expected: all pass.

- [ ] **Step 5: Run the touched real-Odoo test** in the background: `<real-Odoo prefix> uv run --extra dev python -m pytest -q tests/test_runner_odoo.py -k test_module_run_reports_every_outcome_and_cleans_up`. Expected: 1 passed.

- [ ] **Step 6: Commit**

```bash
git add src/odoo_ci/venvcheck.py src/odoo_ci/runner.py tests/test_venvcheck.py tests/test_runner_odoo.py
git commit -m "Runs warn once when the venv lacks or differs from what runbot installs"
```

### Task 3: Doctor checks requirements; docs

**Files:**
- Modify: `src/odoo_ci/gitutil.py` (add `show_file`)
- Modify: `src/odoo_ci/doctor.py` (`check_version`, `_repo_checks`; imports)
- Modify: `src/odoo_ci/worker.py:153-169` (remove `RUNBOT_TEST_DEPS` and `missing_test_deps`; keep `install_command`)
- Modify: `docs/cli-json.md` (doctor check list), `docs/guide.md:44-46,122-123`, `docs/backlog.md` (the "Broader venv check" item: keep only what is left, i.e. the image's other extras)
- Test: `tests/test_doctor.py`, `tests/test_gitutil.py`, `tests/test_worker.py` (drop `test_missing_test_deps_lists_packages_the_venv_cannot_import`)

**Interfaces:**
- Consumes: Task 1's `probe`, `parse_requirements`, `compare`, `extra_requirements`, `describe`, `Gap`; `worker.install_command`.
- Produces:
  - `gitutil.show_file(repo: Path, ref: str, path: str) -> str | None`: `git show <ref>:<path>`, or `None` when the file or ref does not exist (read-only).
  - Doctor check names: `<version> venv` (unchanged name), new `<version> image packages` and `requirements`.

Doctor behaviour:
- **`check_version`**, after the existing "does it run" probe:
  - It compares, for each source of the version, `show_file(src.path, src.branch, "requirements.txt")` (labelled `f"{name}/requirements.txt"`), then `extra_requirements(vc.version)`.
  - **FAIL**, when 16.0 has a gap on `setuptools`. The existing text and fix are kept: "lacks setuptools<81 (pkg_resources): Odoo 16 cannot start without it"; the other gaps follow and are also in the fix.
  - **WARN**, for any other gap. The detail is `f"{where} {describe(gaps)}, unlike runbot"`, plus the existing websocket-client sentence when it is missing. The fix is `install_command(python, [g.spec for g in gaps])`.
  - **OK** otherwise: `f"{where}, matches runbot's requirements and test packages"`.
  - A probe failure is a FAIL: `could not list its packages: …`, with fix `recreate the venv {vc.venv}`.
- **`check_version`** also appends `<version> image packages` (see Design decisions) after `<version> venv`, only when the venv runs and can be probed.
- **`_repo_checks`:** when `project.root / "requirements.txt"` exists and the version's venv python exists, append `requirements`:
  - OK: `requirements.txt installed in {venv}`;
  - WARN: `requirements.txt: {describe(gaps)} in {venv} (runbot installs it)`, with the install command as the fix.
  - A probe failure skips the check; `<version> venv` already reports it.

- [ ] **Step 1: Write the failing tests.** Rewrite `fake_python` in `tests/test_doctor.py` as `fake_python(venv, packages: dict[str, str] | None = None)`:
  - it keeps answering `"import sys"*` with `3.12`;
  - it answers `"import importlib.metadata"*` with probe JSON (markers from `default_environment()`);
  - its default `packages` is every RUNBOT_EXTRA except `websocket-client`, so the existing tests keep their meaning.

  Adapt the three existing venv tests to it. The odoo test repos get a `requirements.txt` committed on their branch where a test needs one (`make_repo` files). Add:

```python
def test_version_check_compares_the_branchs_requirements(tmp_path):
    odoo = make_repo(tmp_path / "odoo", {"requirements.txt": "lxml==5.2.1\npolib==1.1.1\n"})
    add_origin(odoo, tmp_path / "odoo.git", ["18.0"])
    python = fake_python(tmp_path / "venv", {"lxml": "5.3.0", "websocket-client": "1", "phonenumbers": "8",
                                             "pdfminer.six": "1"})
    venv = {c.name: c for c in doctor.check_version(VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", odoo, "origin/18.0")}))}["18.0 venv"]
    assert venv.status == doctor.WARN
    assert "lacks polib; lxml 5.3.0 (wants ==5.2.1)" in venv.detail
    assert venv.fix == f"uv pip install --python {python} lxml==5.2.1 polib==1.1.1"

def test_a_matching_venv_is_ok(tmp_path): ...  # status OK, "matches runbot's requirements" in detail

def test_image_packages_are_a_separate_doctor_check(tmp_path):
    # venv with the requirements and RUNBOT_EXTRAS but no aiosmtpd/paramiko/…:
    # "18.0 venv" is OK; "18.0 image packages" is WARN, "lacks aiosmtpd" in detail, "skipped" in detail,
    # fix == install_command(python, missing names); with every image package installed it is OK

def test_repo_requirements_are_checked_against_the_versions_venv(tmp_path):
    # client repo with requirements.txt "odoo_upgrade @ git+https://x/u@master"; venv without it
    # -> a check named "requirements", WARN, "lacks odoo_upgrade" in detail, fix installs the URL spec
    # repo without requirements.txt -> no "requirements" check

def test_show_file_reads_a_file_at_a_ref(tmp_path):  # in tests/test_gitutil.py
    # returns the content at the ref; None for a missing path and for a missing ref
```

- [ ] **Step 2: Run them to verify they fail.** Run: `uv run --extra dev python -m pytest tests/test_doctor.py tests/test_gitutil.py -q`. Expected: the new tests FAIL (no `show_file`; no `requirements` check; old detail text).

- [ ] **Step 3: Implement** `show_file`, then the doctor changes above. Remove the last uses of `missing_test_deps` and `RUNBOT_TEST_DEPS`.

- [ ] **Step 4: Update the docs.**
  - `docs/cli-json.md`: add `<version> image packages` (per configured version with a working venv) and `requirements` to the doctor check list ("with a repo that has a `requirements.txt`").
  - `docs/guide.md`: say that runs and doctor compare the venv with every `requirements.txt` runbot installs (Odoo's, the client repo's) plus its three test packages, and report missing packages and other versions.
  - `docs/backlog.md`: shrink "Broader venv check" to what is left (psxrunbot's own image list vs runbot's default; system tools such as `faketime` and `ocrmypdf`; the Python version of runbot's image vs the venv's) and fold the `rl-renderPM` line into it.

- [ ] **Step 5: Run the unit suite and the docs test.** Run: `uv run --extra dev python -m pytest -q`. Expected: all pass, `tests/test_docs.py` included.

- [ ] **Step 6: Try it on the user's venvs** (read-only): `ODOOCI_CONFIG=<a config naming ~/odoo-dev's 16.0–19.0> uv run odoo-ci doctor --repo ~/Dev/custom/psae-modern-solutions`. Expected:
  - the four `venv` checks are OK;
  - `requirements` is WARN with `lacks odoo_upgrade, odoo_upgrade_custom_util`, unless that venv has them.

  Record the output in the commit message body if it differs.

- [ ] **Step 7: Commit**

```bash
git add src/odoo_ci/gitutil.py src/odoo_ci/doctor.py src/odoo_ci/worker.py tests/test_doctor.py tests/test_gitutil.py tests/test_worker.py docs/cli-json.md docs/guide.md docs/backlog.md
git commit -m "Doctor compares each venv with runbot's requirements and checks the repo's requirements.txt"
```

### Task 4: Full verification and handoff

**Files:**
- Create: `docs/handoff/2026-10-20-venv-check-done.md`

- [ ] **Step 1: Run the unit suite.** Run: `uv run --extra dev python -m pytest -q`. Expected: all pass. Note the counts.
- [ ] **Step 2: Run the real-Odoo suite (18.0)** as a background task with the real-Odoo prefix. Expected: all pass (377 before this branch, plus the new ones). Note the count.
- [ ] **Step 3: Write the handoff** in the style of `docs/handoff/2026-10-15-log-warnings-done.md`: State, Next (ranked; carry over items 2–4 of the previous handoff), Lessons, Prompt for the next agent.
- [ ] **Step 4: Commit**

```bash
git add docs/handoff/2026-10-20-venv-check-done.md
git commit -m "Handoff: venv check against requirements.txt"
```
