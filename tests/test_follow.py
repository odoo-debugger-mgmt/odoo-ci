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
        "selected 2 of 699 test classes (<1%) · why: odoo-ci explain 42",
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


def test_the_base_commit_is_shown_once_the_run_knows_it():
    states = [state(status="queued"),
              state(phase="template", base_sha="1a2b3c4d5e", dirty=1),
              state(status="passed", base_sha="1a2b3c4d5e", dirty=1, counts={"pass": 1}, finished_at=NOW)]
    _, lines = go(ScriptedClient(states))
    assert lines.count("base @ 1a2b3c4 · with uncommitted changes") == 1
    assert lines[0] == "run 42 · fast · psae-acme 18.0"
    _, known = go(ScriptedClient(states[2:]))  # `watch` on a run that already knows it: in the header
    assert known[0] == "run 42 · fast · psae-acme 18.0 · base @ 1a2b3c4 · with uncommitted changes"
    assert len(known) == 1


def test_the_labelling_run_is_preferred_over_a_background_baseline():
    runs = [{"id": 16, "mode": "baseline", "status": "queued", "args": {}},  # newest first
            {"id": 15, "mode": "basecheck", "status": "running", "args": {"from_run": 42}}]
    client = ScriptedClient([state(status="failed", labels={"unlabelled": 1}),
                             state(status="failed", labels={"new": 1})], runs)
    _, lines = go(client)
    assert "· checking 1 failure on the base branch (run 15 running) · Ctrl-C to skip" in lines


def ticking():
    now = [NOW]

    def clock():
        now[0] += 2.0
        return now[0]
    return clock


def test_base_branch_runs_are_never_waited_for_labels():
    client = ScriptedClient([state(mode="baseline", status="failed", labels={"unlabelled": 80})])
    go(client)
    assert client.calls == 1


def test_the_label_wait_stops_when_nothing_is_checking():
    client = ScriptedClient([state(status="failed", labels={"unlabelled": 1})], runs=[])
    buf = io.StringIO()
    follow.follow(client, 42, ui.make_console(buf, plain=True, width=200), sleep=lambda s: None,
                  clock=ticking())
    assert client.calls <= 4
