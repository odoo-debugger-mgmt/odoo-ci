"""Low priority for the background lane's processes (spec 2026-11-11-two-lanes, "Process priority")."""
from __future__ import annotations

import shutil

OOM_SCORE_ADJ = "1000"  # a background process is the first the kernel kills when memory runs out


def low_priority_prefix(which=shutil.which) -> list[str]:
    """`nice -n 19 ionice -c3`: a background lane's process (and Chrome, its child) gets CPU and disk only
    when nothing else wants them. ionice only acts under the BFQ I/O scheduler; without it, nice alone."""
    return ["nice", "-n", "19", *(["ionice", "-c3"] if which("ionice") else [])]
