import pytest

from odoo_ci.lanes import Lane, make_lanes
from odoo_ci.store import BACKGROUND, FOREGROUND
from tests.helpers import make_config


@pytest.mark.parametrize("workers", range(1, 9))
@pytest.mark.parametrize("background_workers", range(1, 9))
def test_lane_port_ranges_never_overlap(tmp_path, workers, background_workers):
    cfg = make_config(tmp_path, workers=workers, background_workers=min(background_workers, workers),
                      http_port_base=18069)
    lanes = make_lanes(cfg)
    fg, bg = lanes[FOREGROUND], lanes[BACKGROUND]
    assert not set(fg.ports()) & set(bg.ports())
    assert len(fg.ports()) == workers + 2 and len(bg.ports()) == bg.workers + 2
    for lane in (fg, bg):  # prepare, workers, at_install part, retry
        used = {lane.port(0), *(lane.port(i) for i in range(lane.workers)), lane.port(lane.workers),
                lane.port(lane.workers + 1)}
        assert used <= set(lane.ports())


def test_default_port_ranges(tmp_path):
    lanes = make_lanes(make_config(tmp_path, workers=5, background_workers=2, http_port_base=18069))
    assert (lanes[FOREGROUND].ports()[0], lanes[FOREGROUND].ports()[-1]) == (18069, 18075)
    assert (lanes[BACKGROUND].ports()[0], lanes[BACKGROUND].ports()[-1]) == (18076, 18079)


def test_background_lane_is_niced_with_a_longer_timeout(tmp_path):
    lanes = make_lanes(make_config(tmp_path, workers=5, background_workers=2))
    fg, bg = lanes[FOREGROUND], lanes[BACKGROUND]
    assert (fg.name, fg.workers, fg.niced, fg.timeout(3600)) == (FOREGROUND, 5, False, 3600)
    assert (bg.name, bg.workers, bg.niced, bg.timeout(3600)) == (BACKGROUND, 2, True, 4 * 3600)


def test_a_lane_without_hooks_holds_nothing_and_is_not_contended():
    lane = Lane(FOREGROUND, workers=1, http_port_base=1000)
    lane.wait(1, None, "process")  # no hold: returns at once
    assert lane.is_contended(1) is False


# --- scripts/measure_two_lanes.py (the user runs it against their daemon: only its API) ----------------


def measure_script():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "scripts" / "measure_two_lanes.py"
    spec = importlib.util.spec_from_file_location("measure_two_lanes", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeDaemon:
    def __init__(self, version="0.1.0", runs=(), phases=()):
        self.version, self.runs, self.phases, self.calls = version, list(runs), list(phases), []

    def call(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        if path == "/health":
            return {"version": self.version, "lanes": {"foreground": {"workers": 5}, "background": {"workers": 2}}}
        if path == "/projects":
            return {"projects": [{"id": 1, "root": "/repo"}]}
        if path == "/runs":
            return {"runs": self.runs}
        status, phase = self.phases.pop(0)
        return {"id": 7, "status": status, "phase": phase}


def test_the_measurement_refuses_a_daemon_of_another_version():
    from pathlib import Path

    _, _, refused = measure_script().preflight(FakeDaemon(version="0.0.9"), Path("/repo"), "0.1.0")

    assert refused and "0.0.9" in refused and "0.1.0" in refused


def test_the_measurement_refuses_when_a_baseline_is_pending():
    from pathlib import Path

    daemon = FakeDaemon(runs=[{"id": 4, "mode": "full", "status": "running"},
                              {"id": 3, "mode": "baseline", "status": "queued"}])

    _, _, refused = measure_script().preflight(daemon, Path("/repo"), "0.1.0")

    assert refused and "run 3" in refused
    assert all(method == "GET" for method, _, _ in daemon.calls)  # it asks, it changes nothing


def test_the_measurement_finds_the_project_through_the_api():
    from pathlib import Path

    health, project, refused = measure_script().preflight(FakeDaemon(runs=[{"id": 2, "mode": "baseline",
                                                                            "status": "passed"}]),
                                                          Path("/repo"), "0.1.0")

    assert refused is None and project["id"] == 1 and health["lanes"]["background"]["workers"] == 2


def test_beside_starts_the_full_run_once_the_baseline_runs_its_tests():
    script = measure_script()
    daemon = FakeDaemon(phases=[("queued", None), ("running", "template"), ("running", "prepare"),
                                ("running", "tests")])

    assert script.wait_for_tests(daemon, 7, timeout=10, poll=0) is None
    assert daemon.phases == []
    ended = FakeDaemon(phases=[("running", "prepare"), ("error", None)])
    assert "ended (error)" in script.wait_for_tests(ended, 7, timeout=10, poll=0)


def test_the_measurement_never_opens_the_daemons_store():
    import ast
    from pathlib import Path

    tree = ast.parse(Path(measure_script().__file__).read_text())
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module
                for alias in node.names if node.module.startswith("odoo_ci")}

    assert "Store" not in imported
