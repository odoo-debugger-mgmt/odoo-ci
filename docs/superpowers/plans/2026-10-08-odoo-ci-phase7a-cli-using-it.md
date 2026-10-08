# odoo-ci phase 7a: CLI experience, using it (Implementation Plan)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every human view of the daily loop answers its question at once (did it pass, what is mine, why is it slow, what next): `run` follows the run live in a terminal, `watch` follows any run, views are grouped and end with the next command, errors say what to do, and every command has `-h` and examples.

**Architecture:** A new `ui.py` holds a TTY-aware rich console, formatters, and one render function per view; views take the JSON dicts of `docs/cli-json.md` and never talk to the daemon. A new `follow.py` polls a run and drives a progress line. `cli.py` only wires arguments, client calls and `--json` vs `ui`. The daemon adds one field (`queue`), a start time on `/health`, and returns an optional `hint` with errors.

**Tech Stack:** Python ≥3.12, Typer 0.27 (rich help), rich (already installed with Typer), FastAPI daemon, SQLite store, pytest.

**Spec:** `docs/superpowers/specs/2026-10-08-odoo-ci-cli-experience-design.md` (sections "Information principles", "Views (7a)", "Architecture"). Parent: `docs/superpowers/specs/2026-10-02-odoo-ci-design.md` ("Delivery phases" item 7).

## Global Constraints

- `--json` output, its fields' meanings and the exit codes do not change (`docs/cli-json.md`); fields may be added. Agents and `skill/odoo-ci/SKILL.md` keep working unchanged.
- Human output is rich when stdout is a terminal, plain text otherwise or when `NO_COLOR` is set. Colour never carries meaning alone: every status also has a word or a symbol (✓ ✗ ! ·).
- Human text is built with `rich.text.Text` (never console markup), so test names and messages containing `[brackets]` print verbatim.
- Python ≥3.12 for odoo-ci. `bootstrap.py` stays stdlib-only (not touched here).
- Every database odoo-ci creates or drops starts with `odooci_` (not touched here).
- Commit after every task; messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Stage files explicitly (never `git add -A`; `.mcp.json`, `.claude/` and sandbox placeholder files like `.bashrc` are local).
- Unit tests: `uv run pytest -q`. Real-Odoo tests (only needed once, at the end): `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/odoo-ci-testdata uv run pytest -q` (~17 min; start with `run_in_background`).

## Review Focus

1. **A run that ends while the user is not looking** (`status N` on a finished run that was never followed) must show the same summary as the end of `run`: pinned by `test_status_shows_the_run_summary_with_its_failures` (Task 7).
2. **Text that looks like rich markup** (`[bold]`, `:smile:` in an assertion message) must print verbatim, not be styled or swallowed: `test_markup_like_text_prints_verbatim` (Task 1).
3. **Ctrl-C while following** must leave the run running and say how to come back (exit 130); Ctrl-C while only waiting for labels must show the summary, not "detached": `test_ctrl_c_while_running_detaches`, `test_ctrl_c_while_waiting_for_labels_returns_the_run` (Task 6).
4. **Old daemons and old stored runs** without `queue`, `labels`, `selection.additive`, `base_sha` or timestamps must render without a KeyError: `test_a_minimal_run_renders` (Task 2).
5. **A piped `odoo-ci run`** (not a terminal) must queue and return as today, never block: `test_run_in_a_pipe_queues_and_returns` (Task 7).

## File Structure

```
src/odoo_ci/
  ui.py          NEW  console, formatters, render_* views (Tasks 1–4)
  follow.py      NEW  follow loop for run/watch (Task 6)
  store.py       queue_info, `queue` in run dicts (Task 5)
  daemon/app.py  /health started_at (Task 5); error hint (Task 8)
  errors.py      OdooCiError(message, hint=None) (Task 8)
  client.py      hint from daemon errors, stale_daemon() (Task 8)
  config.py, project.py, gitutil.py   hints on three errors (Task 8)
  cli.py         views wired, --detach, watch, --all, hints, -h, examples, completion (Tasks 7–9)
tests/test_ui.py, tests/test_follow.py NEW; tests/test_cli.py, test_store.py, test_daemon.py,
  test_config.py, test_docs.py updated
docs/cli-json.md (queue, fix line), README.md (Use block)
```

---

### Task 1: `ui.py` foundations: console, formatters, failure lines

**Files:**
- Create: `src/odoo_ci/ui.py`
- Test: `tests/test_ui.py`

**Interfaces:**
- Produces (`odoo_ci.ui`): constants `OK, FAIL, WARN, DOT = "✓", "✗", "!", "·"`, `SYMBOL`, `STYLE`, `ON_BASE = ("baseline", "basecheck")`; `interactive() -> bool`; `make_console(file=None, *, plain: bool | None = None, width: int | None = None) -> rich.console.Console`; `ago(ts: float | None, now: float) -> str`; `duration(seconds: float | None) -> str`; `clock(seconds: float) -> str`; `short(sha: str | None) -> str`; `first_line(text: str | None) -> str`; `plural(n: int, word: str) -> str`; `counts_text(counts: dict) -> str`; `test_name(r: dict) -> str`; `kind_text(r: dict) -> str`; `failure_line(r: dict, *, indent: int = 2, with_duration: bool = False) -> rich.text.Text`.

- [ ] **Step 1: Write the failing tests.** Create `tests/test_ui.py`:

```python
import io

from odoo_ci import ui

NOW = 1_790_000_400.0


def render(fn, *args, **kwargs) -> str:
    buf = io.StringIO()
    fn(ui.make_console(buf, plain=True, width=200), *args, **kwargs)
    return buf.getvalue()


def squash(text: str) -> list[str]:
    """Lines with runs of spaces collapsed: tests pin words and order, not column widths."""
    return [" ".join(line.split()) for line in text.splitlines()]


def printed(renderable) -> str:
    return render(lambda con: con.print(renderable))


def test_human_units():
    assert ui.ago(None, NOW) == "-"
    assert [ui.ago(NOW - s, NOW) for s in (10, 90, 7200, 3 * 86400)] == [
        "just now", "2 min ago", "2 h ago", "3 d ago"]
    assert [ui.duration(s) for s in (None, 1.234, 400, 3725)] == ["-", "1.2s", "6m40s", "1h02m"]
    assert ui.clock(375) == "6:15" and ui.clock(3725) == "1:02:05"
    assert ui.short("1a2b3c4d5e") == "1a2b3c4" and ui.short(None) == "-"
    assert ui.first_line("a\nb") == "a" and ui.first_line(None) == ""
    assert ui.plural(1, "run") == "1 run" and ui.plural(2, "run") == "2 runs"
    assert ui.counts_text({"pass": 128, "fail": 2, "skip": 3}) == "128 passed · 2 failed · 3 skipped"
    assert ui.counts_text({}) == "no results yet"


def test_test_names_say_what_failed():
    base = {"id": 1, "module": "m", "klass": "C", "method": "test_x"}
    assert ui.test_name({**base, "test_id": "odoo.addons.m.tests.t.C.test_x"}) == "m:C.test_x"
    assert ui.test_name({**base, "test_id": "log:odoo.addons.m"}) == "log:odoo.addons.m (during C.test_x)"
    assert ui.test_name({"id": 2, "test_id": "install", "module": "psae_x", "klass": None,
                         "method": None}) == "install of psae_x"


def test_failure_lines_show_id_name_and_first_message_line():
    r = {"id": 345, "test_id": "x", "module": "m", "klass": "C", "method": "test_x", "duration": 1.0,
         "message": "AssertionError: 1 != 2\nmore"}
    assert printed(ui.failure_line(r)) == "  ✗    345  m:C.test_x  AssertionError: 1 != 2\n"
    assert printed(ui.failure_line(r, indent=4, with_duration=True)) == \
        "    ✗    345  m:C.test_x  1.0s  AssertionError: 1 != 2\n"
    install = {"id": 2, "test_id": "install", "module": "psae_x", "klass": None, "method": None,
               "message": None}
    assert "install of psae_x  install/update failed: no test ran" in printed(ui.failure_line(install))
    log = {"id": 3, "test_id": "log:odoo.addons.m", "module": "m", "klass": None, "method": None,
           "message": None}
    assert "error logged outside an assertion" in printed(ui.failure_line(log))


def test_markup_like_text_prints_verbatim():
    r = {"id": 1, "test_id": "x", "module": "m", "klass": "C", "method": "t",
         "message": "[bold]x[/] :smile:"}
    assert "[bold]x[/] :smile:" in printed(ui.failure_line(r))


def test_console_is_plain_when_not_a_terminal_or_no_color(monkeypatch):
    assert ui.make_console(io.StringIO()).no_color
    assert not ui.make_console(io.StringIO(), plain=False).no_color
    monkeypatch.setenv("NO_COLOR", "1")

    class Tty(io.StringIO):
        def isatty(self):
            return True

    assert ui.make_console(Tty()).no_color
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_ui.py -q`
Expected: FAIL at collection: `ImportError: cannot import name 'ui' from 'odoo_ci'`.

- [ ] **Step 3: Implement.** Create `src/odoo_ci/ui.py`:

```python
"""Human output of the CLI: a TTY-aware console, formatters, and one render function per view.

Views take the JSON shapes of docs/cli-json.md (plain dicts) and write to a console; nothing here
talks to the daemon. Text is built with rich.text.Text, never console markup, so test names and
messages that contain [brackets] print as they are.
"""
from __future__ import annotations

import os
import sys

from rich.console import Console
from rich.text import Text

OK, FAIL, WARN, DOT = "✓", "✗", "!", "·"
SYMBOL = {"passed": OK, "failed": FAIL, "error": FAIL, "cancelled": WARN, "aborted": WARN,
          "queued": DOT, "running": DOT}
STYLE = {"passed": "green", "failed": "red", "error": "red", "cancelled": "yellow",
         "aborted": "yellow", "queued": "cyan", "running": "cyan"}
RESULT_STYLE = {"pass": "green", "fail": "red", "error": "red", "skip": "yellow"}
COUNT_WORDS = (("pass", "passed"), ("fail", "failed"), ("error", "error"), ("skip", "skipped"))
ON_BASE = ("baseline", "basecheck")  # runs of the base branch: their failures are never labelled


def interactive() -> bool:
    """Whether stdout is a terminal someone is watching: then `run` follows the run live."""
    return sys.stdout.isatty()


def make_console(file=None, *, plain: bool | None = None, width: int | None = None) -> Console:
    """Rich output in a terminal; plain text (no colour, no live updates) when piped or NO_COLOR."""
    if plain is None:
        plain = not (file or sys.stdout).isatty() or "NO_COLOR" in os.environ
    return Console(file=file, width=width, no_color=plain, force_terminal=False if plain else None,
                   highlight=False, emoji=False, soft_wrap=True)


def ago(ts: float | None, now: float) -> str:
    if not ts:
        return "-"
    seconds = max(0.0, now - ts)
    if seconds < 45:
        return "just now"
    if seconds < 3600:
        return f"{round(seconds / 60) or 1} min ago"
    if seconds < 86400:
        return f"{round(seconds / 3600)} h ago"
    return f"{round(seconds / 86400)} d ago"


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, secs = divmod(int(round(seconds)), 60)
    if minutes < 60:
        return f"{minutes}m{secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m"


def clock(seconds: float) -> str:
    minutes, secs = divmod(int(max(0.0, seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def short(sha: str | None) -> str:
    return sha[:7] if sha else "-"


def first_line(text: str | None) -> str:
    return text.splitlines()[0] if text else ""


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def counts_text(counts: dict) -> str:
    parts = [f"{counts[key]} {word}" for key, word in COUNT_WORDS if counts.get(key)]
    return f" {DOT} ".join(parts) or "no results yet"


def test_name(r: dict) -> str:
    if r["test_id"] == "install":
        return f"install of {r['module']}" if r.get("module") else "install"
    if r["test_id"].startswith("log:"):
        during = f" (during {r['klass']}.{r['method']})" if r.get("klass") else ""
        return f"{r['test_id']}{during}"
    if r.get("klass"):
        return f"{r['module']}:{r['klass']}.{r['method']}"
    return r["test_id"]


def kind_text(r: dict) -> str:
    """What a result that is not a test means."""
    if r["test_id"] == "install":
        return "install/update failed: no test ran"
    if r["test_id"].startswith("log:"):
        return "error logged outside an assertion"
    return ""


def failure_line(r: dict, *, indent: int = 2, with_duration: bool = False) -> Text:
    """`✗ <result id>  <test>  [<duration>]  <first message line>`: enough to pick one to open."""
    detail = first_line(r.get("message")) or kind_text(r)
    took = f"  {duration(r['duration'])}" if with_duration and r.get("duration") is not None else ""
    return Text.assemble(" " * indent, (FAIL, "red"), f" {r['id']:>6}  ", (test_name(r), "bold"),
                         took, f"  {detail}" if detail else "")
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_ui.py -q`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/ui.py tests/test_ui.py
git commit -m "ui: TTY-aware console, human units and failure lines

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Run views: summary, progress, table

**Files:**
- Modify: `src/odoo_ci/ui.py`
- Test: `tests/test_ui.py`

**Interfaces:**
- Consumes: Task 1's formatters and `failure_line`.
- Produces (`odoo_ci.ui`): `PHASES: dict[str, str]`, `NEW_SHOWN = 10`; `run_seconds(run: dict, now: float) -> float | None`; `queue_text(queue: dict | None) -> str`; `progress_text(run: dict, *, hint: str | None = None) -> str`; `run_header(run: dict) -> str`; `selection_line(run: dict) -> str`; `labelling_text(run: dict, check: dict | None) -> str`; `next_step(run: dict, failures: list[dict]) -> str | None`; `run_result(run: dict) -> str`; `render_run(con, run: dict, failures: list[dict], *, now: float) -> None` (`failures`: the run's fail/error results in light form, any label); `render_runs(con, runs: list[dict], *, now: float) -> None`.
- The run dict may come from an old daemon or an old stored run: every key except `id`, `status`, `mode` is read with `.get`.

- [ ] **Step 1: Write the failing tests.** Append to `tests/test_ui.py`:

```python
def run(**kw):
    base = {"id": 42, "mode": "fast", "status": "failed", "phase": None, "project_name": "psae-acme",
            "project_root": "/repo", "version": "18.0", "base_sha": "1a2b3c4d5e6f", "dirty": 1,
            "counts": {"pass": 128, "fail": 2, "skip": 3}, "labels": {"new": 1, "baseline": 1},
            "warnings": [], "error": None, "queue": None, "selection": None,
            "created_at": NOW - 520, "started_at": NOW - 520, "finished_at": NOW - 120}
    base.update(kw)
    return base


FAIL_NEW = {"id": 345, "run_id": 42, "test_id": "t1", "module": "psae_x", "klass": "TestFoo",
            "method": "test_bar", "status": "fail", "duration": 1.0,
            "message": "AssertionError: 1 != 2", "label": "new"}
FAIL_BASE = {**FAIL_NEW, "id": 346, "klass": "TestOld", "message": "old", "label": "baseline"}


def test_failed_run_summary_leads_with_the_verdict_and_what_is_yours():
    assert squash(render(ui.render_run, run(), [FAIL_NEW, FAIL_BASE], now=NOW)) == [
        "✗ run 42 failed in 6m40s · fast · psae-acme 18.0 · 2 min ago",
        "base @ 1a2b3c4 · with uncommitted changes",
        "133 tests: 128 passed · 2 failed · 3 skipped",
        "yours (new) 1",
        "✗ 345 psae_x:TestFoo.test_bar AssertionError: 1 != 2",
        "not yours (baseline: also failing on the base branch) 1 · odoo-ci failures 42 --label baseline",
        "next: odoo-ci failure 345, fix, then odoo-ci rerun-failed 42",
    ]


def test_summary_variants_say_what_to_do():
    passed = squash(render(ui.render_run, run(status="passed", counts={"pass": 5}, labels={}), [],
                           now=NOW))
    assert passed[0].startswith("✓ run 42 passed in 6m40s")
    assert passed[-1] == "next: before asking for review: odoo-ci run --full"

    only_base = squash(render(ui.render_run, run(labels={"baseline": 2}), [FAIL_BASE], now=NOW))
    assert "✓ nothing of yours failed: every failure also fails on the base branch" in only_base
    assert not any(line.startswith("next:") for line in only_base)

    unlabelled = squash(render(ui.render_run, run(labels={"unlabelled": 2}), [], now=NOW))
    assert "not labelled yet 2: being checked against the base branch · odoo-ci watch 42" in unlabelled
    assert unlabelled[-1] == "next: odoo-ci watch 42 (labels arrive in a few minutes)"

    many = [{**FAIL_NEW, "id": 300 + i} for i in range(12)]
    lines = squash(render(ui.render_run, run(labels={"new": 12}), many, now=NOW))
    assert sum(line.startswith("✗ 3") for line in lines) == 10
    assert "… 2 more: odoo-ci failures 42 --label new" in lines

    install = {"id": 2, "run_id": 42, "test_id": "install", "module": "psae_x", "klass": None,
               "method": None, "status": "error", "message": "psae_x: KeyError 'x'", "label": None}
    error = squash(render(ui.render_run, run(status="error", error="module psae_x could not be installed",
                                             counts={"error": 1}, labels={}), [install], now=NOW))
    assert error[0].startswith("✗ run 42 error after 6m40s")
    assert "error: module psae_x could not be installed" in error
    assert "✗ 2 install of psae_x psae_x: KeyError 'x'" in error
    assert error[-1] == "next: odoo-ci failure 2"

    warned = squash(render(ui.render_run, run(warnings=["Chrome not found"]), [FAIL_NEW], now=NOW))
    assert "! Chrome not found" in warned


def test_queued_running_and_base_branch_runs():
    queued = squash(render(ui.render_run, run(status="queued", base_sha=None, dirty=None, counts={},
                                              labels={}, queue={"ahead": 2, "running": 41},
                                              started_at=None, finished_at=None), [], now=NOW))
    assert queued == ["· run 42 queued · fast · psae-acme 18.0 · 9 min ago",
                      "queued · 2 runs ahead (run 41 running)", "next: odoo-ci watch 42"]

    baseline = squash(render(ui.render_run, run(mode="baseline", labels={}, dirty=0), [], now=NOW))
    assert "the base branch @ 1a2b3c4" in baseline
    assert "failing on the base branch: 2 · odoo-ci failures 42" in baseline
    assert not any(line.startswith(("yours", "next:")) for line in baseline)


def test_progress_text_explains_waiting():
    queued = run(status="queued", queue={"ahead": 2, "running": 41})
    assert ui.progress_text(queued, hint="last fast run here took 6m12s") == \
        "queued · 2 runs ahead (run 41 running) · last fast run here took 6m12s"
    assert ui.progress_text(run(status="queued", queue=None)) == "queued"
    assert ui.progress_text(run(status="running", phase="template")) == \
        "building the template database (first run on these sources: 10–30 min)"
    assert ui.progress_text(run(status="running", phase="tests", counts={"pass": 3})) == "tests · 3 passed"
    assert ui.progress_text(run(status="running", phase="tests", counts={})) == "tests · no results yet"
    assert ui.run_header(run()) == "run 42 · fast · psae-acme 18.0 · base @ 1a2b3c4 · with uncommitted changes"
    sel = {"selected_classes": 35, "total_classes": 699, "coverage": 0.05}
    assert ui.selection_line(run(selection=sel)) == \
        "selected 35 of 699 test classes (5%) · why: odoo-ci explain 42"
    assert ui.labelling_text(run(labels={"unlabelled": 1}), {"id": 43, "status": "running"}) == \
        "checking 1 failure on the base branch (run 43 running) · Ctrl-C to skip"


def test_run_table_shows_one_line_per_run():
    runs = [run(),
            run(id=41, mode="full", status="passed", counts={"pass": 1412}, labels={},
                created_at=NOW - 3600, started_at=NOW - 3600, finished_at=NOW - 3600 + 1862),
            run(id=40, mode="baseline", status="passed", counts={"pass": 10, "fail": 80}, labels={},
                created_at=NOW - 7200, started_at=NOW - 7200, finished_at=NOW - 7200 + 1795)]
    lines = render(ui.render_runs, runs, now=NOW).splitlines()
    assert lines[0] == "psae-acme (18.0)"
    assert lines[1].split() == ["id", "when", "mode", "status", "took", "result"]
    assert lines[2].split() == ["42", "9", "min", "ago", "fast", "failed", "6m40s", "1", "new", "·",
                                "1", "baseline"]
    assert lines[3].split() == ["41", "1", "h", "ago", "full", "passed", "31m02s", "1412", "passed"]
    assert lines[4].split() == ["40", "2", "h", "ago", "baseline", "passed", "29m55s", "base",
                                "branch:", "80", "failing"]
    assert render(ui.render_runs, [], now=NOW) == "no runs yet for this repo · start one: odoo-ci run\n"


def test_a_minimal_run_renders():
    """Runs stored by older versions, or from an older daemon, lack most keys."""
    minimal = {"id": 7, "status": "passed", "mode": "changed"}
    assert squash(render(ui.render_run, minimal, [], now=NOW))[0] == "✓ run 7 passed · changed"
    assert render(ui.render_runs, [minimal], now=NOW)
    assert ui.progress_text({"id": 7, "status": "running", "mode": "fast"}) == "running"
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_ui.py -q`
Expected: FAIL: the 6 new tests fail with `AttributeError: module 'odoo_ci.ui' has no attribute 'render_run'` (or `progress_text`, `render_runs`); the 5 Task 1 tests pass.

- [ ] **Step 3: Implement.** Append to `src/odoo_ci/ui.py`:

```python
PHASES = {
    "resolve": "resolving the project",
    "sources": "exporting the Odoo sources",
    "template": "building the template database (first run on these sources: 10–30 min)",
    "prepare": "preparing: installing/updating the changed modules",
}
NEW_SHOWN = 10  # new failures listed in a run summary


def run_seconds(run: dict, now: float) -> float | None:
    start = run.get("started_at")
    return None if not start else (run.get("finished_at") or now) - start


def queue_text(queue: dict | None) -> str:
    if not queue:
        return ""
    parts = []
    if queue.get("ahead"):
        parts.append(f"{plural(queue['ahead'], 'run')} ahead")
    if queue.get("running"):
        parts.append(f"(run {queue['running']} running)")
    return " ".join(parts)


def progress_text(run: dict, *, hint: str | None = None) -> str:
    """What a queued or running run is doing now, in words."""
    if run["status"] == "queued":
        return f" {DOT} ".join(p for p in ("queued", queue_text(run.get("queue")), hint or "") if p)
    phase = run.get("phase")
    if phase in PHASES:
        return PHASES[phase]
    if phase == "tests":
        return f"tests {DOT} {counts_text(run.get('counts') or {})}"
    return run["status"]


def run_header(run: dict) -> str:
    parts = [f"run {run['id']}", run["mode"],
             f"{run.get('project_name') or ''} {run.get('version') or ''}".strip()]
    if run.get("base_sha"):
        parts.append(f"base @ {short(run['base_sha'])}")
    if run.get("dirty"):
        parts.append("with uncommitted changes")
    return f" {DOT} ".join(p for p in parts if p)


def selection_line(run: dict) -> str:
    sel = run["selection"]
    return (f"selected {sel['selected_classes']} of {sel['total_classes']} test classes "
            f"({sel['coverage']:.0%}) {DOT} why: odoo-ci explain {run['id']}")


def labelling_text(run: dict, check: dict | None) -> str:
    n = (run.get("labels") or {}).get("unlabelled", 0)
    text = f"checking {plural(n, 'failure')} on the base branch"
    if check:
        text += f" (run {check['id']} {check['status']})"
    return f"{text} {DOT} Ctrl-C to skip"


def next_step(run: dict, failures: list[dict]) -> str | None:
    """The command to type next, with real ids; None when there is nothing to do."""
    rid, status, labels = run["id"], run["status"], run.get("labels") or {}
    if status in ("queued", "running"):
        return f"odoo-ci watch {rid}"
    if status == "error":
        first = next((r for r in failures if r["test_id"] == "install"), None) or (
            failures[0] if failures else None)
        return f"odoo-ci failure {first['id']}" if first else None
    if run["mode"] in ON_BASE:
        return None
    new = [r for r in failures if r.get("label") == "new"]
    if new:
        return f"odoo-ci failure {new[0]['id']}, fix, then odoo-ci rerun-failed {rid}"
    if labels.get("unlabelled"):
        return f"odoo-ci watch {rid} (labels arrive in a few minutes)"
    if status == "passed" and run["mode"] != "full":
        return "before asking for review: odoo-ci run --full"
    return None


def _label_groups(con: Console, run: dict, failures: list[dict]) -> None:
    rid, labels = run["id"], run.get("labels") or {}
    if labels.get("new"):
        con.print(Text(f"  yours (new) {labels['new']}", style="bold red"))
        for r in [r for r in failures if r.get("label") == "new"][:NEW_SHOWN]:
            con.print(failure_line(r, indent=4))
        if labels["new"] > NEW_SHOWN:
            con.print(f"    … {labels['new'] - NEW_SHOWN} more: odoo-ci failures {rid} --label new")
    if labels.get("unlabelled"):
        con.print(f"  not labelled yet {labels['unlabelled']}: being checked against the base branch "
                  f"{DOT} odoo-ci watch {rid}")
    if labels.get("baseline"):
        con.print(f"  not yours (baseline: also failing on the base branch) {labels['baseline']} "
                  f"{DOT} odoo-ci failures {rid} --label baseline")
        if not labels.get("new") and not labels.get("unlabelled"):
            con.print(Text(f"  {OK} nothing of yours failed: every failure also fails on the base branch",
                           style="green"))


def render_run(con: Console, run: dict, failures: list[dict], *, now: float) -> None:
    """A run's summary: verdict, counts, failures by label (yours first), warnings, next command."""
    status, rid = run["status"], run["id"]
    took = run_seconds(run, now)
    verdict = f"run {rid} {status}"
    if took is not None and status not in ("queued", "running"):
        verdict += f" {'after' if status == 'error' else 'in'} {duration(took)}"
    tail = [run["mode"], f"{run.get('project_name') or ''} {run.get('version') or ''}".strip()]
    stamp = run.get("finished_at") or run.get("started_at") or run.get("created_at")
    if stamp:
        tail.append(ago(stamp, now))
    con.print(Text.assemble((SYMBOL.get(status, DOT), STYLE.get(status, "")), " ", (verdict, "bold"),
                            "".join(f" {DOT} {part}" for part in tail if part)))
    if run.get("base_sha"):
        on_base = run["mode"] in ON_BASE
        con.print(f"  {'the base branch' if on_base else 'base'} @ {short(run['base_sha'])}"
                  + (f" {DOT} with uncommitted changes" if run.get("dirty") and not on_base else ""))
    counts = run.get("counts") or {}
    if status in ("queued", "running"):
        con.print(f"  {progress_text(run)}")
    elif counts:
        con.print(f"  {plural(sum(counts.values()), 'test')}: {counts_text(counts)}")
    if run.get("error"):
        con.print(Text(f"  error: {run['error']}", style="red"))
    if status == "error":
        for r in failures:
            if r["test_id"] == "install":
                con.print(failure_line(r, indent=4))
    elif run["mode"] in ON_BASE:
        failing = counts.get("fail", 0) + counts.get("error", 0)
        if failing:
            con.print(f"  failing on the base branch: {failing} {DOT} odoo-ci failures {rid}")
    else:
        _label_groups(con, run, failures)
    for warning in run.get("warnings") or []:
        con.print(Text(f"  {WARN} {warning}", style="yellow"))
    step = next_step(run, failures)
    if step:
        con.print(Text(f"  next: {step}", style="bold"))


def run_result(run: dict) -> str:
    """The result column of the run table."""
    status, counts, labels = run["status"], run.get("counts") or {}, run.get("labels") or {}
    if status == "queued":
        ahead = (run.get("queue") or {}).get("ahead")
        return f"waiting, {ahead} ahead" if ahead else "waiting"
    if status == "running":
        return progress_text(run)
    if status == "error":
        return first_line(run.get("error"))[:60] or "error"
    failing = counts.get("fail", 0) + counts.get("error", 0)
    if run["mode"] in ON_BASE:
        return f"base branch: {failing} failing" if failing else "base branch: all passed"
    parts = [f"{labels[key]} {key}" for key in ("new", "unlabelled", "baseline") if labels.get(key)]
    if parts:
        return f" {DOT} ".join(parts)
    return f"{counts.get('pass', 0)} passed" if counts else "no results"


def render_runs(con: Console, runs: list[dict], *, now: float) -> None:
    if not runs:
        con.print(f"no runs yet for this repo {DOT} start one: odoo-ci run")
        return
    first = runs[0]
    con.print(Text(f"{first.get('project_name') or ''} ({first.get('version') or '?'})", style="bold"))
    con.print(f"  {'id':>5}  {'when':<11}  {'mode':<9}  {'status':<9}  {'took':<7}  result")
    for run in runs:
        took = run_seconds(run, now)
        status = run["status"]
        con.print(Text.assemble(
            f"  {run['id']:>5}  {ago(run.get('created_at'), now):<11}  {run['mode']:<9}  ",
            (f"{status:<9}", STYLE.get(status, "")),
            f"  {duration(took) if took is not None else '-':<7}  {run_result(run)}"))
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_ui.py -q`
Expected: 11 passed.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/ui.py tests/test_ui.py
git commit -m "ui: run summary (verdict, yours/not yours, next step), progress text, run table

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Result views: failures grouped by label, results table, one failure

**Files:**
- Modify: `src/odoo_ci/ui.py`
- Test: `tests/test_ui.py`

**Interfaces:**
- Consumes: Tasks 1–2 (`failure_line`, `test_name`, `kind_text`, `duration`, `first_line`, `RESULT_STYLE`).
- Produces (`odoo_ci.ui`): `LABEL_GROUPS`, `LABEL_MEANING`; `render_failures(con, results: list[dict], *, run_id: int, show_baseline: bool) -> None`; `render_results(con, results: list[dict]) -> None`; `frame_style(line: str, root: str | None) -> str`; `render_failure(con, r: dict, *, root: str | None) -> None` (`root`: the run's `project_root`, or None).

- [ ] **Step 1: Write the failing tests.** Append to `tests/test_ui.py`:

```python
def test_failures_are_grouped_yours_first_and_baseline_collapsed():
    unlabelled = {**FAIL_NEW, "id": 347, "klass": "TestNew2", "label": None}
    lines = squash(render(ui.render_failures, [FAIL_BASE, unlabelled, FAIL_NEW], run_id=42,
                          show_baseline=False))
    assert lines == [
        "yours (new) 1",
        "✗ 345 psae_x:TestFoo.test_bar 1.0s AssertionError: 1 != 2",
        "not labelled yet 1",
        "✗ 347 psae_x:TestNew2.test_bar 1.0s AssertionError: 1 != 2",
        "not yours (baseline: also failing on the base branch) 1 · odoo-ci failures 42 --label baseline",
        "next: odoo-ci failure 345",
    ]
    shown = squash(render(ui.render_failures, [FAIL_BASE], run_id=42, show_baseline=True))
    assert "✗ 346 psae_x:TestOld.test_bar 1.0s old" in shown
    assert render(ui.render_failures, [], run_id=42, show_baseline=False) == "no failures in run 42\n"


def test_results_table_has_one_line_per_result():
    passed = {**FAIL_NEW, "id": 344, "status": "pass", "message": None, "label": None}
    lines = render(ui.render_results, [passed, FAIL_NEW]).splitlines()
    assert lines[0].split() == ["344", "pass", "-", "psae_x:TestFoo.test_bar", "1.0s"]
    assert lines[1].split() == ["345", "fail", "new", "psae_x:TestFoo.test_bar", "1.0s",
                                "AssertionError:", "1", "!=", "2"]
    assert render(ui.render_results, []) == "no results\n"


def test_one_failure_says_whose_it_is_and_how_to_rerun_it():
    detail = {**FAIL_NEW, "worker": 0, "logfile": "/w.log", "log_tail": "LOG LINE",
              "screenshots": ["/s.png"],
              "traceback": 'Traceback (most recent call last):\n'
                           '  File "/repo/psae_x/tests/t.py", line 3, in test_bar\n'
                           '  File "/odoo/odoo/tests/common.py", line 9, in x\n'
                           'AssertionError: 1 != 2'}
    out = render(ui.render_failure, detail, root="/repo")
    lines = out.splitlines()
    assert lines[0] == "✗ fail  psae_x:TestFoo.test_bar  (result 345, run 42, worker 0, 1.0s)"
    assert lines[1] == "  yours: does not fail on the base branch"
    for text in ('  File "/repo/psae_x/tests/t.py", line 3, in test_bar', "--- log tail (/w.log) ---",
                 "LOG LINE", "screenshot: /s.png"):
        assert text in out
    assert lines[-1] == "rerun just this: odoo-ci run --tags /psae_x:TestFoo.test_bar"
    assert ui.frame_style('  File "/repo/psae_x/t.py", line 1', "/repo") == "bold"
    assert ui.frame_style('  File "/odoo/odoo/x.py", line 1', "/repo") == "dim"
    assert ui.frame_style("AssertionError", "/repo") == ""

    log = {**detail, "test_id": "log:odoo.addons.psae_x", "label": None, "traceback": None}
    log_out = render(ui.render_failure, log, root=None)
    assert "error logged outside an assertion" in log_out
    assert "not labelled yet: being checked against the base branch" in log_out
    assert "rerun just this" not in log_out
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_ui.py -q`
Expected: FAIL: the 3 new tests fail with `AttributeError: module 'odoo_ci.ui' has no attribute 'render_failures'` (or `render_results`, `render_failure`); 11 pass.

- [ ] **Step 3: Implement.** Add `import re` to the imports of `src/odoo_ci/ui.py`, and append:

```python
LABEL_GROUPS = (("new", "yours (new)"), (None, "not labelled yet"),
                ("baseline", "not yours (baseline: also failing on the base branch)"))
LABEL_MEANING = {"new": "yours: does not fail on the base branch",
                 "baseline": "not yours: also fails on the base branch with the same sources",
                 None: "not labelled yet: being checked against the base branch"}
FRAME = re.compile(r'^\s*File "([^"]+)"')


def render_failures(con: Console, results: list[dict], *, run_id: int, show_baseline: bool) -> None:
    """Failures grouped yours / not labelled yet / not yours; baseline collapsed unless asked."""
    if not results:
        con.print(f"no failures in run {run_id}")
        return
    shown: list[dict] = []
    for label, title in LABEL_GROUPS:
        group = sorted((r for r in results if r.get("label") == label), key=test_name)
        if not group:
            continue
        if label == "baseline" and not show_baseline:
            con.print(f"{title} {len(group)} {DOT} odoo-ci failures {run_id} --label baseline")
            continue
        con.print(Text(f"{title} {len(group)}", style="bold red" if label == "new" else "bold"))
        for r in group:
            con.print(failure_line(r, indent=2, with_duration=True))
        shown += group
    if shown:
        con.print(Text(f"next: odoo-ci failure {shown[0]['id']}", style="bold"))


def render_results(con: Console, results: list[dict]) -> None:
    if not results:
        con.print("no results")
        return
    for r in results:
        took = duration(r["duration"]) if r.get("duration") is not None else "-"
        con.print(Text.assemble(f"{r['id']:>7}  ", (f"{r['status']:<5}", RESULT_STYLE.get(r["status"], "")),
                                f"  {r.get('label') or '-':<9}  ", test_name(r),
                                f"  {took}  {first_line(r.get('message'))}"))


def frame_style(line: str, root: str | None) -> str:
    """Traceback frames in the client repo stand out; Odoo and library frames are dimmed."""
    match = FRAME.match(line)
    if not match:
        return ""
    if root and match[1].startswith(root.rstrip("/") + "/"):
        return "bold"
    return "dim"


def render_failure(con: Console, r: dict, *, root: str | None) -> None:
    failed = r["status"] in ("fail", "error")
    extra = "".join(f", {part}" for part in (
        f"worker {r['worker']}" if r.get("worker") is not None else "",
        duration(r["duration"]) if r.get("duration") is not None else "") if part)
    con.print(Text.assemble((f"{FAIL if failed else DOT} {r['status']}", RESULT_STYLE.get(r["status"], "")),
                            "  ", (test_name(r), "bold"), f"  (result {r['id']}, run {r['run_id']}{extra})"))
    if failed:
        con.print(f"  {LABEL_MEANING.get(r.get('label'), LABEL_MEANING[None])}")
    if kind_text(r):
        con.print(f"  {kind_text(r)}")
    if r.get("message"):
        con.print()
        con.print(Text(r["message"]))
    if r.get("traceback"):
        con.print()
        for line in r["traceback"].splitlines():
            con.print(Text(line, style=frame_style(line, root)))
    if r.get("log_tail"):
        con.print()
        con.print(Text(f"--- log tail ({r.get('logfile')}) ---", style="dim"))
        con.print(Text(r["log_tail"]))
    for shot in r.get("screenshots") or []:
        con.print(f"screenshot: {shot}")
    if r.get("klass") and r.get("method") and not kind_text(r):
        con.print(Text(f"rerun just this: odoo-ci run --tags /{r['module']}:{r['klass']}.{r['method']}",
                       style="bold"))
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_ui.py -q`
Expected: 14 passed.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/ui.py tests/test_ui.py
git commit -m "ui: failures grouped by label, results table, one failure with its meaning and rerun command

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Explain grouped by rule; baseline and sources views

**Files:**
- Modify: `src/odoo_ci/ui.py`
- Test: `tests/test_ui.py`

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces (`odoo_ci.ui`): `reason_rule(reason: str) -> str` (one of `changed`, `dependent`, `newly`, `model`, `impact`, `checks`, `browser`, `other`); `render_explain(con, data: dict, *, show_all: bool) -> None` (`data`: the `explain --json` object); `render_baseline(con, data: dict, *, now: float) -> None`; `render_sources(con, data: dict, *, now: float) -> None`.
- The grouping reads the reason texts the selector writes (`src/odoo_ci/selector.py`): "changed in this branch", "client module depending on a changed module", "newly in scope: …", "uses M, changed in …", "uses M; high-impact change: …", "checks every view/model/settings model; changed: …", "browser test; assets changed: …".

- [ ] **Step 1: Write the failing tests.** Append to `tests/test_ui.py`:

```python
SEL = {"specs": ["/base:TestEveryModel", "/base:TestInvisibleField", "/psae_x", "/psae_z", "/sale:TestA",
                 "/sale:TestB", "/stock:TestP"],
       "reasons": {
           "/base:TestEveryModel": ["checks every model; changed: sale.order"],
           "/base:TestInvisibleField": ["checks every view; changed: psae_x/views/v.xml: view_x"],
           "/psae_x": ["changed in this branch"],
           "/psae_z": ["client module depending on a changed module"],
           "/sale:TestA": ["uses sale.order, changed in psae_x/models/sale.py: action_confirm() override in SaleOrder"],
           "/sale:TestB": ["uses sale.order, changed in psae_x/models/sale.py: action_confirm() override in SaleOrder"],
           "/stock:TestP": ["uses res.partner; high-impact change: psae_x/models/p.py: write() override in Partner"]},
       "selected_classes": 6, "total_classes": 699, "coverage": 0.0086,
       "additive": {"res.company": ["psae_x/models/c.py: own field x_flag in Company"]}}


def test_explain_groups_the_selection_by_rule():
    data = {"run_id": 42, "mode": "fast", "tags_spec": "…", "selection": SEL}
    assert squash(render(ui.render_explain, data, show_all=False)) == [
        "run 42 · fast · 6 of 699 test classes (1%)",
        "changed modules, run whole psae_x",
        "client modules depending on them psae_z",
        "classes using a changed model 2",
        "sale.order 2 ← psae_x/models/sale.py: action_confirm() override in SaleOrder",
        "high-impact changes 1",
        "res.partner 1 ← psae_x/models/p.py: write() override in Partner",
        "standard checks TestEveryModel (models) · TestInvisibleField (views)",
        "not selected: only your code uses them",
        "res.company",
        "← psae_x/models/c.py: own field x_flag in Company",
        "every class with its reasons: odoo-ci explain 42 --all",
    ]
    every = squash(render(ui.render_explain, data, show_all=True))
    assert "/sale:TestA" in every and "← uses res.partner; high-impact change: psae_x/models/p.py: " \
                                      "write() override in Partner" in every
    none = render(ui.render_explain, {"run_id": 7, "mode": "full", "tags_spec": "/a,/b", "selection": None},
                  show_all=False)
    assert none == "run 7 is a full run: no selection; it ran /a,/b\n"
    assert [ui.reason_rule(r) for r in ("newly in scope: x", "browser test; assets changed: y", "?")] == [
        "newly", "browser", "other"]


def test_baseline_and_sources_views_use_human_units():
    data = {"project": "psae-acme", "base_ref": "origin/staging", "base_sha": "a" * 40, "snapshot": {},
            "baseline": run(id=3, mode="baseline", status="failed", counts={"pass": 5, "fail": 2}, labels={}),
            "pending": run(id=9, mode="baseline", status="queued", queue={"ahead": 1, "running": 8},
                           counts={}, labels={}, started_at=None, finished_at=None)}
    assert squash(render(ui.render_baseline, data, now=NOW)) == [
        "psae-acme: base origin/staging @ aaaaaaa",
        "baseline: run 3 failed, 2 failing tests · finished 2 min ago · took 6m40s",
        "pending: run 9 queued · 1 run ahead (run 8 running)"]
    empty = squash(render(ui.render_baseline, {**data, "baseline": None, "pending": None}, now=NOW))
    assert empty[1] == ("baseline: none for the current sources yet · it runs in the background after "
                        "your next run, or now: odoo-ci baseline run")

    sources = {"versions": {"18.0": {"odoo": {"path": "/o", "branch": "origin/18.0", "sha": "1a2b3c4d5e6f7"},
                                     "enterprise": {"path": "/e", "branch": "origin/18.0", "sha": None}}},
               "last_fetch": str(NOW - 3 * 3600),
               "last_fetch_results": {"18.0/odoo": "ok", "18.0/enterprise": "fatal: could not read"}}
    assert squash(render(ui.render_sources, sources, now=NOW)) == [
        "18.0 odoo origin/18.0 1a2b3c4 /o", "18.0 enterprise origin/18.0 MISSING /e",
        "last fetch: 3 h ago", "! 18.0/enterprise: fatal: could not read"]
    assert "last fetch: never" in render(ui.render_sources, {**sources, "last_fetch": None}, now=NOW)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_ui.py -q`
Expected: FAIL: the 2 new tests fail with `AttributeError: module 'odoo_ci.ui' has no attribute 'render_explain'` (or `render_baseline`); 14 pass.

- [ ] **Step 3: Implement.** Append to `src/odoo_ci/ui.py`:

```python
USES = re.compile(r"^uses (\S+?)(?:, changed in |; high-impact change: )(.*)$")
CHECK_KINDS = (("checks every settings model", "settings"), ("checks every model", "models"),
               ("checks every view", "views"))
ROW = 34  # width of the explain group titles


def reason_rule(reason: str) -> str:
    """The selector rule behind a reason text (see selector.py)."""
    if reason.startswith("changed in this branch"):
        return "changed"
    if reason.startswith("client module depending"):
        return "dependent"
    if reason.startswith("newly in scope"):
        return "newly"
    if reason.startswith("checks every"):
        return "checks"
    if reason.startswith("browser test"):
        return "browser"
    if "high-impact change" in reason:
        return "impact"
    if reason.startswith("uses "):
        return "model"
    return "other"


def _check_kind(reason: str) -> str:
    return next((kind for prefix, kind in CHECK_KINDS if reason.startswith(prefix)), "standard")


def _explain_groups(con: Console, sel: dict) -> None:
    groups: dict[str, list[tuple[str, str]]] = {}
    for spec in sel["specs"]:
        reason = (sel["reasons"].get(spec) or [""])[0]
        groups.setdefault(reason_rule(reason), []).append((spec, reason))

    def row(title: str, value: str) -> None:
        con.print(f"  {title:<{ROW}}{value}")

    for rule, title in (("changed", "changed modules, run whole"),
                        ("dependent", "client modules depending on them"),
                        ("newly", "newly in scope, run whole")):
        if groups.get(rule):
            row(title, ", ".join(spec.lstrip("/") for spec, _ in groups[rule]))
    for rule, title in (("model", "classes using a changed model"), ("impact", "high-impact changes")):
        items = groups.get(rule)
        if not items:
            continue
        row(title, str(len(items)))
        per_model: dict[str, list[str]] = {}
        for _, reason in items:
            match = USES.match(reason)
            model, why = (match[1], match[2]) if match else ("?", reason)
            per_model.setdefault(model, []).append(why)
        for model, whys in sorted(per_model.items(), key=lambda kv: -len(kv[1])):
            con.print(f"      {model:<28}{len(whys):>4}  ← {whys[0]}")
    if groups.get("checks"):
        row("standard checks", f" {DOT} ".join(f"{spec.split(':')[-1]} ({_check_kind(reason)})"
                                               for spec, reason in groups["checks"]))
    if groups.get("browser"):
        row("browser tests (assets changed)", str(len(groups["browser"])))
    if groups.get("other"):
        row("other", str(len(groups["other"])))


def render_explain(con: Console, data: dict, *, show_all: bool) -> None:
    sel, rid = data["selection"], data["run_id"]
    if not sel:
        con.print(f"run {rid} is a {data['mode']} run: no selection; it ran {data['tags_spec'] or 'nothing yet'}")
        return
    con.print(Text(f"run {rid} {DOT} {data['mode']} {DOT} {sel['selected_classes']} of "
                   f"{sel['total_classes']} test classes ({sel['coverage']:.0%})", style="bold"))
    if show_all:
        for spec in sel["specs"]:
            con.print(f"  {spec}")
            for reason in sel["reasons"].get(spec, []):
                con.print(f"      ← {reason}")
    else:
        _explain_groups(con, sel)
    additive = sel.get("additive") or {}
    if additive:
        con.print("  not selected: only your code uses them")
        for model, reasons in additive.items():
            con.print(f"      {model}")
            for reason in reasons:
                con.print(f"          ← {reason}")
    if not show_all:
        con.print(f"  every class with its reasons: odoo-ci explain {rid} --all")


def render_baseline(con: Console, data: dict, *, now: float) -> None:
    con.print(Text(f"{data['project']}: base {data['base_ref']} @ {short(data['base_sha'])}", style="bold"))
    baseline, pending = data.get("baseline"), data.get("pending")
    if baseline:
        counts = baseline.get("counts") or {}
        failing = counts.get("fail", 0) + counts.get("error", 0)
        line = f"  baseline: run {baseline['id']} {baseline['status']}, {failing} failing tests"
        if baseline.get("finished_at"):
            line += f" {DOT} finished {ago(baseline['finished_at'], now)}"
            took = run_seconds(baseline, now)
            if took is not None:
                line += f" {DOT} took {duration(took)}"
        con.print(line)
    else:
        con.print(f"  baseline: none for the current sources yet {DOT} it runs in the background after "
                  f"your next run, or now: odoo-ci baseline run")
    if pending:
        detail = queue_text(pending.get("queue")) if pending["status"] == "queued" else progress_text(pending)
        line = f"  pending: run {pending['id']} {pending['status']}"
        if detail and detail != pending["status"]:
            line += f" {DOT} {detail}"
        con.print(line)


def render_sources(con: Console, data: dict, *, now: float) -> None:
    for version, repos in data["versions"].items():
        for name, info in repos.items():
            sha = short(info["sha"]) if info.get("sha") else "MISSING"
            con.print(f"{version:<6} {name:<14} {info['branch']:<14} {sha:<8} {info['path']}")
    last = data.get("last_fetch")
    con.print(f"last fetch: {ago(float(last), now) if last else 'never'}")
    for key, result in (data.get("last_fetch_results") or {}).items():
        if result != "ok":
            con.print(Text(f"  {WARN} {key}: {first_line(str(result))}", style="yellow"))
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_ui.py -q`
Expected: 16 passed.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/ui.py tests/test_ui.py
git commit -m "ui: explain grouped by rule; baseline and sources views in human units

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Daemon: queue position on queued runs, start time on /health

**Files:**
- Modify: `src/odoo_ci/store.py` (`_with_counts`, new `queue_info`)
- Modify: `src/odoo_ci/daemon/app.py` (`health`)
- Modify: `docs/cli-json.md`
- Test: `tests/test_store.py`, `tests/test_daemon.py`, `tests/test_docs.py`

**Interfaces:**
- Produces: `Store.queue_info(run_id: int) -> dict | None`; every run dict from `get_run`/`list_runs` has `queue`: `None` unless queued, else `{"ahead": int, "running": int | None}`. `GET /health` returns `{"ok", "version", "pid", "started_at": float}`.
- Ordering rule (same as `Store.next_queued`): interactive runs before background ones (`BACKGROUND_MODES`), then by id.

- [ ] **Step 1: Write the failing tests.** Append to `tests/test_store.py`:

```python
def test_queued_runs_know_how_many_start_before_them(store, tmp_path):
    root = tmp_path / "repo"
    _, background = new_run(store, root, mode="baseline")
    _, running = new_run(store, root)
    store.update_run(running, status="running")
    _, first = new_run(store, root)
    _, second = new_run(store, root, mode="fast")

    assert store.get_run(first)["queue"] == {"ahead": 0, "running": running}
    assert store.get_run(second)["queue"] == {"ahead": 1, "running": running}
    assert store.get_run(background)["queue"] == {"ahead": 2, "running": running}  # waits for interactive runs
    assert store.get_run(running)["queue"] is None
    assert [r["queue"] for r in store.list_runs(root, 2)] == [{"ahead": 1, "running": running},
                                                              {"ahead": 0, "running": running}]
```

Append to `tests/test_daemon.py`:

```python
def test_health_reports_when_the_daemon_started(api):
    health = api.http.get("/health").json()
    assert 0 < health["started_at"] <= time.time()
```

Append to `tests/test_docs.py`:

```python
def test_contract_documents_the_queue():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    assert '"queue"' in contract and '"ahead"' in contract
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_store.py tests/test_daemon.py tests/test_docs.py -q`
Expected: FAIL: 3 tests: `KeyError: 'queue'`, `KeyError: 'started_at'`, and the contract assertion.

- [ ] **Step 3: Implement.**

In `src/odoo_ci/store.py`, at the end of `_with_counts` (before `return run`), add:

```python
        run["queue"] = self.queue_info(run["id"]) if run["status"] == "queued" else None
```

and add after `next_queued`:

```python
    def queue_info(self, run_id: int) -> dict | None:
        """For a queued run: how many queued runs start before it (same order as next_queued),
        and the run in progress."""
        rows = self._query("SELECT id, mode FROM runs WHERE status = 'queued'")
        me = next((r for r in rows if r["id"] == run_id), None)
        if me is None:
            return None

        def order(r: dict) -> tuple[bool, int]:
            return r["mode"] in BACKGROUND_MODES, r["id"]

        running = self._query("SELECT id FROM runs WHERE status = 'running' ORDER BY id LIMIT 1")
        return {"ahead": sum(1 for r in rows if order(r) < order(me)),
                "running": running[0]["id"] if running else None}
```

In `src/odoo_ci/daemon/app.py`, inside `create_app`, add `started_at = time.time()` right after `app = FastAPI(...)`, and change `health` to:

```python
    @app.get("/health")
    def health():
        return {"ok": True, "version": __version__, "pid": os.getpid(), "started_at": started_at}
```

In `docs/cli-json.md`, in the Run example, change the line `"error": null, "created_at": …` to start with `"queue": null, ` (so it reads `"queue": null, "error": null, "created_at": 1790000000.0, …`), and add after the `selection` bullet:

```markdown
- `queue`: `null` unless the run is `queued`; then `{"ahead": N, "running": <run id> | null}`: how many
  queued runs start before it (interactive runs before background baselines, then oldest first) and
  the run in progress.
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_store.py tests/test_daemon.py tests/test_docs.py -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/store.py src/odoo_ci/daemon/app.py docs/cli-json.md tests/test_store.py tests/test_daemon.py tests/test_docs.py
git commit -m "Daemon: queue position on queued runs, start time on /health

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: `follow.py`: follow a run until it ends and its failures are labelled

**Files:**
- Create: `src/odoo_ci/follow.py`
- Test: `tests/test_follow.py`

**Interfaces:**
- Consumes: `ui.run_header`, `ui.selection_line`, `ui.failure_line`, `ui.progress_text`, `ui.labelling_text`, `ui.duration`, `ui.clock`, `ui.DOT` (Tasks 1–2); daemon `GET /runs/{id}`, `GET /runs/{id}/results?status=fail,error`, `GET /runs?repo=&limit=` through any object with `call(method, path, **kwargs) -> dict` (the `DaemonClient`).
- Produces (`odoo_ci.follow`): `class Detached(Exception)` with `.run_id`; `LABEL_WAIT = 900.0`; `follow(client, run_id: int, con, *, poll: float = 2.0, clock=time.time, sleep=time.sleep, label_wait: float = LABEL_WAIT) -> dict` (the last run state). Raises `Detached` on Ctrl-C while the run is not finished; Ctrl-C while only waiting for labels returns the run.
- Output: the header once; the selection line once it exists; each fail/error result once, as it arrives; the progress line (redrawn in place with a spinner and elapsed time in a terminal; printed as `· <text>` when it changes otherwise); after the run, `checking N failures on the base branch …` while `labels` has `unlabelled` (status passed/failed only).

- [ ] **Step 1: Write the failing tests.** Create `tests/test_follow.py`:

```python
import io

import pytest

from odoo_ci import follow, ui

NOW = 1_790_000_400.0


def state(**kw):
    base = {"id": 42, "mode": "fast", "status": "running", "phase": None, "project_name": "psae-acme",
            "project_root": "/repo", "version": "18.0", "base_sha": None, "dirty": None, "counts": {},
            "labels": {}, "warnings": [], "error": None, "queue": None, "selection": None,
            "created_at": NOW - 60, "started_at": NOW - 30, "finished_at": None}
    base.update(kw)
    return base


FAIL = {"id": 345, "run_id": 42, "test_id": "t", "module": "psae_x", "klass": "TestFoo",
        "method": "test_bar", "status": "fail", "duration": 1.0, "message": "AssertionError: 1 != 2",
        "label": None}


class ScriptedClient:
    """GET /runs/42 answers the next scripted state (an exception is raised); a state's
    `_failures` becomes what GET /runs/42/results answers from then on."""

    def __init__(self, states, runs=()):
        self.states, self.runs, self.calls, self.failures = list(states), list(runs), 0, []

    def call(self, method, path, **kwargs):
        if path == "/runs/42":
            item = self.states[min(self.calls, len(self.states) - 1)]
            self.calls += 1
            if isinstance(item, BaseException):
                raise item
            item = dict(item)
            self.failures = item.pop("_failures", self.failures)
            return item
        if path == "/runs/42/results":
            return {"results": self.failures}
        if path == "/runs":
            return {"runs": self.runs}
        raise AssertionError(f"unexpected call {method} {path}")


def go(client, **kw):
    buf = io.StringIO()
    run = follow.follow(client, 42, ui.make_console(buf, plain=True, width=200), sleep=lambda s: None,
                        clock=lambda: NOW, **kw)
    return run, [" ".join(line.split()) for line in buf.getvalue().splitlines()]


def test_follow_shows_waiting_progress_failures_then_labels():
    states = [
        state(status="queued", queue={"ahead": 1, "running": 41}, started_at=None),
        state(phase="template"),
        state(phase="tests", counts={"pass": 3}, _failures=[FAIL],
              selection={"selected_classes": 2, "total_classes": 699, "coverage": 0.003}),
        state(status="failed", counts={"pass": 3, "fail": 1}, labels={"unlabelled": 1}, finished_at=NOW),
        state(status="failed", counts={"pass": 3, "fail": 1}, labels={"new": 1}, finished_at=NOW),
    ]
    runs = [{"id": 40, "mode": "fast", "status": "passed", "started_at": 100.0, "finished_at": 472.0,
             "args": {}},
            {"id": 43, "mode": "basecheck", "status": "running", "args": {"from_run": 42}}]
    final, lines = go(ScriptedClient(states, runs))
    assert final["labels"] == {"new": 1}
    assert lines == [
        "run 42 · fast · psae-acme 18.0",
        "· queued · 1 run ahead (run 41 running) · last fast run here took 6m12s",
        "· building the template database (first run on these sources: 10–30 min)",
        "selected 2 of 699 test classes (0%) · why: odoo-ci explain 42",
        "✗ 345 psae_x:TestFoo.test_bar AssertionError: 1 != 2",
        "· tests · 3 passed",
        "· checking 1 failure on the base branch (run 43 running) · Ctrl-C to skip",
    ]


def test_ctrl_c_while_running_detaches():
    client = ScriptedClient([state(phase="tests"), KeyboardInterrupt()])
    with pytest.raises(follow.Detached) as caught:
        go(client)
    assert caught.value.run_id == 42


def test_ctrl_c_while_waiting_for_labels_returns_the_run():
    client = ScriptedClient([state(status="failed", labels={"unlabelled": 1}), KeyboardInterrupt()])
    final, _ = go(client)
    assert final["status"] == "failed" and final["labels"] == {"unlabelled": 1}


def test_errored_runs_and_label_timeouts_do_not_wait():
    errored = ScriptedClient([state(status="error", error="boom", labels={"unlabelled": 1})])
    assert go(errored)[0]["status"] == "error" and errored.calls == 1
    late = ScriptedClient([state(status="failed", labels={"unlabelled": 1})])
    assert go(late, label_wait=0)[0]["labels"] == {"unlabelled": 1} and late.calls == 1
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_follow.py -q`
Expected: FAIL at collection: `ImportError: cannot import name 'follow' from 'odoo_ci'`.

- [ ] **Step 3: Implement.** Create `src/odoo_ci/follow.py`:

```python
"""Follow a run until it ends: a progress line, failures as they arrive, then the labels.

Used by `odoo-ci run` (in a terminal) and `odoo-ci watch`. Talks to the daemon only through
`client.call`; prints through a rich console (live, redrawn line in a terminal; one line per
change otherwise).
"""
from __future__ import annotations

import time

from rich.live import Live
from rich.spinner import Spinner
from rich.text import Text

from . import ui

TERMINAL = ("passed", "failed", "error", "cancelled", "aborted")
LABEL_WAIT = 900.0  # seconds to keep following for labels after the run ends (Ctrl-C skips)


class Detached(Exception):
    """Ctrl-C while the run is still going: the run continues without us."""

    def __init__(self, run_id: int):
        super().__init__(f"detached from run {run_id}")
        self.run_id = run_id


class _Line:
    """The progress line: redrawn in place in a terminal, printed when it changes otherwise."""

    def __init__(self, con, live: Live | None):
        self.con, self.live, self.last = con, live, None

    def show(self, text: str, elapsed: float | None) -> None:
        if self.live is not None:
            tail = f"  {ui.clock(elapsed)}" if elapsed is not None else ""
            self.live.update(Spinner("dots", text=Text(f"{text}{tail}")), refresh=True)
        elif text != self.last:
            self.con.print(f"{ui.DOT} {text}")
        self.last = text


def _runs(client, run: dict) -> list[dict]:
    if not run.get("project_root"):
        return []
    return client.call("GET", "/runs", params={"repo": run["project_root"], "limit": 20})["runs"]


def _last_duration_hint(client, run: dict) -> str | None:
    for other in _runs(client, run):
        if (other["id"] != run["id"] and other["mode"] == run["mode"]
                and other["status"] in ("passed", "failed")
                and other.get("started_at") and other.get("finished_at")):
            took = ui.duration(other["finished_at"] - other["started_at"])
            return f"last {run['mode']} run here took {took}"
    return None


def _checking_run(client, run: dict) -> dict | None:
    """The base-branch run that will label this run's failures, if one is queued or running."""
    for other in _runs(client, run):
        if other["status"] in ("queued", "running") and (
                other["mode"] == "baseline"
                or (other["mode"] == "basecheck" and (other.get("args") or {}).get("from_run") == run["id"])):
            return other
    return None


def _new_failures(client, run_id: int, seen: set[int]) -> list[dict]:
    results = client.call("GET", f"/runs/{run_id}/results", params={"status": "fail,error"})["results"]
    fresh = [r for r in results if r["id"] not in seen]
    seen.update(r["id"] for r in fresh)
    return fresh


def follow(client, run_id: int, con, *, poll: float = 2.0, clock=time.time, sleep=time.sleep,
           label_wait: float = LABEL_WAIT) -> dict:
    """Follow `run_id` until it ends and its failures are labelled (or `label_wait` passes).
    Returns the last run state. Raises Detached on Ctrl-C while the run is still going."""
    live = Live(console=con, transient=True, refresh_per_second=8) if con.is_terminal else None
    line = _Line(con, live)
    run: dict | None = None
    seen: set[int] = set()
    try:
        if live is not None:
            live.start()
        run = client.call("GET", f"/runs/{run_id}")
        con.print(Text(ui.run_header(run), style="bold"))
        hint = _last_duration_hint(client, run)
        selection_shown = False
        while True:
            if not selection_shown and run.get("selection"):
                con.print(ui.selection_line(run))
                selection_shown = True
            for result in _new_failures(client, run_id, seen):
                con.print(ui.failure_line(result))
            if run["status"] in TERMINAL:
                break
            started = run.get("started_at") or run.get("created_at") or clock()
            line.show(ui.progress_text(run, hint=hint), clock() - started)
            sleep(poll)
            run = client.call("GET", f"/runs/{run_id}")
        deadline = clock() + label_wait
        while (run["status"] in ("passed", "failed") and (run.get("labels") or {}).get("unlabelled")
               and clock() < deadline):
            line.show(ui.labelling_text(run, _checking_run(client, run)), None)
            sleep(poll)
            run = client.call("GET", f"/runs/{run_id}")
        return run
    except KeyboardInterrupt:
        if run is not None and run["status"] in TERMINAL:
            return run  # Ctrl-C while waiting for labels: stop waiting, show what we have
        raise Detached(run_id) from None
    finally:
        if live is not None:
            live.stop()
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_follow.py -q`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/follow.py tests/test_follow.py
git commit -m "follow: live progress, failures as they arrive, label wait, Ctrl-C detaches

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: CLI: views wired, `run` follows in a terminal, `watch`, `--detach`, `--all`

**Files:**
- Modify: `src/odoo_ci/cli.py`
- Modify: `README.md` (the "Use" block)
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `ui.make_console`, `ui.interactive`, `ui.render_run`, `ui.render_runs`, `ui.render_results`, `ui.render_failures`, `ui.render_failure`, `ui.render_explain`, `ui.render_baseline`, `ui.render_sources`, `ui.DOT` (Tasks 1–4); `follow.follow`, `follow.Detached` (Task 6).
- Produces (CLI): `odoo-ci watch RUN_ID`; `run --detach`; `rerun-failed --detach`; `failures --all`; `explain --all`. In a terminal without `--json`, `run` and `rerun-failed` follow the run and exit like `--wait` (0 passed, 1 failed, 2 error/cancelled/aborted); Ctrl-C detaches with exit 130. `--wait` in a terminal without `--json` also follows (it ignores `--timeout`). Everything with `--json`, or not in a terminal, behaves as before.
- Helpers in `cli.py`: `_console()`, `_show_run(client, run)`, `_follow_and_report(client, run_id)` (never returns: raises `typer.Exit`), `_wait_and_report(client, run_id, timeout, as_json)`.

- [ ] **Step 1: Write the failing tests.** In `tests/test_cli.py`:

Add `from types import SimpleNamespace` and `from odoo_ci.follow import Detached` to the imports, and give `FakeClient.call` a default for result listings (unknown `GET …/results` answer an empty list), plus `healthy`:

```python
    def call(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        response = self.responses.get((method, path))
        if isinstance(response, Exception):
            raise response
        if response is None and method == "GET" and path.endswith("/results"):
            return {"results": []}
        return response

    def healthy(self):
        return True
```

Replace the body of `test_failures_can_be_filtered_by_label_and_show_it`'s first assertion line
`assert result.exit_code == 0 and "  new  " in result.stdout` with
`assert result.exit_code == 0 and "yours (new) 1" in result.stdout`.

Replace `test_run_summary_splits_failures_by_label` with:

```python
def test_status_shows_the_run_summary_with_its_failures(fake):
    fake.responses[("GET", "/runs/7")] = run_obj(status="failed", counts={"pass": 3, "fail": 3},
                                                 labels={"new": 1, "baseline": 2})
    fake.responses[("GET", "/runs/7/results")] = {"results": [
        {"id": 5, "run_id": 7, "test_id": "x", "module": "m", "klass": "C", "method": "test_x",
         "status": "fail", "duration": 1.0, "message": "boom", "label": "new"}]}
    result = runner.invoke(cli.app, ["status", "7"])
    assert result.exit_code == 0, result.output
    assert "yours (new) 1" in result.output and "m:C.test_x" in result.output
    assert "not yours (baseline: also failing on the base branch) 2" in result.output
    assert "next: odoo-ci failure 5, fix, then odoo-ci rerun-failed 7" in result.output
    assert fake.calls[-1][2]["params"] == {"status": "fail,error"}
```

In `test_explain_prints_each_spec_with_its_reasons`, replace the two human-output assertions
(`"2/40 test classes (5%)"` and `"/sale:TestSale" in result.output and "uses sale.order"`) with:

```python
    assert "2 of 40 test classes (5%)" in result.output
    assert "sale.order" in result.output and "psae_a/models/sale.py: class SaleOrder" in result.output
    every = runner.invoke(cli.app, ["explain", "7", "--all"])
    assert "/sale:TestSale" in every.output and "uses sale.order" in every.output
```

Append:

```python
def test_run_in_a_pipe_queues_and_returns(fake, tmp_path):
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path)])
    assert result.exit_code == 0
    assert "run 7 queued · follow it: odoo-ci watch 7" in result.output


@pytest.fixture
def terminal(monkeypatch):
    """stdout is a terminal; `follow` is replaced: it records the run id and returns `final`."""
    monkeypatch.setattr(cli.ui, "interactive", lambda: True)
    state = SimpleNamespace(followed=[], final=run_obj(status="failed", counts={"fail": 1},
                                                       labels={"baseline": 1}))

    def fake_follow(client, run_id, con):
        state.followed.append(run_id)
        if isinstance(state.final, Exception):
            raise state.final
        return state.final

    monkeypatch.setattr(cli, "follow", fake_follow)
    return state


@pytest.mark.parametrize("status,code", [("passed", 0), ("failed", 1), ("error", 2)])
def test_run_follows_the_run_in_a_terminal(fake, terminal, tmp_path, status, code):
    terminal.final = run_obj(status=status)
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path)])
    assert terminal.followed == [7] and result.exit_code == code, result.output
    assert f"run 7 {status}" in result.output


def test_detach_returns_at_once_and_ctrl_c_says_how_to_come_back(fake, terminal, tmp_path):
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path), "--detach"])
    assert terminal.followed == [] and result.exit_code == 0 and "odoo-ci watch 7" in result.output
    terminal.final = Detached(7)
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path)])
    assert result.exit_code == 130
    assert "detached: run 7 keeps going" in result.output and "odoo-ci cancel 7" in result.output


def test_json_never_follows(fake, terminal, tmp_path):
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path), "--json"])
    assert terminal.followed == [] and json.loads(result.stdout) == {"run_id": 7}


def test_watch_follows_any_run(fake, terminal):
    result = runner.invoke(cli.app, ["watch", "7"])
    assert terminal.followed == [7] and result.exit_code == 1
    assert "nothing of yours failed" in result.output


def test_status_lists_this_repos_runs_as_a_table(fake, tmp_path):
    fake.responses[("GET", "/runs")] = {"runs": [run_obj(id=8, status="running", phase="tests"), run_obj()]}
    result = runner.invoke(cli.app, ["status", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "psae-acme (18.0)" in result.output and "tests · 3 passed" in result.output


def test_failures_all_lists_baseline_failures_one_by_one(fake):
    fake.responses[("GET", "/runs/8/results")] = {"results": [
        {"id": 1, "status": "fail", "module": "m", "klass": "C", "method": "test_x", "test_id": "x",
         "duration": 1.0, "message": "boom", "label": "baseline"}]}
    collapsed = runner.invoke(cli.app, ["failures", "8"])
    assert "m:C.test_x" not in collapsed.output and "--label baseline" in collapsed.output
    assert "m:C.test_x" in runner.invoke(cli.app, ["failures", "8", "--all"]).output
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_cli.py -q`
Expected: FAIL: the new and changed tests fail (`watch` and `--detach`/`--all` are unknown: exit 2 "No such command/option"; `status 7` prints the old summary; `cli.follow` does not exist so the `terminal` fixture raises `AttributeError`). The untouched tests pass.

- [ ] **Step 3: Implement** in `src/odoo_ci/cli.py`.

Imports: add `import time` and replace nothing else; add after `from .errors import OdooCiError`:

```python
from . import ui
from .follow import Detached, follow
```

Delete the old human helpers `_first_line`, `_print_run`, `_print_runs`, `_name`, `_print_results`, `_print_failure` and the old `_wait_and_report`, and add in their place:

```python
def _console():
    return ui.make_console()


def _show_run(client: DaemonClient, run: dict) -> None:
    """The run summary, with its failures when it has some."""
    counts = run.get("counts") or {}
    failures: list[dict] = []
    if counts.get("fail") or counts.get("error"):
        failures = _call(client, "GET", f"/runs/{run['id']}/results",
                         params={"status": "fail,error"})["results"]
    ui.render_run(_console(), run, failures, now=time.time())


def _follow_and_report(client: DaemonClient, run_id: int) -> None:
    """Follow a run live, then show its summary; exits with the run's exit code."""
    con = _console()
    try:
        run = follow(client, run_id, con)
    except Detached:
        con.print(f"detached: run {run_id} keeps going {ui.DOT} follow it: odoo-ci watch {run_id} "
                  f"{ui.DOT} stop it: odoo-ci cancel {run_id}")
        raise typer.Exit(130)
    except OdooCiError as e:
        _fail(str(e))
    con.print()
    _show_run(client, run)
    raise typer.Exit(EXIT_BY_STATUS.get(run["status"], 2))


def _wait_and_report(client: DaemonClient, run_id: int, timeout: int, as_json: bool) -> None:
    if not as_json and ui.interactive():
        _follow_and_report(client, run_id)

    def progress(run: dict) -> None:
        phase = f" / {run['phase']}" if run.get("phase") else ""
        typer.echo(f"run {run_id}: {run['status']}{phase}", err=True)

    try:
        run = client.wait(run_id, timeout, None if as_json else progress)
    except WaitTimeout as e:
        _emit(e.run, as_json, lambda r: _show_run(client, r))
        raise typer.Exit(3)
    except OdooCiError as e:
        _fail(str(e))
    _emit(run, as_json, lambda r: _show_run(client, r))
    raise typer.Exit(EXIT_BY_STATUS.get(run["status"], 2))
```

In `run`: add the option after `wait`:

```python
    detach: bool = typer.Option(False, "--detach", help="Return at once instead of following the run."),
```

and replace its last lines (from `run_id = _call(client, "POST", "/runs", json=body)["run_id"]` to the end) with:

```python
    run_id = _call(client, "POST", "/runs", json=body)["run_id"]
    if wait:
        _wait_and_report(client, run_id, timeout, as_json)
    if not as_json and not detach and ui.interactive():
        _follow_and_report(client, run_id)
    _emit({"run_id": run_id}, as_json,
          lambda d: _console().print(f"run {run_id} queued {ui.DOT} follow it: odoo-ci watch {run_id}"))
```

Add the `watch` command after `run`:

```python
@app.command()
def watch(run_id: int = typer.Argument(..., help="The run to follow.")):
    """Follow a run live until it ends, then show its summary (Ctrl-C detaches; the run goes on)."""
    _follow_and_report(_get_client(), run_id)
```

Replace the bodies of these commands (signatures unchanged unless shown):

```python
    # status
    client = _get_client()
    if run_id is not None:
        _emit(_call(client, "GET", f"/runs/{run_id}"), as_json, lambda r: _show_run(client, r))
        return
    _emit(_call(client, "GET", "/runs", params={"repo": str(repo.resolve()), "limit": limit}),
          as_json, lambda d: ui.render_runs(_console(), d["runs"], now=time.time()))
```

```python
    # results
    params = {"status": status_filter} if status_filter else {}
    _emit(_call(_get_client(), "GET", f"/runs/{run_id}/results", params=params), as_json,
          lambda d: ui.render_results(_console(), d["results"]))
```

`failures` gets a new option and body:

```python
@app.command()
def failures(
    run_id: int,
    label: Optional[str] = typer.Option(None, "--label", help="new, baseline or unlabelled."),
    show_all: bool = typer.Option(False, "--all", help="Also list the baseline failures one by one."),
    as_json: bool = _json_option(),
):
    """List the failed and errored results of a run: yours first, not-yours collapsed."""
    params = {"status": "fail,error"}
    if label is not None:
        if label not in LABELS:
            _fail("--label must be new, baseline or unlabelled")
        params["label"] = label
    _emit(_call(_get_client(), "GET", f"/runs/{run_id}/results", params=params), as_json,
          lambda d: ui.render_failures(_console(), d["results"], run_id=run_id,
                                       show_baseline=show_all or label == "baseline"))
```

```python
    # failure
    client = _get_client()

    def human(r: dict) -> None:
        run = _call(client, "GET", f"/runs/{r['run_id']}") or {}
        ui.render_failure(_console(), r, root=run.get("project_root"))

    _emit(_call(client, "GET", f"/results/{result_id}"), as_json, human)
```

`explain` gets `show_all` and its `human` becomes one call:

```python
@app.command()
def explain(run_id: int,
            show_all: bool = typer.Option(False, "--all", help="Every selected class with its reasons."),
            as_json: bool = _json_option()):
    """Why each test of a fast run was selected, grouped by rule."""
    run = _call(_get_client(), "GET", f"/runs/{run_id}")
    data = {"run_id": run_id, "mode": run["mode"], "tags_spec": run.get("tags_spec"),
            "selection": run.get("selection")}
    _emit(data, as_json, lambda d: ui.render_explain(_console(), d, show_all=show_all))
```

`baseline status`: replace its `human` with `lambda d: ui.render_baseline(_console(), d, now=time.time())`. `sources status`: replace its `human` with `lambda d: ui.render_sources(_console(), d, now=time.time())`.

`rerun-failed`: add `detach: bool = typer.Option(False, "--detach", help="Return at once instead of following the run."),` after `wait`, and replace its last three lines with:

```python
    if wait:
        _wait_and_report(client, new_id, timeout, as_json)
    if not as_json and not detach and ui.interactive():
        _follow_and_report(client, new_id)
    _emit({"run_id": new_id}, as_json,
          lambda d: _console().print(f"run {new_id} queued {ui.DOT} follow it: odoo-ci watch {new_id}"))
```

`baseline run`: replace its final `_emit` with
`_emit({"run_id": run_id}, as_json, lambda d: _console().print(f"baseline run {run_id} queued {ui.DOT} follow it: odoo-ci watch {run_id}"))`.

In `README.md`, replace the "Use" code block's first two lines with:

```bash
cd ~/Dev/custom/psae-acme
odoo-ci run                      # fast: only the tests your change can affect, followed live (Ctrl-C detaches)
odoo-ci watch 12                 # follow a run again; odoo-ci status shows this repo's runs
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_cli.py tests/test_docs.py -q`
Expected: all pass.

Run: `uv run pytest -q`
Expected: all pass (no other test reads the human output).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/cli.py tests/test_cli.py README.md
git commit -m "CLI: run follows live in a terminal, watch, --detach, --all; every view rendered by ui

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: Errors that say what to do; stale daemon warning

**Files:**
- Modify: `src/odoo_ci/errors.py`, `src/odoo_ci/daemon/app.py` (`user_error`), `src/odoo_ci/client.py`, `src/odoo_ci/config.py` (`load_config`), `src/odoo_ci/project.py` (`resolve_project`), `src/odoo_ci/gitutil.py` (`repo_root`), `src/odoo_ci/cli.py` (`_fail`, `_get_client`, `_call`, `_follow_and_report`, `_wait_and_report`, `run`)
- Modify: `docs/cli-json.md` (the errors sentence)
- Test: `tests/test_cli.py`, `tests/test_daemon.py`, `tests/test_config.py`

**Interfaces:**
- Consumes: `/health` `started_at` (Task 5).
- Produces: `OdooCiError(message: str = "", hint: str | None = None)` with `.hint`; the daemon's 400 body `{"detail": str, "hint": str}` (`hint` only when set); `DaemonError` carries the hint; `odoo_ci.client.code_mtime() -> float`; `DaemonClient.stale_daemon() -> bool`; `cli._fail(message: str, code: int = 2, hint: str | None = None)` prints `odoo-ci: <message>` then `  fix: <hint>` on stderr.

- [ ] **Step 1: Write the failing tests.**

Append to `tests/test_cli.py` (and add `def stale_daemon(self): return False` to `FakeClient`):

```python
def test_errors_say_what_to_do(fake):
    fake.responses[("POST", "/runs")] = DaemonError("Odoo 15.0 is not configured",
                                                    hint='add [versions."15.0"] to your config')
    result = runner.invoke(cli.app, ["run"])
    assert result.exit_code == 2
    assert "odoo-ci: Odoo 15.0 is not configured" in result.output
    assert '  fix: add [versions."15.0"] to your config' in result.output


def test_failed_without_history_says_how_to_start(fake, tmp_path):
    fake.responses[("GET", "/runs")] = {"runs": []}
    result = runner.invoke(cli.app, ["run", "--failed", "--repo", str(tmp_path)])
    assert result.exit_code == 2 and "fix: start one with `odoo-ci run`" in result.output


def test_a_daemon_older_than_the_code_is_reported(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(fake, "stale_daemon", lambda: True, raising=False)
    result = runner.invoke(cli.app, ["run", "--repo", str(tmp_path), "--json"])
    assert result.exit_code == 0
    assert "the daemon runs older odoo-ci code" in result.output and "odoo-ci daemon stop" in result.output
```

Append to `tests/test_daemon.py`:

```python
def test_daemon_errors_carry_a_hint(api):
    with pytest.raises(DaemonError, match="not inside a git repository") as caught:
        api.client.call("POST", "/runs", json={"repo": "/", "mode": "full"})
    assert "--repo" in caught.value.hint


def test_a_daemon_started_before_the_code_changed_is_stale(api, monkeypatch):
    from odoo_ci import client as client_mod
    started = api.http.get("/health").json()["started_at"]
    monkeypatch.setattr(client_mod, "code_mtime", lambda: started - 1)
    assert not api.client.stale_daemon()
    monkeypatch.setattr(client_mod, "code_mtime", lambda: started + 1)
    assert api.client.stale_daemon()
```

In `tests/test_config.py`, replace `test_missing_config_tells_how_to_create_it` with (the message no
longer contains the command; the hint does):

```python
def test_missing_config_tells_how_to_create_it(tmp_path):
    with pytest.raises(ConfigError, match="no config at") as caught:
        load_config(tmp_path / "missing.toml")
    assert "odoo-ci config init" in caught.value.hint
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_cli.py tests/test_daemon.py tests/test_config.py -q`
Expected: FAIL: 6 tests: `TypeError: DaemonError.__init__() got an unexpected keyword argument 'hint'` (or `OdooCiError`), `AttributeError: 'DaemonClient' object has no attribute 'stale_daemon'`, `AttributeError: ... 'hint'`, and the missing "fix:" / stale-daemon lines.

- [ ] **Step 3: Implement.**

`src/odoo_ci/errors.py`: replace the `OdooCiError` class with:

```python
class OdooCiError(Exception):
    """Base class for expected, user-facing errors. `hint`: what the user can do about it."""

    def __init__(self, message: str = "", hint: str | None = None):
        super().__init__(message)
        self.hint = hint
```

`src/odoo_ci/daemon/app.py`, `user_error`:

```python
    @app.exception_handler(OdooCiError)
    async def user_error(_request, exc: OdooCiError):
        content = {"detail": str(exc)}
        if exc.hint:
            content["hint"] = exc.hint
        return JSONResponse(status_code=400, content=content)
```

`src/odoo_ci/client.py`: add `from pathlib import Path` to the imports, and after `class WaitTimeout`:

```python
def code_mtime() -> float:
    """When odoo-ci's own code last changed (installed or edited)."""
    return max(p.stat().st_mtime for p in Path(__file__).parent.rglob("*.py"))
```

In `DaemonClient.ensure_running`, replace the final raise with:

```python
        raise DaemonError("the odoo-ci daemon did not start", hint=f"read its log: {log}")
```

In `DaemonClient.call`, replace the `except httpx.HTTPError` raise and the error branch with:

```python
        except httpx.HTTPError as e:
            raise DaemonError(f"cannot reach the odoo-ci daemon: {e}",
                              hint=f"check it with `odoo-ci daemon status`; its log: "
                                   f"{self.cfg.data_dir / 'daemon.log'}") from e
        if response.status_code >= 400:
            try:
                body = response.json()
                detail, hint = body.get("detail"), body.get("hint")
            except ValueError:
                detail, hint = response.text, None
            raise DaemonError(str(detail), hint=hint)
```

and add a method to `DaemonClient`:

```python
    def stale_daemon(self) -> bool:
        """Whether a running daemon started before odoo-ci's code last changed (it runs old code)."""
        try:
            started = self.http.get("/health").json().get("started_at")
        except (httpx.HTTPError, ValueError):
            return False
        return started is not None and code_mtime() > started
```

`src/odoo_ci/config.py`, in `load_config`:

```python
    if not path.exists():
        raise ConfigError(f"no config at {path}", hint="create it with `odoo-ci config init`")
```

`src/odoo_ci/project.py`, in `resolve_project`, keep the hint when re-raising a git error:

```python
    except GitError as e:
        raise ProjectError(str(e), hint=e.hint) from e
```

and:

```python
    if version not in cfg.versions:
        raise ProjectError(f"Odoo {version} is not configured",
                           hint=f'add [versions."{version}"] to your odoo-ci config, or rerun '
                                "`odoo-ci config init`")
```

`src/odoo_ci/gitutil.py`, in `repo_root`:

```python
        raise GitError(f"{path} is not inside a git repository",
                       hint="run odoo-ci inside a client repo, or pass --repo PATH") from e
```

`src/odoo_ci/cli.py`:

```python
def _fail(message: str, code: int = 2, hint: str | None = None):
    typer.echo(f"odoo-ci: {message}", err=True)
    if hint:
        typer.echo(f"  fix: {hint}", err=True)
    raise typer.Exit(code)


def _get_client() -> DaemonClient:
    try:
        client = _client()
    except OdooCiError as e:
        _fail(str(e), hint=e.hint)
    if client.stale_daemon():
        typer.echo("odoo-ci: the daemon runs older odoo-ci code than this command\n"
                   "  fix: odoo-ci daemon stop (the next command starts the new one)", err=True)
    return client


def _call(client: DaemonClient, method: str, path: str, **kwargs) -> dict:
    try:
        return client.call(method, path, **kwargs)
    except OdooCiError as e:
        _fail(str(e), hint=e.hint)
```

In `_follow_and_report` and `_wait_and_report`, change `_fail(str(e))` to `_fail(str(e), hint=e.hint)`. In `run`, change the `--failed` error to:

```python
            _fail("no finished run to take failures from", hint="start one with `odoo-ci run`")
```

In `docs/cli-json.md`, replace the sentence `Errors print` … `and exit 2.` with:

```markdown
Errors print `odoo-ci: <message>` on stderr, followed by `  fix: <what to do>` when odoo-ci knows, and
exit 2.
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest -q`
Expected: all pass (`tests/test_project.py`'s `match="Odoo 18.0 is not configured"` and `tests/test_daemon.py`'s "not inside a git repository" still match the shorter messages).

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/errors.py src/odoo_ci/daemon/app.py src/odoo_ci/client.py src/odoo_ci/config.py src/odoo_ci/project.py src/odoo_ci/gitutil.py src/odoo_ci/cli.py docs/cli-json.md tests/test_cli.py tests/test_daemon.py tests/test_config.py
git commit -m "Errors say what to do (fix: lines); warn when the daemon runs older code

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: `-h` everywhere, examples in every command's help, shell completion

**Files:**
- Modify: `src/odoo_ci/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: the commands as wired in Tasks 7–8 (including `watch`).
- Produces: `cli.HELP = {"help_option_names": ["-h", "--help"]}`; `cli.EXAMPLES: dict[str, list[tuple[str, str]]]` keyed by command path (`"run"`, `"baseline status"`, …); `cli._examples(name: str) -> str`; `cli._complete_run_ids(incomplete: str) -> list[str]`; `cli._complete_labels(incomplete: str) -> list[str]`. Root help ends with the daily loop; `odoo-ci --install-completion` exists.

- [ ] **Step 1: Write the failing tests.** Add `import typer` to the imports at the top of
`tests/test_cli.py`, then append:

```python
def command_paths():
    root = typer.main.get_command(cli.app)
    for name, command in root.commands.items():
        subcommands = getattr(command, "commands", None)
        if subcommands:
            for sub in subcommands:
                yield [name, sub]
        else:
            yield [name]


def test_every_command_has_short_help_and_examples():
    top = runner.invoke(cli.app, ["-h"])
    assert top.exit_code == 0 and "daily loop" in top.output and "--install-completion" in top.output
    for path in command_paths():
        result = runner.invoke(cli.app, [*path, "-h"])
        assert result.exit_code == 0, path
        assert "Examples" in result.output and f"odoo-ci {' '.join(path)}" in result.output, path
        assert set(cli.EXAMPLES) >= {" ".join(path)}


def test_completion_offers_this_repos_run_ids_and_labels(monkeypatch):
    client = FakeClient({("GET", "/runs"): {"runs": [{"id": 42}, {"id": 41}, {"id": 7}]}})
    monkeypatch.setattr(cli, "_client", lambda: client)
    assert cli._complete_run_ids("4") == ["42", "41"]
    monkeypatch.setattr(client, "healthy", lambda: False)
    assert cli._complete_run_ids("") == []
    assert cli._complete_labels("b") == ["baseline"]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_cli.py -q`
Expected: FAIL: `-h` exits 2 ("No such option: -h"); `cli.EXAMPLES` and `cli._complete_run_ids` do not exist.

- [ ] **Step 3: Implement** in `src/odoo_ci/cli.py`. Replace the Typer app definitions at the top with:

```python
HELP = {"help_option_names": ["-h", "--help"]}
EXAMPLES: dict[str, list[tuple[str, str]]] = {
    "run": [("odoo-ci run", "fast: the tests your change can affect, followed live"),
            ("odoo-ci run --full", "everything runbot runs; do this before asking for review"),
            ("odoo-ci run -m psae_x --detach", "one module's tests; return at once")],
    "watch": [("odoo-ci watch 42", "follow run 42 until it ends")],
    "status": [("odoo-ci status", "this repo's latest runs"),
               ("odoo-ci status 42", "one run: verdict, your failures, next step")],
    "results": [("odoo-ci results 42 --status fail,error", "failed and errored results only")],
    "failures": [("odoo-ci failures 42", "yours first; baseline failures counted"),
                 ("odoo-ci failures 42 --label baseline", "the ones also failing on the base branch")],
    "failure": [("odoo-ci failure 345", "message, traceback, log tail, screenshots")],
    "explain": [("odoo-ci explain 42", "why these tests, grouped by rule"),
                ("odoo-ci explain 42 --all", "every class with its reasons")],
    "rerun-failed": [("odoo-ci rerun-failed 42", "only the failures of run 42")],
    "cancel": [("odoo-ci cancel 42", "stop run 42")],
    "baseline status": [("odoo-ci baseline status", "the base-branch run used for the labels")],
    "baseline run": [("odoo-ci baseline run", "queue a full run of the base branch now")],
    "sources status": [("odoo-ci sources status", "tracked Odoo commits and the last fetch")],
    "sources fetch": [("odoo-ci sources fetch", "git fetch the Odoo sources now")],
    "daemon start": [("odoo-ci daemon start", "start it (other commands do it for you)")],
    "daemon stop": [("odoo-ci daemon stop", "stop it, e.g. after upgrading odoo-ci")],
    "daemon status": [("odoo-ci daemon status", "is it running?")],
    "config init": [("odoo-ci config init", "import the version profiles of ~/Dev/odools.toml"),
                    ("odoo-ci config init --from ~/odools.toml", "from another file")],
}
TOP_EPILOG = ("The daily loop: odoo-ci run, then odoo-ci failures N, fix, then odoo-ci rerun-failed N; "
              "odoo-ci run --full before asking for review.\n\n"
              "Agents: add --json to any command (docs/cli-json.md in the odoo-ci repo).")


def _examples(name: str) -> str:
    return "Examples:\n\n" + "\n\n".join(f"{command}   {what}" for command, what in EXAMPLES[name])


app = typer.Typer(no_args_is_help=True, context_settings=HELP, epilog=TOP_EPILOG,
                  help="Local, change-aware runbot for Odoo PS client repos.")
sources_app = typer.Typer(no_args_is_help=True, context_settings=HELP, help="Odoo/enterprise source snapshots.")
daemon_app = typer.Typer(no_args_is_help=True, context_settings=HELP, help="The background daemon.")
config_app = typer.Typer(no_args_is_help=True, context_settings=HELP, help="Configuration.")
app.add_typer(sources_app, name="sources")
app.add_typer(daemon_app, name="daemon")
app.add_typer(config_app, name="config")
baseline_app = typer.Typer(no_args_is_help=True, context_settings=HELP,
                           help="Full runs of the base branch; failures that also fail there are 'baseline'.")
app.add_typer(baseline_app, name="baseline")
```

(`add_completion=False` is gone: Typer's default adds `--install-completion` / `--show-completion`.)

Add, after `LABELS`:

```python
def _complete_run_ids(incomplete: str) -> list[str]:
    """Recent run ids of the repo in the current directory, if the daemon is up (never starts it)."""
    try:
        client = _client()
        if not client.healthy():
            return []
        runs = client.call("GET", "/runs", params={"repo": str(Path.cwd()), "limit": 20},
                           timeout=0.5)["runs"]
    except Exception:  # completion must never print a traceback into the user's shell
        return []
    return [str(r["id"]) for r in runs if str(r["id"]).startswith(incomplete)]


def _complete_labels(incomplete: str) -> list[str]:
    return [label for label in LABELS if label.startswith(incomplete)]


def _run_id_argument(help_text: str = "Run id."):
    return typer.Argument(..., help=help_text, autocompletion=_complete_run_ids)
```

Give every command its examples through `epilog=_examples(<path>)` in its decorator, e.g.
`@app.command(epilog=_examples("run"))`, `@app.command(epilog=_examples("watch"))`,
`@app.command("rerun-failed", epilog=_examples("rerun-failed"))`,
`@baseline_app.command("status", epilog=_examples("baseline status"))`,
`@sources_app.command("fetch", epilog=_examples("sources fetch"))`,
`@daemon_app.command("stop", epilog=_examples("daemon stop"))`,
`@config_app.command("init", epilog=_examples("config init"))`, and likewise for `status`, `results`,
`failures`, `failure`, `explain`, `cancel`, `baseline run`, `sources status`, `daemon start`,
`daemon status`: every key of `EXAMPLES` names exactly one command.

Use the completing argument for run ids: in `watch`, `results`, `failures`, `explain`, `rerun-failed`
and `cancel`, declare `run_id: int = _run_id_argument()` (in `watch`: `_run_id_argument("The run to
follow.")`); in `status`, `run_id: Optional[int] = typer.Argument(None, help="Run id; omit to list this
repo's latest runs.", autocompletion=_complete_run_ids)`. In `failures`, add
`autocompletion=_complete_labels` to the `--label` option.

- [ ] **Step 4: Run tests**

Run: `uv run pytest -q`
Expected: all pass.

Manual check (a terminal, not the sandbox): `uv run odoo-ci -h`, `uv run odoo-ci run -h`: help with the examples at the bottom.

- [ ] **Step 5: Commit**

```bash
git add src/odoo_ci/cli.py tests/test_cli.py
git commit -m "CLI: -h everywhere, examples in every command's help, shell completion of run ids and labels

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: Verify for real

No product code. Check the views against a real daemon and the real-Odoo suite.

- [ ] **Step 1: The whole suite with real Odoo** (in the background, ~17 min):

Run: `ODOOCI_TEST_ODOO=/home/odoo/odoo-dev/odoo-18.0 ODOOCI_TEST_VENV=/home/odoo/odoo-dev/venv-18.0 ODOOCI_TEST_DATA=/home/odoo/Dev/odoo-ci-testdata uv run pytest -q`
Expected: all pass.

- [ ] **Step 2: A real loop in a terminal**, with the sandbox off (a sandboxed daemon is unreachable from other sandboxed commands) and a scratch config so the user's own daemon is untouched: `ODOOCI_CONFIG=~/Dev/odoo-ci-phase3/config.toml` with its `daemon_port` (or a copy with another `daemon_port`), in a clone (never `~/Dev/custom`, e.g. `~/Dev/odoo-ci-phase3/repos/psae-aimshee`):
  - `uv run odoo-ci run` in a real terminal (the user's terminal panel, or `script -qc "uv run odoo-ci run" /dev/null` to get a TTY): the header, progress, failures as they arrive, the summary; Ctrl-C once to see "detached", then `uv run odoo-ci watch N`.
  - `uv run odoo-ci status`, `status N`, `failures N`, `failure ID`, `explain N`, `baseline status`, `sources status`: read each one and ask "does it answer the question at once?".
  - `uv run odoo-ci run | cat`: queues and returns (plain text, no colour).
  Note every view that is wrong, confusing or missing information as a finding in the ledger; fix only what contradicts the spec (with a test first), and list the rest for the user.

- [ ] **Step 3: Commit** only if Step 2 changed something (each fix with its test, as in the tasks above).
