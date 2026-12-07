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
