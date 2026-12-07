"""The background lane's memory gates (spec 2026-11-11-two-lanes, Q2): it starts a run, and each of its
Odoo processes, only with `min_gb` of MemAvailable; below `stop_gb` for `grace` seconds it cancels the run."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

MEMINFO = Path("/proc/meminfo")


def available_gb(path: Path = MEMINFO) -> float | None:
    """MemAvailable in GB (GiB, as `free -g` counts), or None when it cannot be read."""
    try:
        for line in path.read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024 ** 2  # kB
    except (OSError, ValueError, IndexError):
        return None
    return None


@dataclass
class MemoryGuard:
    min_gb: float  # background_min_available_gb: the start gate
    stop_gb: float  # background_stop_available_gb: the floor
    read: Callable[[], float | None] = field(default=available_gb)
    check_every: float = 10.0  # seconds between two looks at a closed start gate
    sample_every: float = 5.0  # seconds between two samples while a background run runs
    grace: float = 30.0  # seconds below the floor before the run is cancelled

    def ok_to_start(self) -> bool:
        reading = self.read()
        return reading is None or reading >= self.min_gb

    def low(self) -> float | None:
        """The reading when it is below the floor, else None."""
        reading = self.read()
        return reading if reading is not None and reading < self.stop_gb else None
