from odoo_ci.memory import MemoryGuard, available_gb


def test_available_gb_reads_meminfo(tmp_path):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       32000000 kB\nMemFree:         1000000 kB\nMemAvailable:    9332326 kB\n")

    assert round(available_gb(meminfo), 1) == 8.9
    assert available_gb(tmp_path / "missing") is None
    (tmp_path / "old").write_text("MemTotal: 1 kB\n")
    assert available_gb(tmp_path / "old") is None  # kernels before 3.14 have no MemAvailable


def test_the_guard_compares_the_reading_with_its_two_floors():
    readings = iter([7.0, 5.0, None, 1.6, 2.5])
    guard = MemoryGuard(6, 2, read=lambda: next(readings))

    assert guard.ok_to_start() is True
    assert guard.ok_to_start() is False
    assert guard.ok_to_start() is True  # no reading: no gate
    assert guard.low() == 1.6
    assert guard.low() is None
