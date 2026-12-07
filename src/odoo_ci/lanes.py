"""The daemon's two lanes (spec 2026-11-11-two-lanes): what a run of each lane may use.

The foreground lane runs the user's runs with `workers` shards on ports from `http_port_base`; the
background lane runs the scheduler's baselines with `background_workers` niced shards on the ports after
the foreground range. A run uses `workers + 2` ports: prepare on `base`, worker i on `base + i`, the
at_install part on `base + len(shards)`, the browser retry on `base + len(shards) + 1`.
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from .config import Config
from .store import BACKGROUND, FOREGROUND

BACKGROUND_TIMEOUT_FACTOR = 4  # a niced shard may get almost no CPU for hours while foreground runs go on


@dataclass(frozen=True)
class Lane:
    name: str  # store.FOREGROUND / store.BACKGROUND
    workers: int
    http_port_base: int
    niced: bool = False  # nice 19, ionice -c3, oom_score_adj 1000
    timeout_factor: int = 1
    # set by the executor: `hold(run_id, cancel, step)` returns when the step ("process": an Odoo process,
    # "retry": the browser retry) may start, or once `cancel` is set; `contended(run_id)`: the run ran
    # beside a foreground run (its browser failures may come from CPU starvation)
    hold: Callable[[int, threading.Event, str], None] | None = field(default=None, compare=False)
    contended: Callable[[int], bool] | None = field(default=None, compare=False)

    def port(self, offset: int) -> int:
        return self.http_port_base + offset

    def ports(self) -> range:
        return range(self.http_port_base, self.http_port_base + self.workers + 2)

    def timeout(self, run_timeout: int) -> int:
        return run_timeout * self.timeout_factor

    def wait(self, run_id: int, cancel: threading.Event | None, step: str) -> None:
        if self.hold is not None:
            self.hold(run_id, cancel, step)

    def is_contended(self, run_id: int) -> bool:
        return bool(self.contended(run_id)) if self.contended is not None else False


def make_lanes(cfg: Config) -> dict[str, Lane]:
    background_workers = max(1, min(cfg.background_workers, cfg.workers))
    return {FOREGROUND: Lane(FOREGROUND, cfg.workers, cfg.http_port_base),
            BACKGROUND: Lane(BACKGROUND, background_workers, cfg.http_port_base + cfg.workers + 2, niced=True,
                             timeout_factor=BACKGROUND_TIMEOUT_FACTOR)}
