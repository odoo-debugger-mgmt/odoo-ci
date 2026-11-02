# Doctor Setup Checks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `odoo-ci doctor` fails a version without enterprise (and says what that breaks for `--repo`), warns
about design-themes, checks that every source's remote answers without a prompt, and warns when the daemon has no
SSH agent while the shell has one.

**Architecture:** `gitutil` gains `ls_remote` and `remotes`, sharing `fetch`'s fail-fast environment and
process-group kill through one private helper; `auth_hint` learns to speak about the shell instead of the daemon.
`doctor.check_version` adds the enterprise FAIL and the design-themes WARN; `_dependency_checks` stops skipping
without enterprise and reports what the closure needs beyond odoo and the repo. A new `doctor.check_remotes` runs
`ls_remote` 4 at a time. `/health` gains `ssh_agent`, read by `check_daemon` through a new `DaemonClient.health()`.

**Tech Stack:** Python 3.12, pytest, git (local bare repos as remotes; fake `GIT_SSH_COMMAND` scripts for prompts
and silence), FastAPI `TestClient`.

**Spec:** `docs/superpowers/specs/2026-10-29-setup-flow-design.md`, section "C. Doctor" (and Goal 3, Anti-goals,
Constraints, Verification).

Work on a branch `doctor-checks` from `main`.

## Global Constraints

- CLAUDE.md rules: TDD (failing test first); commit after each task, message ending
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; stage files explicitly (never `git add -A`).
- Never modify developer checkouts: doctor runs read-only git; `ls-remote` writes nothing (no ref, no
  `FETCH_HEAD`). Commands doctor *prints* (`git clone …`) are for the user to run.
- `ls-remote` uses A's fail-fast environment (`gitutil.remote_env`), shared, not copied; timeout 20 s; at most 4 at
  a time; it runs in doctor's own process (the user's shell environment).
- `<remote>`/`<branch>` come from the configured `branch` split at the first `/`, as `gitutil.fetch` does.
- `/health` gains only `"ssh_agent": true|false` (presence of `SSH_AUTH_SOCK`); nothing else of the daemon's
  environment is exposed.
- The JSON contract only grows: new check names, one new `/health` field; no existing check changes shape.
- A doctor that cries wolf is a failure: no FAIL for something runbot does not need either.
- Exact copy from the spec:
  - enterprise FAIL detail: "no enterprise source: psxrunbot always has enterprise on the addons path; modules that
    depend on enterprise fail here, and the results differ from runbot's";
  - design-themes WARN: "psxrunbot does not mount design-themes: a module depending on a theme installs here but
    fails on runbot";
  - no remote: "no remote `<remote>` in <checkout>", with `git remote -v` in the fix;
  - daemon WARN fix: "restart the daemon from this shell: `odoo-ci daemon stop`".

## Review Focus

- **An ssh remote that waits on a prompt or never answers** → doctor's remote line FAILs within seconds (prompt)
  or after the timeout (silence), never hangs; the hint talks about *this shell*, not the daemon. Tests in Task 1
  and Task 4.
- **A remote branch that only tail-matches** (`dev/17.0` exists, `17.0` does not) → "no branch", not OK
  (`ls-remote` patterns match ref tails). Test in Task 1.
- **A source that is not a git checkout** → its existing FAIL only; no second, confusing remote line. Test in
  Task 4.
- **Enterprise configured but its path missing** → `--repo` treats it as no enterprise (same text as unconfigured),
  never "every enterprise module is missing" with submodule fixes. Test in Task 3.
- **A daemon from before this change** (`/health` has no `ssh_agent`) or a shell without an agent → no daemon
  WARN; only `False` with an agent in the shell warns. Test in Task 5.

---

### Task 1: `gitutil.ls_remote`, `gitutil.remotes`, shell-side `auth_hint`

**Files:**
- Modify: `src/odoo_ci/gitutil.py` (around `auth_hint`, `fetch`: lines 205–265)
- Test: `tests/test_gitutil.py`

**Interfaces:**
- Produces:
  - `auth_hint(stderr: str, environ: Mapping[str, str], daemon: bool = True) -> str | None` — `daemon=True` is
    today's text, unchanged.
  - `ls_remote(repo: Path, ref: str, timeout: float = 20, environ: Mapping[str, str] | None = None) -> bool` —
    True when `<remote>` has `refs/heads/<branch>`, False when it answers without it. Raises
    `GitError(reason, hint=auth_hint(stderr, environ, daemon=False))` on failure, `GitTimeout` on timeout.
  - `remotes(repo: Path) -> list[str]` — `git remote` names.
- Private, shared with `fetch`: `_remote_git(repo, args, timeout, environ) -> tuple[int, str]` (returncode,
  stderr) running `git -C repo *args` with `remote_env`, stdin from `/dev/null`, `start_new_session=True`; on
  timeout it calls `_stop_group` and re-raises `subprocess.TimeoutExpired`. `_git_reason(stderr, fallback) -> str`:
  the last non-boilerplate stderr line (today's `_FETCH_BOILERPLATE` filter), else `fallback`.

- [ ] **Step 1: Write the failing tests**

```python
def test_ls_remote_finds_only_the_exact_branch_and_writes_nothing(tmp_path):
    repo = make_repo(tmp_path / "r", {"f": "1"})
    add_origin(repo, tmp_path / "o.git", ["18.0", "dev/17.0"])
    refs = git(repo, "for-each-ref")
    assert ls_remote(repo, "origin/18.0") is True
    assert ls_remote(repo, "origin/17.0") is False          # dev/17.0 only tail-matches
    assert git(repo, "for-each-ref") == refs and not (repo / ".git" / "FETCH_HEAD").exists()
    assert remotes(repo) == ["origin"]

def test_ls_remote_never_prompts_and_its_hint_is_about_this_shell(tmp_path):
    clone = ssh_clone(tmp_path)
    ssh = fake_ssh(tmp_path, 'read -r answer </dev/tty 2>/dev/null || '
                             '{ echo "git@github.com: Permission denied (publickey)." >&2; exit 255; }')
    start = time.monotonic()
    with pytest.raises(GitError) as info:
        ls_remote(clone, "origin/main", environ=with_ssh(ssh))
    assert time.monotonic() - start < 10
    assert str(info.value) == "git@github.com: Permission denied (publickey)."
    assert "this shell has no SSH agent" in info.value.hint and "daemon" not in info.value.hint
    assert "-o BatchMode=yes -o ConnectTimeout=20" in (tmp_path / "ssh.log").read_text()

def test_a_silent_remote_times_out_in_ls_remote(tmp_path):
    clone = ssh_clone(tmp_path)
    start = time.monotonic()
    with pytest.raises(GitTimeout, match="no answer in 1.5 s"):
        ls_remote(clone, "origin/main", timeout=1.5, environ=with_ssh(fake_ssh(tmp_path, "sleep 60")))
    assert time.monotonic() - start < 8
```

Extend `test_auth_hint`'s parametrize with a `daemon` column (existing rows `True`) and add:
`("Permission denied (publickey).", {}, False, "this shell has no SSH agent")` and
`("Permission denied (publickey).", {"SSH_AUTH_SOCK": "/s"}, False, "in this shell")`.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_gitutil.py`
Expected: FAIL — `ImportError: cannot import name 'ls_remote'`.

- [ ] **Step 3: Implement**

- `ls_remote` runs `ls-remote --exit-code <remote> refs/heads/<branch>` (a full ref pattern: `--heads <branch>`
  would tail-match `dev/17.0`). Exit 0 → True, exit 2 → False, anything else → `GitError(_git_reason(stderr,
  f"git ls-remote failed (exit {code})"), hint=auth_hint(stderr, environ, daemon=False))`. A ref without `/` →
  `GitError` as in `fetch`.
- Timeout: `GitTimeout(f"no answer in {timeout:g} s", hint=f"check the network and the remote's URL "
  f"(`git -C {repo} remote -v`), then `git -C {repo} ls-remote {remote}` in this shell")`.
- `auth_hint(…, daemon=False)` texts:
  - no agent: "this shell has no SSH agent: start one and `ssh-add` your key, then check `ssh -T git@github.com`";
  - other auth failure: "git could not authenticate without a prompt: check `ssh -T git@github.com` (or your HTTPS
    credentials) in this shell";
  - host key: today's text (it already names "a shell").
- Move `fetch` onto `_remote_git` and `_git_reason`; its behaviour and tests stay unchanged.

- [ ] **Step 4: Run the tests**

Run: `uv run --extra dev python -m pytest -q tests/test_gitutil.py tests/test_fetchjob.py`
Expected: PASS (fetch tests unchanged).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/gitutil.py tests/test_gitutil.py
git commit -m "gitutil: ls_remote and remotes share fetch's fail-fast git; auth hints for the shell"
```

---

### Task 2: Enterprise missing → FAIL, design-themes → WARN (`check_version`)

**Files:**
- Modify: `src/odoo_ci/doctor.py` (`check_version`)
- Modify: `docs/guide.md` (Troubleshooting), `docs/cli-json.md` (Doctor)
- Test: `tests/test_doctor.py`

**Interfaces:**
- Produces: `enterprise_path(vc: VersionConfig) -> Path` — where to clone enterprise: next to the odoo checkout,
  its name with the first `odoo` replaced by `enterprise` (`odoo-18.0` → `enterprise-18.0`,
  `~/odoo/18.0/odoo` → `~/odoo/18.0/enterprise`); a name without `odoo` → `<odoo parent>/enterprise-<v>`.
  Task 3's fix text names the check `"<v> enterprise"` this task creates.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_version_without_enterprise_fails_with_the_clone_command_and_config_lines(tmp_path):
    odoo = make_repo(tmp_path / "odoo-18.0", {"README": "x"})
    add_origin(odoo, tmp_path / "odoo.git", ["18.0"])
    fake_python(tmp_path / "venv", ALL_EXTRAS)
    vc = VersionConfig("18.0", tmp_path / "venv", {"odoo": SourceRepo("odoo", odoo, "origin/18.0")})
    check = {c.name: c for c in doctor.check_version(vc)}["18.0 enterprise"]
    assert check.status == doctor.FAIL
    assert check.detail == ("no enterprise source: psxrunbot always has enterprise on the addons path; modules "
                            "that depend on enterprise fail here, and the results differ from runbot's")
    target = tmp_path / "enterprise-18.0"
    assert f"git clone git@github.com:odoo/enterprise.git --branch 18.0 {target}" in check.fix
    assert f'[versions."18.0".sources.enterprise] path = "{target}"' in check.fix

def test_enterprise_path_follows_the_odoo_checkouts_layout(tmp_path):
    def vc(odoo):
        return VersionConfig("18.0", tmp_path / "venv", {"odoo": SourceRepo("odoo", odoo, "origin/18.0")})
    assert doctor.enterprise_path(vc(tmp_path / "18.0" / "odoo")) == tmp_path / "18.0" / "enterprise"
    assert doctor.enterprise_path(vc(tmp_path / "src")) == tmp_path / "enterprise-18.0"

def test_a_configured_design_themes_warns(tmp_path):
    ...  # odoo + enterprise + design-themes checkouts, each with origin/18.0 (make_repo + add_origin)
    check = {c.name: c for c in doctor.check_version(vc)}["18.0 design-themes"]
    assert check.status == doctor.WARN
    assert ("psxrunbot does not mount design-themes: a module depending on a theme installs here but fails on "
            "runbot") in check.detail
    assert check.fix == ('remove [versions."18.0".sources.design-themes] from the odoo-ci config, unless your '
                         "runbot has it")
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_doctor.py -k "enterprise or design_themes"`
Expected: FAIL — `KeyError: '18.0 enterprise'` / `AttributeError: … enterprise_path`.

- [ ] **Step 3: Implement**

- Missing `"enterprise"` key in `vc.sources` → after the source loop, `Check(f"{v} enterprise", FAIL, <spec
  text>, fix)` with fix `git clone git@github.com:odoo/enterprise.git --branch <v> <path>, then in the odoo-ci
  config: [versions."<v>".sources.enterprise] path = <toml string>` (path through `shlex.quote` in the command and
  `config._toml_str` in the TOML; `branch` is omitted: it defaults to `origin/<v>`).
- A `design-themes` source whose checkout passes → `WARN` instead of `OK`, detail `"<path> (<branch>): <spec
  text>"`. A broken design-themes checkout keeps today's FAIL (odoo-ci's own runs break on it).
- `docs/cli-json.md` Doctor: a version without enterprise has a failing `<version> enterprise` check;
  `<version> design-themes` is a `warn`. `docs/guide.md` Troubleshooting, the `<version> odoo / enterprise /
  design-themes` entry: no enterprise is a FAIL (runbot always has it: clone it, the fix has the command);
  design-themes warns (runbot does not mount it: remove it unless your runbot has it).
- Existing tests that assume a version without enterprise passes: fix their fixtures, not the check.

- [ ] **Step 4: Run the tests**

Run: `uv run --extra dev python -m pytest -q tests/test_doctor.py tests/test_cli.py tests/test_docs.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/doctor.py tests/test_doctor.py docs/guide.md docs/cli-json.md
git commit -m "Doctor: a version without enterprise fails with the clone command; design-themes warns"
```

---

### Task 3: `doctor --repo` without enterprise says what the repo needs from it

**Files:**
- Modify: `src/odoo_ci/doctor.py` (`_dependency_checks`, its docstring)
- Modify: `docs/guide.md` (Troubleshooting **dependencies**), `docs/backlog.md` (the last "Missing dependencies
  (2026-10-29 review)" line: doctor now fails; the run's text is unchanged, per D's ruling)
- Test: `tests/test_doctor.py` (replaces `test_dependency_check_is_skipped_without_enterprise`)

**Interfaces:**
- Consumes: the check name `f"{v} enterprise"` from Task 2; `missing_dependencies`, `MissingDependency`
  (`module`, `needed_by`, `uninitialized`) from `scope.py`.
- Produces: `_dependency_checks` returns `(checks, missing)` as today, now also when enterprise is absent
  (not configured, or its path is not a directory). Still `([], [])` without a usable odoo checkout.

- [ ] **Step 1: Write the failing tests**

```python
def test_without_enterprise_the_repo_check_names_what_enterprise_would_provide(tmp_path):
    repo = make_repo(tmp_path / "psae-acme", {"psae_x/__init__.py": "",
                                              "psae_x/__manifest__.py": manifest(depends=["account_accountant"])},
                     branch="18.0-x")
    add_origin(repo, tmp_path / "o.git", ["staging"])
    odoo = odoo_checkout(tmp_path)
    unconfigured = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", odoo, "origin/18.0")})})
    gone = odoo_config(tmp_path, odoo, enterprise=tmp_path / "no-enterprise")
    for cfg in (unconfigured, gone):
        deps = [c for c in doctor.check_repo(repo, cfg) if c.name == "dependencies"]
        assert [c.status for c in deps] == [doctor.FAIL]
        assert deps[0].detail == ("without enterprise, 1 module the client modules need is on no addons path: "
                                  "`account_accountant` (needed by psae_x): psxrunbot has enterprise, which "
                                  "provides it if it is an enterprise module")
        assert deps[0].fix == "configure enterprise: the `18.0 enterprise` check has the commands"

def test_without_enterprise_a_repo_needing_only_odoo_is_ok(tmp_path):
    ...  # same repo with depends=["product"], odoo-only config
    assert deps == [doctor.Check("dependencies", doctor.OK, "the client modules need no module beyond odoo and "
                                 "the repo (enterprise is still missing: see `18.0 enterprise`)")]

def test_without_enterprise_an_uninitialized_submodule_is_named_not_called_unneeded(tmp_path):
    clone = client_with_uninit_submodule(tmp_path, ["inner"])
    cfg = make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", odoo_checkout(tmp_path), "origin/18.0")})})
    checks = doctor.check_repo(clone, cfg)
    deps = [c for c in checks if c.name == "dependencies"]
    assert deps[0].status == doctor.FAIL and "`psae-internal`" in deps[0].detail
    assert f"git -C {clone} submodule update --init psae-internal" in deps[0].detail
    assert not any("not needed" in c.detail for c in checks)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_doctor.py -k without_enterprise`
Expected: FAIL — no `dependencies` check (today's skip).

- [ ] **Step 3: Implement**

- Enterprise absent → the snapshot omits it; index and `missing_dependencies` as today; one check, not one per
  module:
  - none missing → the OK detail above;
  - missing → FAIL, detail `f"without enterprise, {_plural(n, 'module')} the client modules need
    {'is' if n == 1 else 'are'} on no addons path: {items}: psxrunbot has enterprise, which provides
    {'it if it is an enterprise module' if n == 1 else 'them if they are enterprise modules'}"`, `items` =
    `` `m` (needed by a -> b) `` joined by ", ", the first 5 then ", …"; when any missing module has
    `uninitialized` submodules, append `"; or the repo's uninitialized submodule(s) `p`, … may: git -C <root>
    submodule update --init p …"` (sorted union, paths quoted as in `explain_missing`).
  - fix: "configure enterprise: the `<v> enterprise` check has the commands".
- Return `missing` too, so `_repo_checks` keeps suppressing the "not needed" submodules line.
- `docs/guide.md` **dependencies**: without enterprise, doctor lists what the repo needs beyond odoo and the repo
  instead of explaining each module.

- [ ] **Step 4: Run the tests**

Run: `uv run --extra dev python -m pytest -q tests/test_doctor.py tests/test_docs.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/doctor.py tests/test_doctor.py docs/guide.md docs/backlog.md
git commit -m "Doctor --repo: without enterprise, say which needed modules are on no addons path"
```

---

### Task 4: Remote reachable (`check_remotes`)

**Files:**
- Modify: `src/odoo_ci/doctor.py` (new `check_remotes`; `run_checks` calls it after the version checks)
- Modify: `docs/guide.md` (Troubleshooting: a `**remote**` entry), `docs/cli-json.md` (Doctor check names),
  `tests/test_docs.py` (`"remote"` in `test_guide_troubleshooting_covers_every_doctor_check`)
- Test: `tests/test_doctor.py`

**Interfaces:**
- Consumes: `gitutil.ls_remote`, `gitutil.remotes` (Task 1); `GitError`, `GitTimeout` from `errors.py`.
- Produces: `check_remotes(cfg: Config, environ: Mapping[str, str] | None = None, ls_remote=gitutil.ls_remote,
  timeout: float = 20) -> list[Check]` — one `Check(f"{v} {name} remote", …)` per source whose
  `(path / ".git").exists()`, in config order; `environ` defaults to `os.environ` and is passed to `ls_remote`.
  `REMOTE_PARALLEL = 4`.

- [ ] **Step 1: Write the failing tests**

```python
def remote_config(tmp_path, sources: dict[str, tuple[Path, str]]):
    return make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        name: SourceRepo(name, path, branch) for name, (path, branch) in sources.items()})})

def test_remote_check_reports_reachable_missing_branch_and_missing_remote(tmp_path):
    odoo = make_repo(tmp_path / "odoo", {"f": "1"})
    add_origin(odoo, tmp_path / "odoo.git", ["18.0"])
    cfg = remote_config(tmp_path, {"odoo": (odoo, "origin/18.0"), "enterprise": (odoo, "origin/17.0"),
                                   "design-themes": (odoo, "upstream/18.0"),
                                   "other": (tmp_path / "nowhere", "origin/18.0")})
    checks = {c.name: c for c in doctor.check_remotes(cfg)}
    assert set(checks) == {"18.0 odoo remote", "18.0 enterprise remote", "18.0 design-themes remote"}
    assert checks["18.0 odoo remote"].status == doctor.OK
    assert checks["18.0 enterprise remote"].status == doctor.FAIL
    assert checks["18.0 enterprise remote"].detail == "origin has no branch 17.0"
    assert checks["18.0 design-themes remote"].detail == f"no remote `upstream` in {odoo}"
    assert f"git -C {odoo} remote -v" in checks["18.0 design-themes remote"].fix

def test_remote_check_fails_with_gits_reason_and_the_shell_hint(tmp_path):
    clone = ssh_clone(tmp_path)
    ssh = fake_ssh(tmp_path, 'echo "git@github.com: Permission denied (publickey)." >&2; exit 255')
    [check] = doctor.check_remotes(remote_config(tmp_path, {"odoo": (clone, "origin/main")}), environ=with_ssh(ssh))
    assert check.status == doctor.FAIL and "Permission denied (publickey)" in check.detail
    assert "this shell has no SSH agent" in check.fix

def test_a_silent_remote_fails_after_the_timeout(tmp_path):
    clone = ssh_clone(tmp_path)
    cfg = remote_config(tmp_path, {"odoo": (clone, "origin/main")})
    [check] = doctor.check_remotes(cfg, environ=with_ssh(fake_ssh(tmp_path, "sleep 60")), timeout=1)
    assert check.status == doctor.FAIL and check.detail == "origin did not answer in 1 s"

def test_remote_checks_run_four_at_a_time(tmp_path):
    ...  # 6 sources, all `make_repo` checkouts with an origin; a fake ls_remote that sleeps 0.2 s and tracks
         # the number running at once under a lock
    assert peak == 4 and [c.status for c in checks] == [doctor.OK] * 6
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_doctor.py -k remote`
Expected: FAIL — `AttributeError: module 'odoo_ci.doctor' has no attribute 'check_remotes'`.

- [ ] **Step 3: Implement**

Per source (in a `ThreadPoolExecutor(max_workers=REMOTE_PARALLEL)`, `pool.map` to keep config order),
`remote, _, branch = src.branch.partition("/")`:

| outcome | status | detail | fix |
|---|---|---|---|
| `remote not in remotes(path)` | FAIL | `` no remote `<remote>` in <path> `` | `` `git -C <path> remote -v` lists its remotes: set versions."<v>".sources.<name>.branch to `<one of them>/<branch>` `` |
| `ls_remote` True | OK | `<remote>/<branch> answers without a prompt` | — |
| `ls_remote` False | FAIL | `<remote> has no branch <branch>` | `` `git -C <path> ls-remote --heads <remote>` lists its branches: fix versions."<v>".sources.<name>.branch `` |
| `GitTimeout` | FAIL | `<remote> did not answer in <timeout:g> s` | the error's hint |
| `GitError` | FAIL | `<remote>: <error>` | the error's hint, else `` run `git -C <path> ls-remote --heads <remote> <branch>` in this shell to see why `` |

`run_checks`: `checks += _guarded("remotes", check_remotes, cfg)` right after the per-version loop.
Docs: `docs/cli-json.md` lists `<version> <source> remote` per source checkout; `docs/guide.md` Troubleshooting
gets `**remote**` (`<version> <source> remote`): doctor runs `git ls-remote` from your shell, without prompts;
fix the agent (`ssh-add`) or the remote/branch it names. A remote that passes here but fails in `sources fetch`
points at the daemon's environment (see **daemon**).

- [ ] **Step 4: Run the tests**

Run: `uv run --extra dev python -m pytest -q tests/test_doctor.py tests/test_docs.py tests/test_cli.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/doctor.py tests/test_doctor.py tests/test_docs.py docs/guide.md docs/cli-json.md
git commit -m "Doctor: each source's remote must answer git ls-remote without a prompt"
```

---

### Task 5: Daemon SSH agent (`/health` `ssh_agent`, `check_daemon` WARN)

**Files:**
- Modify: `src/odoo_ci/daemon/app.py` (`health`), `src/odoo_ci/client.py` (`DaemonClient.health`),
  `src/odoo_ci/doctor.py` (`check_daemon`)
- Modify: `docs/cli-json.md` (a short "Daemon (`odoo-ci daemon status --json`)" section: `GET /health` fields
  `ok`, `version`, `pid`, `started_at`, `ssh_agent` (since 2026-11-02)), `docs/guide.md` (**daemon** entry)
- Test: `tests/test_daemon.py`, `tests/test_doctor.py`

**Interfaces:**
- Produces:
  - `/health` → adds `"ssh_agent": "SSH_AUTH_SOCK" in os.environ`.
  - `DaemonClient.health() -> dict | None` — the `/health` JSON, None when unreachable, non-200 or not JSON.
  - `check_daemon(cfg: Config, client=None, environ: Mapping[str, str] | None = None) -> Check` (`environ`
    defaults to `os.environ`).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_daemon.py
def test_health_says_whether_the_daemon_has_an_ssh_agent(api, monkeypatch):
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agent")
    assert api.http.get("/health").json()["ssh_agent"] is True
    monkeypatch.delenv("SSH_AUTH_SOCK")
    assert api.http.get("/health").json()["ssh_agent"] is False

# tests/test_doctor.py
def daemon(health: dict | None):
    return SimpleNamespace(healthy=lambda: True, stale_daemon=lambda: False, health=lambda: health)

def test_daemon_without_the_shells_ssh_agent_warns(tmp_path):
    cfg, shell = make_config(tmp_path), {"SSH_AUTH_SOCK": "/s"}
    check = doctor.check_daemon(cfg, daemon({"ssh_agent": False}), environ=shell)
    assert check.status == doctor.WARN and "SSH agent" in check.detail
    assert check.fix == "restart the daemon from this shell: `odoo-ci daemon stop`"
    assert doctor.check_daemon(cfg, daemon({"ssh_agent": True}), environ=shell).status == doctor.OK
    assert doctor.check_daemon(cfg, daemon({"ssh_agent": False}), environ={}).status == doctor.OK
    assert doctor.check_daemon(cfg, daemon({}), environ=shell).status == doctor.OK  # a daemon from before the field
```

Also give the existing `SimpleNamespace` stubs in `test_chrome_data_dir_and_daemon_checks` a `health`.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra dev python -m pytest -q tests/test_daemon.py tests/test_doctor.py -k "ssh_agent or daemon"`
Expected: FAIL — `KeyError: 'ssh_agent'` / unexpected keyword `environ`.

- [ ] **Step 3: Implement**

`check_daemon` order: not running → today's OK; stale → today's WARN (its fix restarts it too); then WARN when
`"SSH_AUTH_SOCK" in environ and (client.health() or {}).get("ssh_agent") is False`, detail "running without an
SSH agent, unlike this shell: its `sources fetch` over SSH fails", fix per the spec; else OK "running".
Guide **daemon**: add the SSH-agent warning and its fix.

- [ ] **Step 4: Run the tests**

Run: `uv run --extra dev python -m pytest -q tests/test_daemon.py tests/test_doctor.py tests/test_cli.py tests/test_docs.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/daemon/app.py src/odoo_ci/client.py src/odoo_ci/doctor.py tests/test_daemon.py \
        tests/test_doctor.py docs/cli-json.md docs/guide.md
git commit -m "Doctor: warn when the daemon lacks the shell's SSH agent (/health ssh_agent)"
```

---

### Task 6: Verify and record

**Files:**
- Modify: `docs/superpowers/specs/2026-10-29-setup-flow-design.md` (status line: C built on `doctor-checks`)
- Create: `docs/handoff/2026-11-0X-doctor-checks-done.md` (state, test counts, manual check, next: B)

- [ ] **Step 1: Full unit + PostgreSQL suite**

Run: `uv run --extra dev python -m pytest -q`
Expected: all pass (main had 769 passed, 35 skipped; plus this plan's tests). Real Odoo is not needed: no run
code changed.

- [ ] **Step 2: Doctor on this machine's config, inside the sandbox**

Run: `ODOOCI_CONFIG=<a scratch config under ~/Dev/.other with the 18.0 checkouts> uv run --extra dev python -c
"from odoo_ci.entry import main; main()" doctor` (not `uv run odoo-ci`: the `.venv` script shebangs name the old
repo path)
Expected: `18.0 … remote` lines FAIL fast (GitHub is blocked in the sandbox) with git's reason, no hang; no crash.

- [ ] **Step 3: Write the handoff and the spec status; commit**

The handoff lists the manual check for the user, outside the sandbox: reinstall
(`uv tool install --managed-python --python 3.12 /home/odoo/Dev/.other/odoo-ci --reinstall`), `odoo-ci doctor`
(every remote line OK within ~20 s), `env -u SSH_AUTH_SOCK odoo-ci doctor` (ssh remotes FAIL with "this shell has
no SSH agent"), `odoo-ci daemon stop && env -u SSH_AUTH_SOCK odoo-ci daemon start` then `odoo-ci doctor` (daemon
WARN), `odoo-ci daemon stop`.

```bash
git add docs/superpowers/specs/2026-10-29-setup-flow-design.md docs/handoff/2026-11-0X-doctor-checks-done.md
git commit -m "Handoff: part C (doctor) built on doctor-checks"
```
