# Config Init Discovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `odoo-ci config init` finds odoo, enterprise and design-themes checkouts by their content in the common
layouts. It writes each checkout's real remote and branch, always says which checkout it picked, says what is
missing in words that lead to the fix, and ends by running doctor's checks on what it wrote.

**Architecture:** `layout.py` is rewritten to walk the roots, classify git checkouts by content and give each a
version (`Checkout` / `Skipped`). A new `discovery.py` turns checkouts into a proposed config: the remote and
branch per checkout, the conflict pick, the venv lookup, design-themes found but not written, and the notes to
print (`VersionPlan`, `Discovery`). `config.versions_text` writes each source's own branch. `cli.config_init`
renders the result (text or `--json`), writes or appends as today, then runs `doctor.check_version` and
`doctor.check_remotes` on the written versions.

**Tech Stack:** Python 3.12, Typer, rich (ui.py), pytest, git (local repos; remote URLs set with `git remote add`, never
contacted).

**Spec:** `docs/superpowers/specs/2026-10-29-setup-flow-design.md`, section "B. Discovery in `config init`" (and
Goals 2 and 5, Anti-goals, Constraints, "Calls made by the agent").

Work on a branch `config-discovery` from `main`.

## Global Constraints

- CLAUDE.md rules: TDD (failing test first); commit after each task, message ending
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; stage files explicitly (never `git add -A`).
- Never modify developer checkouts. Discovery only reads files and runs read-only git (`symbolic-ref`,
  `config --get-regexp`, `rev-parse`). It never contacts a remote. Static analysis never imports Odoo: `release.py`
  is read as text.
- No cloning for the user: a missing checkout or venv gets the command in the message.
- Non-interactive and scriptable: no prompts; `--json` prints what was found and written.
- Old configs load unchanged; no new config key. Re-running `config init` never touches an existing version
  section (`append_versions`, as today); `--force` rewrites.
- `--root` replaces the default roots, as today.
- Default roots, in this order: `~/odoo-dev`, `~/odoo`, `~/Dev`, `~/src`, `~/work`. Walk depth 3.
- Anti-goal: discovery must never silently pick the wrong checkout. Every pick is printed; a tie or a pick with no
  official remote is yellow.
- design-themes is found but never written. Exact line: "design-themes <v> found at <path>: not added (psxrunbot
  does not mount it)".
- The JSON contract only grows: `config init --json` is new output; nothing else changes shape.
- Exact copy from the spec:
  - no enterprise: "no enterprise: psxrunbot always tests with enterprise; clone odoo/enterprise next to odoo, then
    `odoo-ci config init` again" (this plan appends the clone command in parentheses after "next to odoo");
  - version conflict: "on branch 17.0 but in a folder named 18.0"; no version: "version unknown";
  - tie: "several <kind> <v> checkouts, using <path>; the others: …; edit the config to choose";
  - no official remote: "no official remote: check `branch`";
  - single best: "also found: <others> (not used)";
  - closing line: "next: odoo-ci doctor --repo <a client repo>".

## Calls this plan makes (the spec leaves them open; check these)

- **odools.toml.** Today an existing `~/Dev/odools.toml` wins over folder detection. From now on, without `--from`,
  odoo-ci walks the folders, and odools.toml only supplies a venv when the folders have none (the spec's venv
  order). With `--from`, the profiles are the candidate checkouts instead of the walk, and everything else is the
  same: remotes, conflicts, design-themes not written, notes, closing checks.
- **Walk.** The walk covers depth 0–3 below each root (a root may be a checkout itself). It never descends into a
  git checkout, a folder with a `__manifest__.py` child, a venv (`pyvenv.cfg` or `bin/python`), a hidden folder,
  `node_modules` or `__pycache__`. Unreadable folders are skipped. A checkout reached twice (nested roots, symlinks)
  counts once (by resolved path).
- **Path version.** The path components below the root, plus the root's own name, are searched with
  `(?<![\d.])(1[6-9]|[2-9]\d)(?:\.0)?(?![\d.])`; the innermost component with exactly one distinct match wins.
- **Unsupported versions** (15.0, saas): listed under `skipped` with the reason, printed dim, not yellow.
- **Enterprise or design-themes version from a sibling odoo:** only when the parent folder's odoo checkouts
  agree on one version.
- **No venv command.** The venv goes next to the odoo checkout, named like it (`odoo-18.0` → `venv-18.0`,
  `odoo` → `venv`). Python 3.12, except 3.10 for 16.0 (Odoo 16 does not run on 3.12).
- **A checkout with no remote:** written with `origin/<v>`, plus a note naming `git remote add`.
- **Closing checks:** `check_config`, then `check_version` and `check_remotes` for every version this run found
  that is in the config afterwards (added now or already there).

## Review Focus

- **A big `~/Dev`** (client repos, `node_modules`, venvs, nested git checkouts) → the walk prunes them and stays
  at depth 3; no module folder, client repo or submodule is ever classified. Test in Task 1.
- **Unreadable folders, broken symlinks, symlink loops** → skipped, no crash, no endless walk. Test in Task 1.
- **The same checkout under two roots** (`--root ~/Dev --root ~/Dev/odoo`, or a symlink) → one candidate, no
  fake conflict line. Test in Task 1.
- **A detached HEAD** (common in odoo checkouts) → the branch rule gives nothing; the path or sibling rule
  still applies; no crash. Test in Task 1.
- **Paths with spaces** in every printed command (clone, fetch, uv venv, uv pip install) → shell-quoted, so the
  command works when pasted. Test in Task 3.

---

### Task 1: Find checkouts by content (`layout.py`)

**Files:**
- Rewrite: `src/odoo_ci/layout.py` (replaces `detect`, `SOURCE_DIRS`, `VERSIONS`)
- Rewrite: `tests/test_layout.py`

**Interfaces:**
- Produces:
  - `DEFAULT_ROOTS: tuple[Path, ...]` (the five roots above), `WALK_DEPTH = 3`, `KINDS = ("odoo", "enterprise",
    "design-themes")`.
  - `@dataclass(frozen=True) Checkout(kind: str, version: str, path: Path, root: Path, order: int)`. `order` is
    the discovery order: roots in the given order, then sorted names, depth first.
  - `@dataclass(frozen=True) Skipped(kind: str, path: Path, reason: str, unsupported: bool = False)`.
  - `checkout_kind(path: Path) -> str | None`: `odoo/release.py` → odoo, `web_enterprise/__manifest__.py` →
    enterprise, `theme_common/__manifest__.py` → design-themes (only for a folder with `.git`).
  - `release_version(odoo: Path) -> str | None`: from the `version_info = (18, 0, …` line of
    `odoo/release.py`, read with a regex; `'saas~18'` and anything else → None.
  - `path_version(path: Path, root: Path) -> str | None`, `branch_version(path: Path) -> str | None` (the
    checked-out branch matches `^(1[6-9]|[2-9]\d)\.0($|[-_./])`; detached HEAD → None).
  - `find_checkouts(roots: Iterable[Path]) -> tuple[list[Checkout], list[Skipped]]`.
  - The `config` regex `SUPPORTED_VERSION` decides what is supported (import it, don't copy it).

- [ ] **Step 1: Write the failing tests**

A helper `fake_checkout(path, kind, release=(18, 0))` writes the marker file (`odoo/release.py` holding
`version_info = (18, 0, 0, FINAL, 0, '')`, or the manifest) and `git init`s the folder. Tests:

```python
def test_each_common_layout_is_found_with_its_version(tmp_path):
    # ~/odoo/18.0/{odoo,enterprise}, ~/odoo-dev/{odoo-17.0,enterprise-17.0}, ~/src/odoo19/enterprise (sibling odoo19/odoo)
    ...
    found, skipped = layout.find_checkouts([home / "odoo-dev", home / "odoo", home / "src"])
    assert {(c.kind, c.version, c.path) for c in found} == {
        ("odoo", "17.0", home / "odoo-dev/odoo-17.0"), ("enterprise", "17.0", home / "odoo-dev/enterprise-17.0"),
        ("odoo", "18.0", home / "odoo/18.0/odoo"), ("enterprise", "18.0", home / "odoo/18.0/enterprise"),
        ("odoo", "19.0", home / "src/odoo19/odoo"), ("enterprise", "19.0", home / "src/odoo19/enterprise")}
    assert skipped == []

def test_enterprise_version_comes_from_the_path_then_the_branch_then_a_sibling(tmp_path): ...
    # "enterprise18" (path), "enterprise" on branch 18.0-fix-x (branch), "enterprise" beside one odoo 18.0 (sibling)

def test_a_path_and_branch_that_disagree_skip_the_checkout(tmp_path):
    ...  # enterprise-18.0 checked out on branch 17.0
    assert skipped == [layout.Skipped("enterprise", path, "on branch 17.0 but in a folder named 18.0")]

def test_no_version_is_skipped_and_saas_or_old_versions_are_unsupported(tmp_path):
    ...  # "enterprise" alone, detached HEAD → "version unknown"; odoo with release (15, 0) and ('saas~18', 1)
    assert [s.unsupported for s in skipped if s.kind == "odoo"] == [True, True]

def test_the_walk_prunes_client_repos_venvs_hidden_and_deep_folders(tmp_path):
    # a client repo with an `enterprise`-looking module folder inside, a venv, .cache/odoo, node_modules/odoo,
    # an odoo checkout at depth 4, an enterprise checkout's own module folders: none found
    ...

def test_unreadable_folders_symlink_loops_and_duplicate_roots_are_harmless(tmp_path):
    # chmod 000 folder, a symlink loop, a broken symlink, the same checkout under two roots and via a symlink
    ...
    assert len(found) == 1
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_layout.py`
Expected: FAIL — `AttributeError: module 'odoo_ci.layout' has no attribute 'find_checkouts'`.

- [ ] **Step 3: Implement** per the Interfaces and the plan's "Walk" and "Path version" calls. The version of an
  enterprise or design-themes checkout comes from its path, then its branch, then a sibling odoo (whose own
  version comes from `release_version`). It is skipped when path and branch disagree. Keep the old `detect`,
  `SOURCE_DIRS` and `VERSIONS` beside the new code: `config init` still uses them until Task 4 rewires it and
  removes them.

- [ ] **Step 4: Run the tests**

Run: `uv run --extra dev python -m pytest -q tests/test_layout.py tests/test_cli.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/layout.py tests/test_layout.py
git commit -m "Layout: find odoo, enterprise and design-themes checkouts by content, with their version"
```

---

### Task 2: Remote, branch and the conflict pick (`discovery.py`, `gitutil.remote_urls`)

**Files:**
- Create: `src/odoo_ci/discovery.py`
- Modify: `src/odoo_ci/gitutil.py` (`remote_urls`)
- Test: `tests/test_discovery.py`, `tests/test_gitutil.py`

**Interfaces:**
- Consumes: `layout.Checkout`.
- Produces:
  - `gitutil.remote_urls(repo: Path) -> dict[str, str]`: remote name → fetch URL
    (`git config --get-regexp ^remote\..*\.url$`), `{}` when there is none.
  - `OFFICIAL_REPO = {"odoo": "odoo/odoo", "enterprise": "odoo/enterprise", "design-themes": "odoo/design-themes"}`.
  - `pick_remote(path: Path, kind: str) -> tuple[str | None, bool]`: (remote, official). Official: a URL matching
    `[/:]<OFFICIAL_REPO[kind]>(\.git)?/?$`. Otherwise `origin`, otherwise the only remote, otherwise
    `(None, False)`. When several remotes are official, prefer `origin`, then the first by name.
  - `@dataclass(frozen=True) Source(checkout: Checkout, remote: str | None, official: bool, fetched: bool)` with
    properties `kind`, `version`, `path` and `branch` (`f"{remote or 'origin'}/{version}"`). `fetched`: the ref
    `refs/remotes/<remote>/<v>` exists locally.
  - `source_for(c: Checkout) -> Source`.
  - `@dataclass(frozen=True) Choice(source: Source, others: tuple[Source, ...], tie: bool)` with
    `notes() -> list[tuple[str, bool]]` (text, yellow).
  - `choose(sources: list[Source]) -> Choice`. All the sources share one kind and version and come in discovery
    order. Score: +2 official, +1 fetched. The highest score wins; on a tie, the first in order wins.

- [ ] **Step 1: Write the failing tests**

```python
def test_remote_urls_and_the_official_remote_wins(tmp_path):
    repo = make_repo(tmp_path / "odoo", {"f": "1"})
    git(repo, "remote", "add", "origin", "git@github.com:me/odoo.git")
    git(repo, "remote", "add", "odoo", "https://github.com/odoo/odoo.git")
    assert remote_urls(repo) == {"origin": "git@github.com:me/odoo.git", "odoo": "https://github.com/odoo/odoo.git"}
    assert discovery.pick_remote(repo, "odoo") == ("odoo", True)
    assert discovery.pick_remote(repo, "enterprise") == ("origin", False)

def test_a_lone_remote_or_none(tmp_path): ...  # ("upstream", False) for the only remote; (None, False) for none

def test_the_branch_is_the_version_branch_of_the_picked_remote(tmp_path):
    ...  # checked out on 18.0-my-feature; Source.branch == "odoo/18.0"; fetched False until refs/remotes/odoo/18.0 exists

@pytest.mark.parametrize(...)  # the spec's conflict table
def test_the_conflict_pick_and_what_it_prints(tmp_path, ...):
    # one best (official+fetched vs neither) → that one, notes == [("also found: <other> (not used)", False)]
    # a tie at score 3 → first in order, yellow "several odoo 18.0 checkouts, using <first>; the others: <second>;
    #   edit the config to choose"
    # score 0 for all → first in order, the same yellow line plus ("no official remote: check `branch`", True)
    # a single candidate with score 0 → no conflict line, but the "no official remote" line
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_discovery.py tests/test_gitutil.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'odoo_ci.discovery'`.

- [ ] **Step 3: Implement.** Paths in note texts go through `ui`'s home shortening only at render time. The notes
  hold plain paths, so `--json` keeps full paths.

- [ ] **Step 4: Run the tests**

Run: `uv run --extra dev python -m pytest -q tests/test_discovery.py tests/test_gitutil.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/discovery.py src/odoo_ci/gitutil.py tests/test_discovery.py tests/test_gitutil.py
git commit -m "Discovery: each checkout's real remote and version branch; the conflict pick is always said"
```

---

### Task 3: Venv lookup and the proposed config (`discovery.discover`)

**Files:**
- Modify: `src/odoo_ci/discovery.py`, `src/odoo_ci/doctor.py` (`enterprise_path` calls `discovery.sibling_path`;
  `discovery` must never import `doctor`)
- Test: `tests/test_discovery.py`

**Interfaces:**
- Consumes: `layout.find_checkouts`, `layout.DEFAULT_ROOTS`, `config.odools_versions` (unchanged: version →
  `{"venv", "sources": {name: Path}}`), Task 2's `Source`, `Choice`, `source_for`, `choose`.
- Produces:
  - `find_venv(version: str, odoo: Path, roots: Sequence[Path], fallback: Path | None, runs=python_runs) -> Path | None`.
    The candidates, in order: `odoo/venv-<v>`, `odoo/venv`, `odoo/.venv`, then the same three names in
    `odoo.parent`, then for each root `venv-<v>`, `<v>/venv`, `<v>/.venv`, then `fallback`. The first one whose
    `bin/python -c 'import sys'` exits 0 within 10 s wins (`python_runs(python: Path) -> bool`).
  - `@dataclass VersionPlan(version: str, odoo: Choice | None, enterprise: Choice | None,
    design_themes: Choice | None, venv: Path | None, notes: list[tuple[str, bool]])`, with
    `written: bool` (odoo and venv both found) and `config_entry() -> dict`
    (`{"venv": Path, "sources": {"odoo": {"path": Path, "branch": str}, "enterprise": {…}}}`, design-themes never).
  - `@dataclass Discovery(versions: dict[str, VersionPlan], skipped: list[Skipped])` (versions sorted).
  - `discover(roots: Sequence[Path], odools: Path | None = None, from_odools: bool = False) -> Discovery`.
    `from_odools` makes the profiles of `odools` the checkouts, instead of walking `roots`. Otherwise `odools`,
    when given and present, only supplies each version's fallback venv.
  - `venv_commands(version: str, odoo: Path) -> str` and `ENTERPRISE_CLONE = "git clone git@github.com:odoo/enterprise.git --branch {v} {path}"`
    (paths through `shlex.quote`). The enterprise target is `doctor.enterprise_path`'s rule: move it into
    `discovery.sibling_path(odoo: Path, name: str, version: str) -> Path`. That function replaces the first
    `odoo` in the name, or falls back to `<odoo parent>/<name>-<v>`. `doctor.enterprise_path` calls it and keeps
    its behaviour and tests.

Notes per version, in this order (text, yellow):
- each Choice's notes, prefixed with the kind and version where the spec's text lacks them;
- not fetched: `` (f"{kind} {v}: {branch} is not fetched yet: `git -C {path} fetch {remote} {v}`", True) ``;
- no remote: `` (f"{kind} {v} at {path} has no remote: `git -C {path} remote add origin git@github.com:{OFFICIAL_REPO[kind]}.git`", True) ``;
- no enterprise: the spec's text with `` (`<clone command>`) `` after "next to odoo";
- design-themes: `(f"design-themes {v} found at {path}: not added (psxrunbot does not mount it)", False)`;
- no odoo (enterprise or design-themes only): `(f"no odoo {v} checkout found: {v} not written", True)`;
- no venv: `` (f"no venv for {v}: create one next to odoo: {venv_commands(v, odoo)}, then run `odoo-ci config init` again", True) ``
  where `venv_commands` is `` `uv venv --python 3.12 <venv>` and `uv pip install --python <venv>/bin/python -r <odoo>/requirements.txt` ``
  (3.10 for 16.0; `<venv>` = `sibling_path(odoo, "venv", v)`).

- [ ] **Step 1: Write the failing tests**

```python
def test_the_venv_is_looked_up_next_to_odoo_then_in_the_roots_then_odools(tmp_path):
    ...  # a venv whose python fails is passed over; odools venv used last

def test_discover_proposes_odoo_and_enterprise_and_leaves_design_themes_out(tmp_path):
    ...
    plan = discovery.discover([root]).versions["18.0"]
    assert plan.written and set(plan.config_entry()["sources"]) == {"odoo", "enterprise"}
    assert (f"design-themes 18.0 found at {themes}: not added (psxrunbot does not mount it)", False) in plan.notes

def test_missing_enterprise_and_venv_say_what_to_run_with_quoted_paths(tmp_path):
    root = tmp_path / "my odoo"          # a space: every printed command must still paste
    ...
    plan = discovery.discover([root]).versions["18.0"]
    assert not plan.written
    texts = [t for t, _ in plan.notes]
    clone = next(t for t in texts if t.startswith("no enterprise: psxrunbot always tests with enterprise"))
    assert shlex.split(clone.split("`")[1])[-1] == str(root / "enterprise-18.0")
    venv = next(t for t in texts if t.startswith("no venv for 18.0"))
    assert f"uv venv --python 3.12 {shlex.quote(str(root / 'venv-18.0'))}" in venv
    assert f"-r {shlex.quote(str(root / 'odoo-18.0' / 'requirements.txt'))}" in venv
    assert discovery.venv_commands("16.0", root / "odoo-16.0").startswith("`uv venv --python 3.10 ")

def test_from_odools_uses_its_profiles_instead_of_the_walk(tmp_path): ...
def test_an_unfetched_branch_prints_the_fetch_command(tmp_path): ...
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_discovery.py`
Expected: FAIL — `AttributeError: … 'discover'`.

- [ ] **Step 3: Implement** per the Interfaces and the notes list.

- [ ] **Step 4: Run the tests**

Run: `uv run --extra dev python -m pytest -q tests/test_discovery.py tests/test_doctor.py`
Expected: PASS (doctor's enterprise tests unchanged).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/discovery.py src/odoo_ci/doctor.py tests/test_discovery.py
git commit -m "Discovery: venv lookup, the proposed config per version and what is missing, with the commands"
```

---

### Task 4: `config init` writes what discovery found (text output)

**Files:**
- Modify: `src/odoo_ci/config.py` (`versions_text`: per-source branch; remove `config_from_odools`, unused in `src`)
- Modify: `src/odoo_ci/cli.py` (`config_init`), `src/odoo_ci/ui.py` (`render_discovery`)
- Modify: `src/odoo_ci/layout.py` (drop the old `detect`, `SOURCE_DIRS`, `VERSIONS`)
- Test: `tests/test_cli.py` (the `config init` tests), `tests/test_config.py`, `tests/test_ui.py`

**Interfaces:**
- Consumes: `discovery.discover`, `Discovery`, `VersionPlan.config_entry()`, `VersionPlan.notes`,
  `layout.Skipped`.
- Produces:
  - `versions_text(versions)`: each source value is `{"path": Path, "branch": str}`; `config_text` and
    `append_versions` take the same shape.
  - `ui.render_discovery(con: Console, discovery: Discovery) -> None`:
    - one line per version, `✓` green when written, `!` yellow when not:
      `18.0  odoo ~/odoo/18.0/odoo (odoo/18.0) · enterprise ~/odoo/18.0/enterprise (origin/18.0) · venv ~/odoo/18.0/venv`
      (paths under the home folder shown with `~`);
    - its notes under it, indented, yellow or plain as flagged;
    - then skipped checkouts: `! <kind> at <path>: <reason>: skipped` yellow, unsupported ones dim.
  - `config_init` options: `--from`, `--root` (help text lists the five default roots and says it finds
    checkouts by content), `--force`.

- [ ] **Step 1: Write the failing tests**

```python
def test_config_init_finds_the_odoo_layout_and_writes_the_real_remote(monkeypatch, tmp_path):
    # ~/odoo/18.0/{odoo,enterprise,design-themes,venv}; odoo's remotes: origin (a fork) and odoo (official)
    result = runner.invoke(cli.app, ["config", "init", "--root", str(home / "odoo")])
    assert result.exit_code == 0, result.output
    cfg = config_mod.load_config(target)
    assert cfg.versions["18.0"].sources["odoo"].branch == "odoo/18.0"
    assert set(cfg.versions["18.0"].sources) == {"odoo", "enterprise"}
    assert "design-themes 18.0 found at" in result.output and "not added" in result.output

def test_config_init_without_a_venv_writes_nothing_for_it_and_prints_the_commands(monkeypatch, tmp_path): ...
    # exit 2 when no version can be written ("found no odoo checkout with a working venv", hint --root/--from)
def test_config_init_appends_only_new_versions(monkeypatch, tmp_path): ...  # existing sections untouched
def test_render_discovery_shows_each_pick_and_its_notes(): ...               # tests/test_ui.py
```

Update `test_config_init_imports_odools_once_then_only_adds`, `test_config_init_detects_the_folders_without_odools`,
`test_config_init_falls_back_to_the_folders_when_odools_has_no_version_profile` and `test_config.py`'s
`config_from_odools` / `versions_text` tests to the new behaviour. Fake venv pythons must be executable
`#!/bin/sh\nexit 0` scripts now.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_cli.py -k config_init tests/test_config.py tests/test_ui.py`
Expected: FAIL on the new tests (old detection, `origin/18.0` written).

- [ ] **Step 3: Implement.** `config_init`:
  - discover, using `odools = from_ or ODOOLS` and `from_odools = from_ is not None`; a missing `--from` file
    still fails as today;
  - render;
  - write or append the written versions as today.

  Leave the closing checks for Task 5: keep today's `check_config` line and `next: odoo-ci doctor` until then.

- [ ] **Step 4: Run the tests**

Run: `uv run --extra dev python -m pytest -q tests/test_cli.py tests/test_config.py tests/test_ui.py tests/test_layout.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/config.py src/odoo_ci/cli.py src/odoo_ci/ui.py src/odoo_ci/layout.py \
        tests/test_cli.py tests/test_config.py tests/test_ui.py
git commit -m "config init: write the checkouts discovery found, with their real branch, and say every pick"
```

---

### Task 5: Closing doctor checks, `--json`, docs

**Files:**
- Modify: `src/odoo_ci/cli.py` (`config_init`)
- Modify: `docs/guide.md` ("Install and set up": the `config init` bullet), `docs/cli-json.md` (new section
  "Config init (`odoo-ci config init --json`)"), `tests/test_docs.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `doctor.check_config`, `doctor.check_version`, `doctor.check_remotes` (`check_remotes(cfg, environ=None,
  ls_remote=…, timeout=20)`), `ui.render_checks`, `cli._emit`, `cli._json_option`.
- Produces: `config init --json` prints
  ```json
  {"config": "/…/config.toml", "action": "wrote" | "added" | "unchanged", "written": ["18.0"],
   "versions": {"18.0": {"written": true, "venv": "/…" | null,
                         "sources": {"odoo": {"path": "/…", "branch": "odoo/18.0", "official": true, "fetched": true},
                                     "enterprise": {…}},
                         "design_themes": {"path": "/…"} | null,
                         "notes": [{"text": "…", "warn": true}]}},
   "skipped": [{"kind": "enterprise", "path": "/…", "reason": "version unknown", "unsupported": false}],
   "checks": [{"name": …, "status": …, "detail": …, "fix": …}]}
  ```
  `written` lists the versions added or rewritten by this run. `checks` follows doctor's check shape.
  `cli.py` imports `check_version` and `check_remotes` by name from `.doctor` (as it does `check_config`), so tests
  can monkeypatch `cli.check_version`.

- [ ] **Step 1: Write the failing tests**

```python
def test_config_init_ends_with_doctors_checks_of_the_versions_it_found(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "check_version", lambda vc: seen.append(vc.version) or [Check("18.0 odoo", "ok", "x")])
    monkeypatch.setattr(cli, "check_remotes", lambda cfg, **kw: [Check("18.0 odoo remote", "fail", "y", "z")])
    result = runner.invoke(cli.app, ["config", "init", "--root", str(root)])
    assert result.exit_code == 0                        # a failing check is the to-do list, not an error
    assert seen == ["18.0"] and "18.0 odoo remote" in result.output
    assert result.output.rstrip().endswith("next: odoo-ci doctor --repo <a client repo>")

def test_config_init_json_says_what_was_found_and_written(monkeypatch, tmp_path):
    data = json.loads(runner.invoke(cli.app, ["config", "init", "--root", str(root), "--json"]).stdout)
    assert data["action"] == "wrote" and data["written"] == ["18.0"]
    assert data["versions"]["18.0"]["sources"]["odoo"]["branch"] == "odoo/18.0"
    assert data["versions"]["18.0"]["design_themes"]["path"] == str(themes)
    assert {c["name"] for c in data["checks"]} >= {"config", "18.0 odoo remote"}
```

Plus `tests/test_docs.py`: the contract documents `config init --json` (`"written"` and `"skipped"` appear in
`docs/cli-json.md`).

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_cli.py -k config_init tests/test_docs.py`
Expected: FAIL (no closing checks, no `--json`).

- [ ] **Step 3: Implement.** After writing, `load_config(target)`. Run `check_config`, then for each version of
  `discovery.versions` present in the loaded config, `check_version`. Then `check_remotes` on
  `dataclasses.replace(cfg, versions=<those versions>)`. Text: `ui.render_checks`, then the closing "next:"
  line. Exit 0 whenever the config was written or already had the versions; exit 2 when nothing could be written,
  as in Task 4. Docs:
  - guide: what `config init` looks for and where, by content; design-themes not added; the conflict lines; the
    venv commands; `--from`; that it ends with doctor's checks;
  - cli-json: the shape above, and "added in 2026-11".

- [ ] **Step 4: Run the tests**

Run: `uv run --extra dev python -m pytest -q tests/test_cli.py tests/test_docs.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/cli.py docs/guide.md docs/cli-json.md tests/test_cli.py tests/test_docs.py
git commit -m "config init: end with doctor's checks of what it wrote; --json for agents; docs"
```

---

### Task 6: Verify and record

**Files:**
- Modify: `docs/superpowers/specs/2026-10-29-setup-flow-design.md` (status line: B built on `config-discovery`),
  `docs/backlog.md` (deferred minors from the reviews, under "## Config discovery (<date> review)")
- Create: `docs/handoff/<date>-config-discovery-done.md` (state, test counts, the runs below, manual check, next:
  E)

- [ ] **Step 1: Full unit + PostgreSQL suite**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass (main had 792 passed, 35 skipped, plus this plan's tests).

- [ ] **Step 2: Discovery on this machine, inside the sandbox, writing nowhere real**

Run: `ODOOCI_CONFIG=~/Dev/.other/odoo-ci-smoke/config-discovery.toml uv run --extra dev python -c "from odoo_ci.entry
import main; main()" config init --force`, then the same with `--json`.
Expected:
- 16.0–19.0 found under `~/odoo-dev` with their venvs;
- 15.0 and 20.0 (if present) listed as unsupported or without a venv;
- design-themes reported "not added";
- no crash, and the walk of `~/Dev` takes a few seconds at most.

Record the time and the output in the handoff. Remote checks fail (GitHub is blocked in the sandbox): expected.

- [ ] **Step 3: Write the handoff, backlog and spec status; commit**

The handoff lists the manual check for the user, outside the sandbox: reinstall, then
`ODOOCI_CONFIG=/tmp/odoo-ci-try.toml odoo-ci config init` (their real layout found, real remotes in `branch`,
remote checks OK), and a look at whether their own config differs from what discovery writes.

```bash
git add docs/superpowers/specs/2026-10-29-setup-flow-design.md docs/backlog.md docs/handoff/<date>-config-discovery-done.md
git commit -m "Handoff: part B (config init discovery) built on config-discovery"
```
