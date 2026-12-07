"""Human output of the CLI: a TTY-aware console, formatters, and one render function per view.

Views take the JSON shapes of docs/cli-json.md (plain dicts) and write to a console; nothing here
talks to the daemon. Text is built with rich.text.Text, never console markup, so test names and
messages that contain [brackets] print as they are.
"""
from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable
from datetime import datetime

from rich.console import Console
from rich.text import Text

OK, FAIL, WARN, DOT = "✓", "✗", "!", "·"
SYMBOL = {"passed": OK, "failed": FAIL, "error": FAIL, "cancelled": WARN, "aborted": WARN,
          "queued": DOT, "running": DOT}
STYLE = {"passed": "green", "failed": "red", "error": "red", "cancelled": "yellow",
         "aborted": "yellow", "queued": "cyan", "running": "cyan"}
RESULT_STYLE = {"pass": "green", "fail": "red", "error": "red", "skip": "yellow", "warn": "yellow"}
COUNT_WORDS = (("pass", "passed"), ("fail", "failed"), ("error", "error"), ("skip", "skipped"))
ON_BASE = ("baseline", "basecheck")  # runs of the base branch: their failures are never labelled
STAY_UNLABELLED = "stay unlabelled"  # in the daemon's warning when the base-branch check gave up


def interactive() -> bool:
    """Whether stdout is a terminal someone is watching: then `run` follows the run live."""
    return sys.stdout.isatty()


def make_console(file=None, *, plain: bool | None = None, width: int | None = None) -> Console:
    """Rich output in a terminal; plain text (no colour, no live updates) when piped or NO_COLOR."""
    if plain is None:
        plain = not (file or sys.stdout).isatty() or "NO_COLOR" in os.environ
    return Console(file=file, width=width, no_color=plain, force_terminal=False if plain else None,
                   highlight=False, emoji=False, markup=False, soft_wrap=True)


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
    if r.get("status") == "warn":
        return "WARNING logged: runbot turns the build yellow (it does not fail it)"
    if r["test_id"] == "install":
        return "install/update failed: no test ran"
    if r["test_id"].startswith("log:"):
        if r.get("level") and r["level"] not in ("ERROR", "CRITICAL"):
            return (f"traceback logged at {r['level']} outside an assertion: "
                    "runbot fails on any traceback")
        return "error logged outside an assertion"
    if r["test_id"] == "stderr":
        return "traceback printed outside logging: runbot fails on it"
    return ""


def failure_line(r: dict, *, indent: int = 2, with_duration: bool = False) -> Text:
    """`✗ <result id>  <test>  [<duration>]  <first message line>`: enough to pick one to open.
    A warning shows `!` and how often it was logged."""
    detail = first_line(r.get("message")) or kind_text(r)
    if (r.get("occurrences") or 0) > 1:
        detail += f" (logged {r['occurrences']} times)"
    if r.get("label") == "baseline" and r.get("odoo_update"):
        detail += " (red since the Odoo update)"
    took = f"  {duration(r['duration'])}" if with_duration and r.get("duration") is not None else ""
    mark = (WARN, "yellow") if r.get("status") == "warn" else (FAIL, "red")
    return Text.assemble(" " * indent, mark, f" {r['id']:>6}  ", (test_name(r), "bold"),
                         took, f"  {detail}" if detail else "")


PHASES = {
    "resolve": "resolving the project",
    "sources": "exporting the Odoo sources and reading the modules",
    "template": "building the template database (first run on these sources: 10–30 min)",
    "prepare": "preparing: installing/updating the changed modules",
}
NEW_SHOWN = 10  # new failures listed in a run summary


def percent(share: float) -> str:
    """`5%`; `<1%` for a share that rounds to 0 but is not 0."""
    return "<1%" if 0 < share < 0.005 else f"{share:.0%}"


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


def _hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def held_text(run: dict, *, hours: tuple[int, int] | None, idle_minutes: int, min_gb: float,
              available_gb: float | None, last_active: float | None, now: float) -> str:
    """Why a background run waits (its `held`) and when it may start; "" when it is not held.
    `last_active`: when the foreground lane was last busy, None while it still is (or unknown)."""
    held = run.get("held")
    if held == "background_hours" and hours is not None:
        return f"waiting {DOT} background hours {_hhmm(hours[0])}–{_hhmm(hours[1])} (starts {_hhmm(hours[0])})"
    if held == "background_hours":
        return f"waiting {DOT} background hours"
    if held == "background_idle_minutes":
        text = f"waiting {DOT} {idle_minutes} min after your last run"
        if last_active is not None and last_active < now:
            text += f" (~{datetime.fromtimestamp(last_active + idle_minutes * 60):%H:%M})"  # noqa: DTZ006 - local clock
        return text
    if held == "memory":
        have = f"{available_gb:.1f} GB available, " if available_gb is not None else ""
        return f"waiting {DOT} memory: {have}needs {min_gb:g} GB"
    if held == "foreground_busy":
        return f"waiting {DOT} your runs first (browser retry)"
    return ""


def remaining_text(run: dict, reference: dict | None, now: float) -> str | None:
    """`about 40 min left` for a running baseline, from the share of the previous baseline's results it
    has so far and its time; None when there is nothing to go by."""
    total = sum((reference or {}).get("counts", {}).values()) if reference else 0
    done = sum((run.get("counts") or {}).values())
    elapsed = run_seconds(run, now)
    if not total or not done or not elapsed:
        return None
    share = min(done / total, 1.0)
    minutes = max(1, round(elapsed * (1 - share) / share / 60))
    return f"about {minutes} min left" if minutes < 60 else f"about {minutes // 60} h {minutes % 60:02d} min left"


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


def push_text(upstream: dict | None) -> str:
    """How far HEAD is from the branch runbot builds: `2 commits not pushed (origin/x)`."""
    if upstream is None:
        return ""
    ref, ahead, behind = upstream.get("ref"), upstream.get("ahead") or 0, upstream.get("behind") or 0
    if ref is None:
        return "branch not pushed"
    if ahead and behind:
        return f"{plural(ahead, 'commit')} not pushed, {behind} behind ({ref})"
    if ahead:
        return f"{plural(ahead, 'commit')} not pushed ({ref})"
    if behind:
        return f"{behind} behind {ref}"
    return ""


def tree_text(run: dict) -> str:
    """What the run tested against what runbot will: committed only, uncommitted changes, push state."""
    if run.get("committed"):
        tested = "committed files only" + (" (uncommitted changes not tested)" if run.get("dirty") else "")
    else:
        tested = "with uncommitted changes" if run.get("dirty") else ""
    return f" {DOT} ".join(p for p in (tested, push_text(run.get("upstream"))) if p)


def base_text(run: dict) -> str:
    """`base @ 1a2b3c4 · with uncommitted changes`; empty until the run has resolved its base."""
    if not run.get("base_sha"):
        return ""
    tail = tree_text(run)
    return f"base @ {short(run['base_sha'])}" + (f" {DOT} {tail}" if tail else "")


def run_header(run: dict) -> str:
    parts = [f"run {run['id']}", run["mode"],
             f"{run.get('project_name') or ''} {run.get('version') or ''}".strip(), base_text(run)]
    return f" {DOT} ".join(p for p in parts if p)


def selection_line(run: dict) -> str:
    sel = run["selection"]
    return (f"selected {sel['selected_classes']} of {sel['total_classes']} test classes "
            f"({percent(sel['coverage'])}) {DOT} why: odoo-ci explain {run['id']}")


def labelling_text(run: dict, check: dict | None) -> str:
    n = (run.get("labels") or {}).get("unlabelled", 0)
    text = f"checking {plural(n, 'failure')} on the base branch"
    if check:
        text += f" (run {check['id']} {check['status']})"
    return f"{text} {DOT} Ctrl-C to skip"


def yours_text(run: dict) -> str:
    """Whose the failures are, for the verdict line: `1 yours, 1 not yours`. "0 yours" only once
    every failure is labelled; empty for runs of the base branch and runs without failures."""
    labels = run.get("labels") or {}
    if run["mode"] in ON_BASE or not any(labels.values()):
        return ""
    new, changed, unlabelled, baseline, flaky = (labels.get(key, 0) for key in
                                                 ("new", "changed", "unlabelled", "baseline", "flaky"))
    parts = [f"{new} yours" if new or not unlabelled else "",
             f"{changed} changed" if changed else "",
             f"{unlabelled} not labelled yet" if unlabelled else "",
             f"{flaky} flaky" if flaky else "",
             f"{baseline} not yours" if baseline else ""]
    return ", ".join(p for p in parts if p)


def labels_pending(run: dict) -> bool:
    """Whether this finished run's unlabelled failures will still be labelled (the daemon labels
    passed/failed runs of the working tree, unless its base-branch check gave up)."""
    return (run["mode"] not in ON_BASE and run["status"] in ("passed", "failed")
            and bool((run.get("labels") or {}).get("unlabelled"))
            and not any(STAY_UNLABELLED in w for w in run.get("warnings") or []))


def runbot_text(run: dict, failures: list[dict] | tuple = ()) -> str:
    """How runbot colours this run's build by its WARNINGs: any one turns it yellow, unless a
    failure turns it red (`failures`: the run's fail and error results)."""
    found = run.get("log_warnings") or {}
    total = sum(found.values())
    if not total:
        return ""
    yellow = runbot_yellow(failures)
    if run["mode"] in ON_BASE:
        return (f"runbot: yellow ({plural(total, 'warning')} on the base branch)" if yellow
                else f"runbot: red (failures; {plural(total, 'warning')} on the base branch)")
    new, unlabelled, baseline = (found.get(key, 0) for key in ("new", "unlabelled", "baseline"))
    parts = [f"{plural(new, 'new warning')} (yours)"] if new else []
    if unlabelled:
        parts.append(f"{plural(unlabelled, 'warning')} not labelled yet")
    if baseline:
        parts.append(f"{baseline} also on the base branch" if parts
                     else f"as on the base branch ({plural(baseline, 'warning')})")
    return ("runbot: yellow, " if yellow else "runbot: red (failures); without them yellow, ") + \
        f" {DOT} ".join(parts)


def runbot_yellow(failures: list[dict] | tuple) -> bool:
    """Whether a build with warnings stays yellow on runbot: none of these failures is one runbot
    fails on before it looks at warnings (a test failure, an ERROR line, an install error)."""
    return not any(r["status"] in ("fail", "error") and not hidden_by_yellow(r) for r in failures)


def hidden_by_yellow(r: dict) -> bool:
    """A failing traceback that runbot does not check in a yellow build: printed (`stderr`) or
    logged below WARNING. ERROR/CRITICAL lines fail it either way."""
    if r["status"] not in ("fail", "error"):
        return False
    return r["test_id"] == "stderr" or (r["test_id"].startswith("log:")
                                        and r.get("level") not in (None, "ERROR", "CRITICAL"))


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
    changed = [r for r in failures if r.get("label") == "changed"]
    if changed:
        return f"odoo-ci failure {changed[0]['id']} (compare with the base branch's error)"
    if labels.get("unlabelled"):
        if labels_pending(run):
            return f"odoo-ci watch {rid} (labels arrive in a few minutes)"
        first = next((r for r in failures if r.get("label") is None), None)
        return f"odoo-ci failure {first['id']}" if first else f"odoo-ci failures {rid}"
    if status == "passed" and run["mode"] != "full":
        return "before asking for review: odoo-ci run --full"
    return None


def _label_groups(con: Console, run: dict, failures: list[dict]) -> None:
    rid, labels = run["id"], run.get("labels") or {}
    for label, title, style in (("new", "yours (new)", "bold red"), ("changed", CHANGED_TITLE, "bold")):
        if not labels.get(label):
            continue
        con.print(Text(f"  {title} {labels[label]}", style=style))
        for r in [r for r in failures if r.get("label") == label][:NEW_SHOWN]:
            con.print(failure_line(r, indent=4))
        if labels[label] > NEW_SHOWN:
            con.print(f"    … {labels[label] - NEW_SHOWN} more: odoo-ci failures {rid} --label {label}")
    if labels.get("unlabelled"):
        n = labels["unlabelled"]
        if run["status"] in ("queued", "running"):
            con.print(f"  not labelled yet {n}: checked against the base branch when the run ends")
        elif labels_pending(run):
            con.print(f"  not labelled yet {n}: being checked against the base branch {DOT} odoo-ci watch {rid}")
        elif run["status"] in ("cancelled", "aborted"):
            con.print(f"  not labelled {n}: the run was stopped before they were checked")
        else:
            con.print(f"  not labelled {n}: the base-branch check could not label them (see the warning)")
        for r in [r for r in failures if r.get("label") is None][:NEW_SHOWN]:
            con.print(failure_line(r, indent=4))
        if n > NEW_SHOWN:
            con.print(f"    … {n - NEW_SHOWN} more: odoo-ci failures {rid} --label unlabelled")
    if labels.get("flaky"):
        con.print(f"  {FLAKY_TITLE} {labels['flaky']} {DOT} odoo-ci failures {rid} --label flaky")
    if labels.get("baseline"):
        since = sum(1 for r in failures if r.get("label") == "baseline" and r.get("odoo_update"))
        con.print(f"  not yours (baseline: also failing on the base branch) {labels['baseline']}"
                  f"{f', {since} since the Odoo update' if since else ''} "
                  f"{DOT} odoo-ci failures {rid} --label baseline")
    if (labels.get("baseline") or labels.get("flaky")) and not any(
            labels.get(key) for key in ("new", "changed", "unlabelled")):
        con.print(Text(f"  {OK} nothing of yours failed: every failure also fails on the base branch "
                       "or passed on a retry", style="green"))


def _slower(con: Console, run: dict) -> None:
    """Tests that ran clearly more SQL queries than in the baseline: a hint, never a failure."""
    slower = run.get("slower") or []
    if not slower:
        return
    con.print(f"  {plural(len(slower), 'test')} ran more SQL queries than on the base branch "
              f"(×1.1 and +20 or more) {DOT} odoo-ci status {run['id']} --json")
    for entry in slower[:NEW_SHOWN]:
        con.print(Text(f"    {test_name(entry)}  {entry['base_queries']} → {entry['queries']} queries "
                       f"(+{entry['queries'] - entry['base_queries']})"))


def render_run(con: Console, run: dict, failures: list[dict], *, now: float, new_warnings=()) -> None:
    """A run's summary: verdict, counts, failures by label (yours first), warnings, next command."""
    status, rid = run["status"], run["id"]
    took = run_seconds(run, now)
    verdict = f"run {rid} {status}"
    if took is not None and status not in ("queued", "running"):
        verdict += f" {'after' if status == 'error' else 'in'} {duration(took)}"
    whose = yours_text(run) if status not in ("queued", "running") else ""
    if whose:
        verdict += f" ({whose})"
    tail = [run["mode"], f"{run.get('project_name') or ''} {run.get('version') or ''}".strip()]
    stamp = run.get("finished_at") or run.get("started_at") or run.get("created_at")
    if stamp:
        tail.append(ago(stamp, now))
    con.print(Text.assemble((SYMBOL.get(status, DOT), STYLE.get(status, "")), " ", (verdict, "bold"),
                            "".join(f" {DOT} {part}" for part in tail if part)))
    if run.get("base_sha"):
        on_base = run["mode"] in ON_BASE
        tail = "" if on_base else tree_text(run)
        con.print(f"  {'the base branch' if on_base else 'base'} @ {short(run['base_sha'])}"
                  + (f" {DOT} {tail}" if tail else ""))
    counts = run.get("counts") or {}
    if status in ("queued", "running"):
        con.print(f"  {progress_text(run)}")
    elif counts:
        tests = {key: n for key, n in counts.items() if key != "warn"}
        if tests:
            con.print(f"  {plural(sum(tests.values()), 'test')}: {counts_text(tests)}")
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
        _slower(con, run)
    colour = runbot_text(run, failures) if status not in ("queued", "running") else ""
    if colour:
        con.print(Text(f"  {colour} {DOT} odoo-ci results {rid} --status warn", style="yellow"))
        for r in list(new_warnings)[:NEW_SHOWN]:
            con.print(failure_line(r, indent=4))
        hidden = [r for r in failures if hidden_by_yellow(r)]
        if hidden and runbot_yellow(failures):
            con.print(f"  note: runbot skips its traceback check in a yellow build: "
                      f"{plural(len(hidden), 'traceback')} above would show only as yellow there")
    for warning in run.get("warnings") or []:
        con.print(Text(f"  {WARN} {warning}", style="yellow"))
    step = next_step(run, failures)
    if step:
        con.print(Text(f"  next: {step}", style="bold"))


def run_result(run: dict, held: Callable[[dict], str] | None = None) -> str:
    """The result column of the run table. `held(run)`: why a held background run waits (held_text)."""
    status, counts, labels = run["status"], run.get("counts") or {}, run.get("labels") or {}
    why = held(run) if held is not None and run.get("held") else ""
    if status == "queued":
        if why:
            return why
        ahead = (run.get("queue") or {}).get("ahead")
        return f"waiting, {ahead} ahead" if ahead else "waiting"
    if status == "running":
        return f" {DOT} ".join(p for p in (progress_text(run), why) if p)
    if status == "error":
        return first_line(run.get("error"))[:60] or "error"
    if status in ("cancelled", "aborted"):
        return f"stopped: {counts_text(counts)} so far" if counts else "stopped before any result"
    failing = counts.get("fail", 0) + counts.get("error", 0)
    if run["mode"] in ON_BASE:
        return f"base branch: {failing} failing" if failing else "base branch: all passed"
    parts = [f"{labels[key]} {key}" for key in ("new", "changed", "unlabelled", "flaky", "baseline")
             if labels.get(key)]
    new_warnings = (run.get("log_warnings") or {}).get("new")
    if new_warnings:
        parts.append(plural(new_warnings, "new warning"))
    slower = run.get("slower")
    if slower:
        parts = (parts or [f"{counts.get('pass', 0)} passed"]) + [plural(len(slower), "slower test")]
    if parts:
        return f" {DOT} ".join(parts)
    if counts and not any(n for key, n in counts.items() if key != "warn"):
        return plural(counts["warn"], "warning")
    return f"{counts.get('pass', 0)} passed" if counts else "no results"


def mode_text(run: dict) -> str:
    """The run's mode, with `bg` for a run of the background lane."""
    return f"{run['mode']} bg" if run.get("lane") == "background" else run["mode"]


def render_runs(con: Console, runs: list[dict], *, now: float, held: Callable[[dict], str] | None = None) -> None:
    if not runs:
        con.print(f"no runs yet for this repo {DOT} start one: odoo-ci run")
        return
    first = runs[0]
    con.print(Text(f"{first.get('project_name') or ''} ({first.get('version') or '?'})", style="bold"))
    con.print(f"  {'id':>5}  {'when':<11}  {'mode':<12}  {'status':<9}  {'took':<7}  result")
    for run in runs:
        took = run_seconds(run, now)
        status = run["status"]
        con.print(Text.assemble(
            f"  {run['id']:>5}  {ago(run.get('created_at'), now):<11}  {mode_text(run):<12}  ",
            (f"{status:<9}", STYLE.get(status, "")),
            f"  {duration(took) if took is not None else '-':<7}  {run_result(run, held)}"))


CHANGED_TITLE = "changed (fails on the base branch with another error)"
FLAKY_TITLE = "flaky (failed, then passed on a retry)"
LABEL_GROUPS = (("new", "yours (new)"), ("changed", CHANGED_TITLE), (None, "not labelled yet"), ("flaky", FLAKY_TITLE),
                ("baseline", "not yours (baseline: also failing on the base branch)"))
LABEL_MEANING = {"new": "yours: does not fail on the base branch",
                 "flaky": "flaky: failed, then passed when retried on a fresh database (not yours; "
                          "a tour or JS suite that does not always pass)",
                 "changed": "changed: fails on the base branch too, with another error "
                            "(check whether this change caused it)",
                 "baseline": "not yours: also fails on the base branch, with the same error",
                 None: "not labelled yet: being checked against the base branch"}
WARN_LABEL_MEANING = {"new": "yours: the base branch does not log it",
                      "baseline": "not yours: the base branch logs it too",
                      None: "not labelled yet: the next baseline of the base branch labels it"}
FRAME = re.compile(r'^\s*File "([^"]+)"')


def render_failures(con: Console, results: list[dict], *, run_id: int, show_baseline: bool,
                    on_base: bool = False) -> None:
    """Failures grouped yours / not labelled yet / not yours; baseline collapsed unless asked.
    A run of the base branch (`on_base`) has no labels: its failures are listed as they are."""
    if not results:
        con.print(f"no failures in run {run_id}")
        return
    if on_base:
        con.print(Text(f"failing on the base branch {len(results)}", style="bold"))
        for r in sorted(results, key=test_name):
            con.print(failure_line(r, indent=2, with_duration=True))
        con.print(Text(f"next: odoo-ci failure {min(results, key=test_name)['id']}", style="bold"))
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
                                f"  {took}  {first_line(r.get('message'))}",
                                f"  (logged {r['occurrences']} times)" if (r.get("occurrences") or 0) > 1 else ""))


def frame_style(line: str, root: str | None) -> str:
    """Traceback frames in the client repo stand out; Odoo and library frames are dimmed."""
    match = FRAME.match(line)
    if not match:
        return ""
    if root and match[1].startswith(root.rstrip("/") + "/"):
        return "bold"
    return "dim"


def render_failure(con: Console, r: dict, *, root: str | None, on_base: bool = False,
                   yellow: bool = False) -> None:
    failed = r["status"] in ("fail", "error")
    extra = "".join(f", {part}" for part in (
        f"worker {r['worker']}" if r.get("worker") is not None else "",
        duration(r["duration"]) if r.get("duration") is not None else "") if part)
    con.print(Text.assemble((f"{FAIL if failed else WARN if r['status'] == 'warn' else DOT} {r['status']}", RESULT_STYLE.get(r["status"], "")),
                            "  ", (test_name(r), "bold"), f"  (result {r['id']}, run {r['run_id']}{extra})"))
    if failed and on_base:
        con.print("  fails on the base branch: this run tests the base branch, not your changes")
    elif failed:
        con.print(f"  {LABEL_MEANING.get(r.get('label'), LABEL_MEANING[None])}")
        if r.get("label") == "changed" and r.get("base_message"):
            con.print(Text(f"  on the base branch: {r['base_message']}"))
        if r.get("label") == "baseline" and r.get("odoo_update"):
            con.print(Text(f"  red on the base branch since the Odoo update ({r['odoo_update']})"))
    elif r["status"] == "warn" and not on_base:
        con.print(f"  {WARN_LABEL_MEANING.get(r.get('label'), WARN_LABEL_MEANING[None])}")
    if kind_text(r):
        con.print(f"  {kind_text(r)}")
    if (r.get("occurrences") or 0) > 1:
        con.print(f"  logged {r['occurrences']} times")
    if yellow and hidden_by_yellow(r):
        con.print("  runbot skips its traceback check while a build has warnings (this run has some): "
                  "there it shows only as yellow")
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
    elif r.get("logfile"):
        con.print()
        con.print(Text(f"--- {r['logfile']} ---", style="dim"))
    for shot in r.get("screenshots") or []:
        con.print(f"screenshot: {shot}")
    if r.get("klass") and r.get("method") and r["test_id"] != "install":
        what = "the test it happened in" if r["test_id"].startswith("log:") else "just this"
        con.print(Text(f"rerun {what}: odoo-ci run --tags /{r['module']}:{r['klass']}.{r['method']}",
                       style="bold"))


USES = re.compile(r"^(?:uses|opens a form or runs a browser on|ran|delegates to) (\S+?)"
                  r"(?: \(_inherits\))?(?:, changed in |; high-impact change: |, view changed in )(.*)$")
CHECK_KINDS = (("checks every settings model", "settings"), ("checks every model", "models"),
               ("checks every view", "views"), ("renders every report", "reports"))
ROW = 34  # width of the explain group titles


def reason_rule(reason: str) -> str:
    """The selector rule behind a reason text (see selector.py)."""
    if reason.startswith("changed in this branch"):
        return "changed"
    if reason.startswith("client module depending"):
        return "dependent"
    if reason.startswith("newly in scope"):
        return "newly"
    if reason.startswith(("checks every", "renders every report")):
        return "checks"
    if reason.startswith("opens a form or runs a browser"):
        return "view"
    if reason.startswith("ran "):
        return "traced"
    if reason.startswith("browser test"):
        return "browser"
    if "high-impact change" in reason:
        return "impact"
    if reason.startswith(("uses ", "delegates to ")):
        return "model"
    return "other"


def _check_kind(reason: str) -> str:
    return next((kind for prefix, kind in CHECK_KINDS if reason.startswith(prefix)), "standard")


def _explain_groups(con: Console, sel: dict) -> None:
    groups: dict[str, list[tuple[str, str]]] = {}
    for spec in sel["specs"]:  # under each rule it has a reason for, once
        seen: set[str] = set()
        for reason in sel["reasons"].get(spec) or [""]:
            rule = reason_rule(reason)
            if rule not in seen:
                seen.add(rule)
                groups.setdefault(rule, []).append((spec, reason))

    def row(title: str, value: str) -> None:
        con.print(f"  {title:<{ROW}}{value}")

    for rule, title in (("changed", "changed modules, run whole"),
                        ("dependent", "client modules depending on them"),
                        ("newly", "newly in scope, run whole")):
        if groups.get(rule):
            row(title, ", ".join(spec.lstrip("/") for spec, _ in groups[rule]))
    for rule, title in (("model", "classes using a changed model"), ("impact", "high-impact changes"),
                        ("view", "forms and tours on changed views"),
                        ("traced", "classes that ran a changed method")):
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
    for spec, why in (sel.get("dropped") or {}).items():
        row("dropped", f"{spec} ({why})")


def render_explain(con: Console, data: dict, *, show_all: bool) -> None:
    sel, rid = data["selection"], data["run_id"]
    if not sel:
        con.print(f"run {rid} is a {data['mode']} run: no selection; it ran {data['tags_spec'] or 'nothing yet'}")
        return
    con.print(Text(f"run {rid} {DOT} {data['mode']} {DOT} {sel['selected_classes']} of "
                   f"{sel['total_classes']} test classes ({percent(sel['coverage'])})", style="bold"))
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


def render_baseline(con: Console, data: dict, *, now: float, held: Callable[[dict], str] | None = None) -> None:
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
    elif pending:
        con.print("  baseline: none for the current sources yet")
    else:
        con.print(f"  baseline: none for the current sources yet {DOT} it runs in the background after "
                  f"your next run, or now: odoo-ci baseline run")
    if pending:
        detail = queue_text(pending.get("queue")) if pending["status"] == "queued" else progress_text(pending)
        line = f"  pending: run {pending['id']} {pending['status']}"
        if pending.get("lane"):
            line += f" {DOT} {pending['lane']}"
        why = held(pending) if held is not None and pending.get("held") else ""
        for part in (detail if detail != pending["status"] else "", why):
            if part:
                line += f" {DOT} {part}"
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
    fetch = data.get("fetch")
    if fetch and fetch["state"] == "running":
        sources = fetch["sources"].values()
        done = sum(s["state"] in FETCH_DONE for s in sources)
        con.print(f"fetch running: {done} of {len(sources)} done (started {ago(fetch['started_at'], now)})")
    elif fetch and fetch["state"] == "interrupted":
        con.print(Text(f"{WARN} the last fetch was interrupted (the daemon restarted): odoo-ci sources fetch",
                       style="yellow"))


FETCH_DONE = ("ok", "failed", "timed out")


def render_fetch_source(con: Console, key: str, source: dict) -> None:
    """One line for a source whose fetch ended."""
    if source["state"] == "ok":
        seconds = source.get("seconds")
        took = f" ({round(seconds)} s)" if seconds is not None else ""
        con.print(f"{key:<24}ok{took}")
    else:
        con.print(Text(f"{key:<24}{source['state']}: {source.get('error') or ''}", style="red"))


def render_fetch_summary(con: Console, job: dict) -> None:
    sources = list(job["sources"].values())
    ok = sum(s["state"] == "ok" for s in sources)
    failed = len(sources) - ok
    if job["state"] == "interrupted":
        con.print(Text(f"{WARN} the fetch was interrupted (the daemon restarted): odoo-ci sources fetch",
                       style="yellow"))
        return
    tally = f"{ok} ok" + (f", {failed} failed" if failed else "")
    con.print(Text(f"{plural(len(sources), 'source')}: {tally}", style="red" if failed else "green"))


CHECK_MARK = {"ok": (OK, "green"), "warn": (WARN, "yellow"), "fail": (FAIL, "red")}


def render_checks(con: Console, checks: list[dict]) -> None:
    """One line per check, its fix under it, then the tally."""
    width = max((len(c["name"]) for c in checks), default=0)
    for c in checks:
        mark, style = CHECK_MARK[c["status"]]
        con.print(Text.assemble((mark, style), f" {c['name']:<{width}}  {c['detail']}"))
        if c.get("fix"):
            con.print(Text(f"  {'':<{width}}  fix: {c['fix']}", style="bold"))
    failing = sum(c["status"] == "fail" for c in checks)
    warnings = sum(c["status"] == "warn" for c in checks)
    if failing or warnings:
        con.print(Text(f"{plural(failing, 'problem')} to fix, {plural(warnings, 'warning')}", style="bold"))
    else:
        con.print(Text(f"{OK} all good", style="green"))


def _home(path) -> str:
    """A path with the home folder shown as ~."""
    text = str(path)
    home = os.path.expanduser("~")
    if home not in ("", "/") and (text == home or text.startswith(home + os.sep)):
        return "~" + text[len(home):]
    return text


def render_discovery(con: Console, discovery) -> None:
    """What `config init` found per version (green when it will be written), its notes, the skipped checkouts."""
    for plan in discovery.versions.values():
        parts = [f"{kind} {_home(choice.source.path)} ({choice.source.branch})"
                 for kind, choice in (("odoo", plan.odoo), ("enterprise", plan.enterprise)) if choice is not None]
        if plan.venv is not None:
            parts.append(f"venv {_home(plan.venv)}")
        mark, style = (OK, "green") if plan.written else (WARN, "yellow")
        con.print(Text.assemble((mark, style), f" {plan.version}  ", " · ".join(parts)))
        for text, yellow in plan.notes:
            con.print(Text(f"    {text}", style="yellow" if yellow else ""))
    for s in discovery.skipped:
        con.print(Text(f"{WARN} {s.kind} at {_home(s.path)}: {s.reason}: skipped",
                       style="dim" if s.unsupported else "yellow"))
