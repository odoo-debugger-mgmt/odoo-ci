import io

import pytest

from pathlib import Path

from odoo_ci import discovery, ui
from odoo_ci.layout import Checkout, Skipped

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
    stray = {"id": 3, "test_id": "stderr", "module": None, "klass": None, "method": None}
    assert ui.test_name(stray) == "stderr"
    assert ui.kind_text(stray) == "traceback printed outside logging: runbot fails on it"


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
        "✗ run 42 failed in 6m40s (1 yours, 1 not yours) · fast · psae-acme 18.0 · 2 min ago",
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
    assert passed[0].startswith("✓ run 42 passed in 6m40s ·")
    assert passed[-1] == "next: before asking for review: odoo-ci run --full"

    only_base = squash(render(ui.render_run, run(labels={"baseline": 2}), [FAIL_BASE], now=NOW))
    assert only_base[0].startswith("✗ run 42 failed in 6m40s (0 yours, 2 not yours) ·")
    assert "✓ nothing of yours failed: every failure also fails on the base branch or passed on a retry" in only_base
    assert not any(line.startswith("next:") for line in only_base)

    unlabelled = squash(render(ui.render_run, run(labels={"unlabelled": 2}), [], now=NOW))
    assert unlabelled[0].startswith("✗ run 42 failed in 6m40s (2 not labelled yet) ·")
    assert "not labelled yet 2: being checked against the base branch · odoo-ci watch 42" in unlabelled
    assert unlabelled[-1] == "next: odoo-ci watch 42 (labels arrive in a few minutes)"

    many = [{**FAIL_NEW, "id": 300 + i} for i in range(12)]
    lines = squash(render(ui.render_run, run(labels={"new": 12}), many, now=NOW))
    assert lines[0].startswith("✗ run 42 failed in 6m40s (12 yours) ·")
    assert sum(line.startswith("✗ 3") for line in lines) == 10
    assert "… 2 more: odoo-ci failures 42 --label new" in lines

    install = {"id": 2, "run_id": 42, "test_id": "install", "module": "psae_x", "klass": None,
               "method": None, "status": "error", "message": "psae_x: KeyError 'x'", "label": None}
    error = squash(render(ui.render_run, run(status="error", error="module psae_x could not be installed",
                                             counts={"error": 1}, labels={}), [install], now=NOW))
    assert error[0].startswith("✗ run 42 error after 6m40s ·")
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
    assert baseline[0].startswith("✗ run 42 failed in 6m40s · baseline ·")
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
    info = {**log, "level": "INFO", "message": "Failed to render template: x"}
    assert "traceback logged at INFO outside an assertion: runbot fails on any traceback" in \
        render(ui.render_failure, info, root=None)
    assert ui.kind_text({**log, "level": "ERROR"}) == "error logged outside an assertion"
    assert "not labelled yet: being checked against the base branch" in log_out
    assert log_out.splitlines()[-1] == \
        "rerun the test it happened in: odoo-ci run --tags /psae_x:TestFoo.test_bar"
    install = {"id": 2, "run_id": 42, "test_id": "install", "module": "psae_x", "klass": None,
               "method": None, "status": "error", "message": "boom", "label": None}
    assert "rerun" not in render(ui.render_failure, install, root=None)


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


def test_stopped_runs_never_read_as_passed():
    cancelled = run(id=12, mode="baseline", status="cancelled", counts={}, labels={})
    assert ui.run_result(cancelled) == "stopped before any result"
    aborted = run(id=13, status="aborted", counts={"pass": 4}, labels={})
    assert ui.run_result(aborted) == "stopped: 4 passed so far"


def test_a_tiny_selection_is_not_zero_percent():
    sel = {"selected_classes": 1, "total_classes": 544, "coverage": 1 / 544}
    assert ui.selection_line(run(selection=sel)).startswith("selected 1 of 544 test classes (<1%)")
    data = {"run_id": 42, "mode": "fast", "tags_spec": "x", "selection": {**SEL, **sel}}
    assert squash(render(ui.render_explain, data, show_all=False))[0] == "run 42 · fast · 1 of 544 test classes (<1%)"


def test_baseline_status_does_not_offer_a_baseline_that_is_already_coming():
    pending = run(id=9, mode="baseline", status="running", phase="tests", counts={}, labels={})
    data = {"project": "psae-acme", "base_ref": "origin/staging", "base_sha": "a" * 40, "snapshot": {},
            "baseline": None, "pending": pending}
    assert squash(render(ui.render_baseline, data, now=NOW))[1:] == [
        "baseline: none for the current sources yet", "pending: run 9 running · tests · no results yet"]


UNLABELLED = {**FAIL_NEW, "id": 347, "klass": "TestNew2", "label": None}


def test_daemon_text_that_looks_like_markup_prints_verbatim():
    tags = render(ui.render_explain, {"run_id": 7, "mode": "tags", "tags_spec": "/web:TestUi.test_01[foo]",
                                      "selection": None}, show_all=False)
    assert "/web:TestUi.test_01[foo]" in tags
    odd = {**SEL, "reasons": {**SEL["reasons"], "/psae_x": ["changed in this branch [/x]"]}}
    data = {"run_id": 42, "mode": "fast", "tags_spec": "x", "selection": odd}
    assert "changed in this branch [/x]" in render(ui.render_explain, data, show_all=True)
    render(ui.render_explain, data, show_all=False)  # no MarkupError


def test_unlabelled_failures_are_listed_and_say_whether_labels_will_come():
    waiting = squash(render(ui.render_run, run(labels={"unlabelled": 1}), [UNLABELLED], now=NOW))
    assert "not labelled yet 1: being checked against the base branch · odoo-ci watch 42" in waiting
    assert "✗ 347 psae_x:TestNew2.test_bar AssertionError: 1 != 2" in waiting

    running = squash(render(ui.render_run, run(status="running", phase="tests", labels={"unlabelled": 1}),
                            [UNLABELLED], now=NOW))
    assert "not labelled yet 1: checked against the base branch when the run ends" in running

    stopped = squash(render(ui.render_run, run(status="cancelled", labels={"unlabelled": 1}), [UNLABELLED],
                            now=NOW))
    assert "not labelled 1: the run was stopped before they were checked" in stopped
    assert stopped[-1] == "next: odoo-ci failure 347" and not any("watch" in line for line in stopped)

    stuck = run(labels={"unlabelled": 1}, warnings=[
        "could not check the failures on the base branch (run 43 ended in error); they stay unlabelled"])
    stuck_lines = squash(render(ui.render_run, stuck, [UNLABELLED], now=NOW))
    assert "not labelled 1: the base-branch check could not label them (see the warning)" in stuck_lines
    assert stuck_lines[-1] == "next: odoo-ci failure 347"
    assert ui.labels_pending(run(labels={"unlabelled": 1}))
    assert not ui.labels_pending(stuck) and not ui.labels_pending(run(mode="baseline", labels={"unlabelled": 1}))


def test_failures_of_a_base_branch_run_are_not_called_unlabelled():
    lines = squash(render(ui.render_failures, [UNLABELLED], run_id=18, show_baseline=False, on_base=True))
    assert lines[0] == "failing on the base branch 1" and not any("labelled" in line for line in lines)
    detail = render(ui.render_failure, UNLABELLED, root=None, on_base=True)
    assert "labelled" not in detail and "fails on the base branch" in detail


def test_checks_show_a_mark_the_detail_and_the_fix():
    checks = [{"name": "config", "status": "ok", "detail": "/c.toml (versions: 18.0)", "fix": None},
              {"name": "18.0 venv", "status": "warn", "detail": "lacks websocket-client",
               "fix": "uv pip install --python /v/bin/python websocket-client"},
              {"name": "postgres", "status": "fail", "detail": "cannot connect", "fix": "start PostgreSQL"}]
    assert squash(render(ui.render_checks, checks)) == [
        "✓ config /c.toml (versions: 18.0)",
        "! 18.0 venv lacks websocket-client",
        "fix: uv pip install --python /v/bin/python websocket-client",
        "✗ postgres cannot connect",
        "fix: start PostgreSQL",
        "1 problem to fix, 1 warning"]
    assert squash(render(ui.render_checks, checks[:1]))[-1] == "✓ all good"


def test_a_stray_traceback_detail_names_the_file_it_was_printed_in():
    stray = {"id": 7, "run_id": 42, "test_id": "stderr", "module": None, "klass": None,
             "method": None, "status": "error", "duration": None, "message": "RuntimeError: boom",
             "label": "new", "worker": 1, "logfile": "/runs/42/worker-1.out", "log_tail": None,
             "traceback": "Exception in thread Thread-1 (_run):\n"
                          "Traceback (most recent call last):\nRuntimeError: boom"}

    out = render(ui.render_failure, stray, root=None)

    assert "Exception in thread Thread-1 (_run):" in out
    assert out.splitlines()[-1] == "--- /runs/42/worker-1.out ---"


WARN_NEW = {"id": 812, "run_id": 42, "test_id": "log:odoo.fields", "module": None, "klass": None,
            "method": None, "status": "warn", "duration": None,
            "message": "Field x.y: unknown parameter 'tracking'", "label": "new", "level": "WARNING",
            "occurrences": 230}
INFO_TB = {**FAIL_NEW, "id": 347, "test_id": "log:odoo.addons.mail.models.mail_render_mixin",
           "status": "error", "level": "INFO", "message": "Failed to render template"}


def test_a_run_with_warnings_says_runbot_turns_yellow_and_lists_the_new_ones():
    out = squash(render(ui.render_run, run(status="passed", counts={"pass": 128, "skip": 3, "warn": 6},
                                           labels={}, log_warnings={"new": 1, "baseline": 5}),
                        [], now=NOW, new_warnings=[WARN_NEW]))

    assert out[2] == "131 tests: 128 passed · 3 skipped"
    i = out.index("runbot: yellow, 1 new warning (yours) · 5 also on the base branch · "
                  "odoo-ci results 42 --status warn")
    assert out[i + 1] == "! 812 log:odoo.fields Field x.y: unknown parameter 'tracking' (logged 230 times)"


def test_the_runbot_line_for_known_and_unlabelled_warnings():
    assert ui.runbot_text(run(log_warnings={"baseline": 5})) == \
        "runbot: yellow, as on the base branch (5 warnings)"
    assert ui.runbot_text(run(log_warnings={"unlabelled": 3})) == \
        "runbot: yellow, 3 warnings not labelled yet"
    assert ui.runbot_text(run(log_warnings={})) == ""


def test_the_run_table_counts_new_warnings():
    assert ui.run_result(run(log_warnings={"new": 2, "baseline": 3})) == "1 new · 1 baseline · 2 new warnings"
    assert ui.run_result(run(log_warnings={"baseline": 3})) == "1 new · 1 baseline"


def test_base_branch_runs_count_their_warnings_without_labels():
    assert ui.runbot_text(run(mode="baseline", log_warnings={"unlabelled": 4})) == \
        "runbot: yellow (4 warnings on the base branch)"


def test_a_run_without_warning_fields_renders_as_before():
    old = run()  # an older daemon: no log_warnings, results without occurrences/level
    assert "log_warnings" not in old
    out = squash(render(ui.render_run, old, [FAIL_NEW, FAIL_BASE], now=NOW))
    assert not any(line.startswith(("runbot:", "note:")) for line in out)


def test_tracebacks_runbot_would_only_show_as_yellow_are_pointed_out():
    note = ("note: runbot skips its traceback check in a yellow build: 1 traceback above would "
            "show only as yellow there")
    yellow = run(counts={"pass": 1, "error": 1, "warn": 1}, labels={"new": 1}, log_warnings={"baseline": 1})
    assert note in squash(render(ui.render_run, yellow, [INFO_TB], now=NOW))
    green = run(counts={"pass": 1, "error": 1}, labels={"new": 1})
    assert note not in squash(render(ui.render_run, green, [INFO_TB], now=NOW))
    assert ui.hidden_by_yellow({**INFO_TB, "test_id": "stderr", "level": None})
    assert not ui.hidden_by_yellow({**INFO_TB, "level": "ERROR"})
    assert not ui.hidden_by_yellow(FAIL_NEW)


def test_a_warning_detail_says_what_it_means_for_runbot():
    detail = {**WARN_NEW, "traceback": None, "log_tail": None, "logfile": "/w.log", "worker": 0}
    lines = squash(render(ui.render_failure, detail, root="/repo"))
    assert lines[0] == "! warn log:odoo.fields (result 812, run 42, worker 0)"
    for text in ("yours: the base branch does not log it",
                 "WARNING logged: runbot turns the build yellow (it does not fail it)",
                 "logged 230 times"):
        assert text in lines


def test_an_info_traceback_detail_says_runbot_shows_it_only_as_yellow_in_a_yellow_build():
    note = ("runbot skips its traceback check while a build has warnings (this run has some): "
            "there it shows only as yellow")
    r = {**INFO_TB, "klass": None, "method": None}
    assert note in squash(render(ui.render_failure, r, root="/repo", yellow=True))
    assert note not in squash(render(ui.render_failure, r, root="/repo"))


def test_a_run_with_failing_tests_says_runbot_is_red_and_yellow_without_them():
    out = squash(render(ui.render_run, run(counts={"pass": 128, "fail": 2, "error": 1, "warn": 6},
                                           labels={"new": 2, "baseline": 1},
                                           log_warnings={"new": 1, "baseline": 5}),
                        [FAIL_NEW, FAIL_BASE, INFO_TB], now=NOW, new_warnings=[WARN_NEW]))

    assert "runbot: red (failures); without them yellow, 1 new warning (yours) · 5 also on the base branch · " \
        "odoo-ci results 42 --status warn" in out
    assert not any(line.startswith("note:") for line in out)  # runbot fails on the test failures anyway
    assert ui.runbot_text(run(mode="baseline", log_warnings={"unlabelled": 4}), [FAIL_BASE]) == \
        "runbot: red (failures; 4 warnings on the base branch)"
    assert ui.runbot_text(run(log_warnings={"new": 1}), [INFO_TB]) == "runbot: yellow, 1 new warning (yours)"


def test_an_info_traceback_detail_in_a_red_run_does_not_say_yellow():
    r = {**INFO_TB, "klass": None, "method": None}
    assert "there it shows only as yellow" not in " ".join(
        squash(render(ui.render_failure, r, root="/repo", yellow=ui.runbot_yellow([FAIL_NEW, r]))))
    assert ui.runbot_yellow([r]) and not ui.runbot_yellow([FAIL_NEW, r])


HEADER = "run 42 · fast · psae-acme 18.0 · base @ 1a2b3c4"


@pytest.mark.parametrize("extra, expected", [
    ({"upstream": {"ref": "origin/x", "ahead": 2, "behind": 0}},
     f"{HEADER} · with uncommitted changes · 2 commits not pushed (origin/x)"),
    ({"dirty": 0, "upstream": {"ref": None, "ahead": None, "behind": None}}, f"{HEADER} · branch not pushed"),
    ({"dirty": 0, "upstream": {"ref": "origin/x", "ahead": 1, "behind": 3}},
     f"{HEADER} · 1 commit not pushed, 3 behind (origin/x)"),
    ({"dirty": 0, "upstream": {"ref": "origin/x", "ahead": 0, "behind": 2}}, f"{HEADER} · 2 behind origin/x"),
    ({"dirty": 0, "upstream": {"ref": "origin/x", "ahead": 0, "behind": 0}}, HEADER),
    ({"committed": True}, f"{HEADER} · committed files only (uncommitted changes not tested)"),
    ({"committed": True, "dirty": 0}, f"{HEADER} · committed files only"),
])
def test_run_header_says_how_far_the_branch_is_from_its_upstream(extra, expected):
    assert ui.run_header(run(**extra)) == expected


def test_summary_base_line_uses_the_same_text():
    lines = squash(render(ui.render_run, run(dirty=0, committed=True,
                                             upstream={"ref": "origin/x", "ahead": 2, "behind": 0}),
                          [], now=NOW))
    assert "base @ 1a2b3c4 · committed files only · 2 commits not pushed (origin/x)" in lines


FAIL_CHANGED = {**FAIL_NEW, "id": 348, "klass": "TestChanged", "message": "AssertionError: -21.0 != 3",
                "label": "changed", "base_message": "NameError: name 'date' is not defined"}


def test_a_run_with_changed_failures_counts_them_apart():
    lines = squash(render(ui.render_run, run(labels={"new": 1, "changed": 1, "baseline": 1}),
                          [FAIL_NEW, FAIL_CHANGED, FAIL_BASE], now=NOW))
    assert lines[0].startswith("✗ run 42 failed in 6m40s (1 yours, 1 changed, 1 not yours) ·")
    header = lines.index("changed (fails on the base branch with another error) 1")
    assert lines[header + 1] == "✗ 348 psae_x:TestChanged.test_bar AssertionError: -21.0 != 3"
    assert lines.index("yours (new) 1") < header < next(i for i, line in enumerate(lines)
                                                         if line.startswith("not yours"))
    assert lines[-1] == "next: odoo-ci failure 345, fix, then odoo-ci rerun-failed 42"


def test_a_run_with_only_changed_failures():
    many = [{**FAIL_CHANGED, "id": 348 + i} for i in range(12)]
    lines = squash(render(ui.render_run, run(labels={"changed": 12}), many, now=NOW))
    assert lines[0].startswith("✗ run 42 failed in 6m40s (0 yours, 12 changed) ·")
    assert not any("nothing of yours failed" in line for line in lines)
    assert "… 2 more: odoo-ci failures 42 --label changed" in lines
    assert lines[-1] == "next: odoo-ci failure 348 (compare with the base branch's error)"
    with_base = squash(render(ui.render_run, run(labels={"changed": 1, "baseline": 1}),
                              [FAIL_CHANGED, FAIL_BASE], now=NOW))
    assert not any("nothing of yours failed" in line for line in with_base)


def test_failures_list_changed_after_yours():
    lines = squash(render(ui.render_failures, [FAIL_BASE, FAIL_CHANGED, FAIL_NEW], run_id=42,
                          show_baseline=False))
    assert lines == [
        "yours (new) 1",
        "✗ 345 psae_x:TestFoo.test_bar 1.0s AssertionError: 1 != 2",
        "changed (fails on the base branch with another error) 1",
        "✗ 348 psae_x:TestChanged.test_bar 1.0s AssertionError: -21.0 != 3",
        "not yours (baseline: also failing on the base branch) 1 · odoo-ci failures 42 --label baseline",
        "next: odoo-ci failure 345",
    ]


def test_a_changed_failure_shows_the_base_error():
    lines = render(ui.render_failure, FAIL_CHANGED, root=None).splitlines()
    assert lines[1] == ("  changed: fails on the base branch too, with another error "
                        "(check whether this change caused it)")
    assert lines[2] == "  on the base branch: NameError: name 'date' is not defined"


def test_a_changed_failure_without_base_message():
    out = render(ui.render_failure, {**FAIL_CHANGED, "base_message": None}, root=None)
    assert "changed: fails on the base branch too" in out and "on the base branch:" not in out


def test_the_run_table_counts_changed_failures():
    assert ui.run_result(run(labels={"new": 1, "changed": 2, "baseline": 3})) == "1 new · 2 changed · 3 baseline"


def test_explain_groups_view_and_report_reasons():
    sel = {"specs": ["/base:TestReports", "/sale:TestForm", "/sale:TestTour"], "selected_classes": 3,
           "total_classes": 300, "coverage": 0.01, "additive": {},
           "reasons": {"/base:TestReports": ["renders every report; changed: psae_x/r.xml: report_x"],
                       "/sale:TestForm": ["opens a form or runs a browser on sale.order, view changed in "
                                          "psae_x/views/sale.xml: view v1"],
                       "/sale:TestTour": ["opens a form or runs a browser on sale.order, view changed in "
                                          "psae_x/views/sale.xml: view v1"]}}
    lines = squash(render(ui.render_explain, {"run_id": 9, "mode": "fast", "tags_spec": "…", "selection": sel},
                          show_all=False))
    assert "forms and tours on changed views 2" in lines
    assert "sale.order 2 ← psae_x/views/sale.xml: view v1" in lines
    assert "standard checks TestReports (reports)" in lines


FAIL_FLAKY = {**FAIL_NEW, "id": 349, "klass": "TestTour", "message": "tour timed out", "label": "flaky"}


def test_flaky_failures_are_counted_and_collapsed():
    lines = squash(render(ui.render_run, run(labels={"new": 1, "flaky": 1}), [FAIL_NEW, FAIL_FLAKY], now=NOW))
    assert lines[0].startswith("✗ run 42 failed in 6m40s (1 yours, 1 flaky) ·")
    assert "flaky (failed, then passed on a retry) 1 · odoo-ci failures 42 --label flaky" in lines
    only = squash(render(ui.render_run, run(labels={"flaky": 2}), [FAIL_FLAKY], now=NOW))
    assert only[0].startswith("✗ run 42 failed in 6m40s (0 yours, 2 flaky) ·")
    assert "✓ nothing of yours failed: every failure also fails on the base branch or passed on a retry" in only
    detail = render(ui.render_failure, FAIL_FLAKY, root=None)
    assert "flaky: failed, then passed when retried on a fresh database" in detail
    assert ui.run_result(run(labels={"new": 1, "flaky": 2})) == "1 new · 2 flaky"


def test_a_run_with_only_warnings_does_not_read_zero_passed():
    assert ui.run_result(run(status="passed", counts={"warn": 3}, labels={}, log_warnings={"baseline": 3})) == \
        "3 warnings"


def test_the_results_table_shows_how_often_a_warning_was_logged():
    warn = {**FAIL_NEW, "id": 350, "status": "warn", "label": "new", "occurrences": 4, "duration": None,
            "test_id": "log:odoo.fields", "message": "Field a.b: unknown parameter"}
    assert "logged 4 times" in render(ui.render_results, [warn])


def test_explain_groups_traced_reasons():
    sel = {"specs": ["/sale:TestA", "/sale:TestB"], "selected_classes": 2, "total_classes": 100, "coverage": 0.02,
           "additive": {}, "reasons": {"/sale:TestA": ["ran SaleOrder.write, changed in psae_x/models/sale.py"],
                                       "/sale:TestB": ["ran SaleOrder.write, changed in psae_x/models/sale.py"]}}
    lines = squash(render(ui.render_explain, {"run_id": 9, "mode": "fast", "tags_spec": "…", "selection": sel},
                          show_all=False))
    assert "classes that ran a changed method 2" in lines
    assert "SaleOrder.write 2 ← psae_x/models/sale.py" in lines


FAIL_ODOO = {**FAIL_BASE, "id": 349, "klass": "TestBroken", "odoo_update": "odoo 36ae520f → 840e84e9"}


def test_a_baseline_failure_since_an_odoo_update_says_so():
    lines = render(ui.render_failure, FAIL_ODOO, root=None).splitlines()
    assert "  red on the base branch since the Odoo update (odoo 36ae520f → 840e84e9)" in lines
    assert "since the Odoo update" not in render(ui.render_failure, FAIL_BASE, root=None)


def test_the_summary_counts_failures_red_since_the_odoo_update():
    lines = squash(render(ui.render_run, run(labels={"new": 1, "baseline": 2}), [FAIL_NEW, FAIL_BASE, FAIL_ODOO],
                          now=NOW))
    assert ("not yours (baseline: also failing on the base branch) 2, 1 since the Odoo update "
            "· odoo-ci failures 42 --label baseline") in lines


def test_the_failure_list_marks_failures_red_since_the_odoo_update():
    lines = squash(render(ui.render_failures, [FAIL_ODOO, FAIL_BASE], run_id=42, show_baseline=True))
    assert any(line.startswith("✗ 349 ") and line.endswith("(red since the Odoo update)") for line in lines)
    assert not any(line.startswith("✗ 346 ") and "Odoo update" in line for line in lines)


def test_explain_shows_a_class_in_every_group_it_has_a_reason_for_and_the_dropped_specs():
    sel = {"specs": ["/sale:TestA", "/sale:TestM"], "selected_classes": 2, "total_classes": 100, "coverage": 0.02,
           "additive": {}, "dropped": {"/l10n_x:TestX": "its module is not installed"},
           "reasons": {"/sale:TestA": ["uses sale.order, changed in psae_x/models/sale.py: f",
                                       "opens a form or runs a browser on res.partner, view changed in psae_x/v.xml: v"],
                       "/sale:TestM": ["delegates to res.partner (_inherits), changed in psae_x/models/p.py: g"]}}
    lines = squash(render(ui.render_explain, {"run_id": 9, "mode": "fast", "tags_spec": "…", "selection": sel},
                          show_all=False))
    assert "classes using a changed model 2" in lines
    assert "res.partner 1 ← psae_x/models/p.py: g" in lines
    assert "forms and tours on changed views 1" in lines
    assert "dropped /l10n_x:TestX (its module is not installed)" in lines
    assert ui.reason_rule("delegates to res.partner (_inherits), changed in x") == "model"


SLOWER = {"test_id": "odoo.addons.sale.tests.test_sale.TestSale.test_x", "module": "sale", "klass": "TestSale",
          "method": "test_x", "queries": 498, "base_queries": 312}


def test_render_run_lists_slower_tests_after_the_labels():
    lines = squash(render(ui.render_run, run(slower=[SLOWER]), [FAIL_NEW, FAIL_BASE], now=NOW))
    head = "1 test ran more SQL queries than on the base branch (×1.1 and +20 or more) · odoo-ci status 42 --json"
    assert lines.index(head) > lines.index("yours (new) 1")
    assert lines[lines.index(head) + 1] == "sale:TestSale.test_x 312 → 498 queries (+186)"
    assert lines[-1].startswith("next:")


def test_render_run_says_nothing_without_slower_tests():
    for slower in (None, []):
        assert "SQL queries" not in render(ui.render_run, run(slower=slower), [FAIL_NEW], now=NOW)


def test_run_result_keeps_the_pass_count_beside_slower_tests():
    assert ui.run_result(run(status="passed", counts={"pass": 40}, labels={}, slower=[SLOWER, SLOWER])) == \
        "40 passed · 2 slower tests"
    assert ui.run_result(run(labels={"new": 1}, slower=[SLOWER])) == "1 new · 1 slower test"


def test_sources_view_shows_a_running_or_interrupted_fetch():
    base = {"versions": {}, "last_fetch": None, "last_fetch_results": {}}
    states = {"18.0/odoo": "ok", "18.0/enterprise": "failed", "18.0/design-themes": "fetching"}
    sources = {k: {"state": s, "error": None, "seconds": None} for k, s in states.items()}
    running = {"id": 1, "state": "running", "started_at": NOW - 60, "sources": sources}
    assert "fetch running: 2 of 3 done (started 1 min ago)" in squash(
        render(ui.render_sources, {**base, "fetch": running}, now=NOW))
    interrupted = {**running, "state": "interrupted"}
    assert "odoo-ci sources fetch" in render(ui.render_sources, {**base, "fetch": interrupted}, now=NOW)
    assert render(ui.render_sources, {**base, "fetch": None}, now=NOW) == render(ui.render_sources, base, now=NOW)
    finished = {**running, "state": "finished"}
    assert render(ui.render_sources, {**base, "fetch": finished}, now=NOW) == render(ui.render_sources, base, now=NOW)


def test_fetch_source_and_summary_lines():
    ok = {"state": "ok", "error": None, "seconds": 42.0}
    assert squash(render(ui.render_fetch_source, "18.0/odoo", ok)) == ["18.0/odoo ok (42 s)"]
    failed = {"state": "failed", "error": "Permission denied", "seconds": 1.0}
    assert squash(render(ui.render_fetch_source, "18.0/enterprise", failed)) == [
        "18.0/enterprise failed: Permission denied"]
    timeout = {"state": "timed out", "error": "timed out after 15 min", "seconds": 900.0}
    assert squash(render(ui.render_fetch_source, "18.0/odoo", timeout)) == [
        "18.0/odoo timed out: timed out after 15 min"]
    job = {"state": "finished", "sources": {"a": ok, "b": ok, "c": ok, "d": ok, "e": failed}}
    assert squash(render(ui.render_fetch_summary, job)) == ["5 sources: 4 ok, 1 failed"]
    job = {"state": "interrupted", "sources": {"a": ok}}
    assert "the fetch was interrupted (the daemon restarted): odoo-ci sources fetch" in squash(
        render(ui.render_fetch_summary, job))[-1]


def plan_for(version="18.0", venv=Path("/home/x/venv"), notes=(), enterprise=True):
    def choice(kind, path, remote):
        return discovery.Choice(discovery.Source(Checkout(kind, version, Path(path), Path("/home/x"), 0),
                                                 remote, True, True), (), False)

    return discovery.VersionPlan(version, choice("odoo", "/home/x/odoo", "odoo"),
                                 choice("enterprise", "/home/x/enterprise", "origin") if enterprise else None,
                                 None, venv, list(notes))


def test_render_discovery_shows_each_pick_and_its_notes(monkeypatch):
    monkeypatch.setenv("HOME", "/home/x")
    plans = {"18.0": plan_for(notes=[("several odoo 18.0 checkouts, using /a", True), ("also found: /b", False)]),
             "17.0": plan_for("17.0", venv=None, enterprise=False, notes=[("no venv for 17.0: run it", True)])}
    skipped = [Skipped("enterprise", Path("/home/x/e"), "version unknown"),
               Skipped("odoo", Path("/home/x/o15"), "Odoo 15.0 is not supported", unsupported=True)]
    out = render(ui.render_discovery, discovery.Discovery(plans, skipped))
    assert out.splitlines() == [
        "✓ 18.0  odoo ~/odoo (odoo/18.0) · enterprise ~/enterprise (origin/18.0) · venv ~/venv",
        "    several odoo 18.0 checkouts, using /a",
        "    also found: /b",
        "! 17.0  odoo ~/odoo (odoo/17.0)",
        "    no venv for 17.0: run it",
        "! enterprise at ~/e: version unknown: skipped",
        "! odoo at ~/o15: Odoo 15.0 is not supported: skipped",
    ]


def test_held_text_forms():
    import datetime as dt

    last = dt.datetime(2026, 12, 7, 16, 10).timestamp()  # noqa: DTZ001 - local time, as the clock shown
    kw = {"hours": (20 * 60, 7 * 60), "idle_minutes": 30, "min_gb": 6, "available_gb": 4.1,
          "last_active": last, "now": last + 60}

    assert ui.held_text({"held": "background_hours"}, **kw) == \
        "waiting · background hours 20:00–07:00 (starts 20:00)"
    assert ui.held_text({"held": "background_idle_minutes"}, **kw) == "waiting · 30 min after your last run (~16:40)"
    assert ui.held_text({"held": "background_idle_minutes"}, **{**kw, "last_active": None}) == \
        "waiting · 30 min after your last run"  # the foreground lane is busy: when is not known yet
    assert ui.held_text({"held": "memory"}, **kw) == "waiting · memory: 4.1 GB available, needs 6 GB"
    assert ui.held_text({"held": "memory"}, **{**kw, "available_gb": None}) == "waiting · memory: needs 6 GB"
    assert ui.held_text({"held": "foreground_busy"}, **kw) == "waiting · your runs first (browser retry)"
    assert ui.held_text({"held": None}, **kw) == ""


def test_remaining_text_from_the_previous_baseline():
    reference = {"counts": {"pass": 1700, "fail": 100}}
    current = {"status": "running", "counts": {"pass": 600}, "started_at": NOW - 1200}

    assert ui.remaining_text(current, reference, NOW) == "about 40 min left"
    assert ui.remaining_text({**current, "counts": {}}, reference, NOW) is None
    assert ui.remaining_text(current, None, NOW) is None
    assert ui.remaining_text({**current, "counts": {"pass": 1800}}, reference, NOW) == "about 1 min left"


def test_run_list_marks_background_runs():
    runs = [run(id=43, mode="baseline", status="queued", lane="background", held="memory", counts={}, labels={}),
            run(id=42, mode="baseline", status="running", lane="background", phase="tests", counts={"pass": 3}),
            run(id=41, mode="baseline", status="passed", lane="foreground", counts={"pass": 3}, labels={})]

    lines = render(ui.render_runs, runs, now=NOW, held=lambda r: f"waiting · held by {r['held']}").splitlines()

    assert lines[2].split()[4:7] == ["baseline", "bg", "queued"] and lines[2].endswith("waiting · held by memory")
    assert lines[3].split()[4:7] == ["baseline", "bg", "running"]
    assert lines[4].split()[4:6] == ["baseline", "passed"]  # a manual baseline runs in the foreground


def test_baseline_status_shows_the_pending_runs_lane_and_why_it_waits():
    data = {"project": "psae-acme", "base_ref": "origin/staging", "base_sha": "a" * 40, "baseline": None,
            "pending": {"id": 9, "status": "queued", "lane": "background", "held": "background_hours",
                        "queue": {"ahead": 0, "running": None}}}

    out = render(ui.render_baseline, data, now=NOW, held=lambda r: "waiting · background hours 20:00–07:00")

    assert "pending: run 9 queued · background · waiting · background hours 20:00–07:00" in out
