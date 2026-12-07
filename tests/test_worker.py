import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from odoo_ci.config import PostgresConfig
from odoo_ci.odoo_cmd import OdooEnv
from odoo_ci.worker import install_command, run_odoo, stray_tracebacks, tail_lines

FAKE_BOOTSTRAP = r'''
import argparse, json, os, sys, time
print("ODOO_RUNBOT=" + os.environ.get("ODOO_RUNBOT", ""), flush=True)
print("ODOOCI_TRACE_ROOTS=" + os.environ.get("ODOOCI_TRACE_ROOTS", ""), flush=True)
parser = argparse.ArgumentParser()
parser.add_argument("--odoo-src")
parser.add_argument("--events")
ns, rest = parser.parse_known_args()
with open(ns.events, "a") as f:
    def emit(**e):
        f.write(json.dumps(e) + "\n"); f.flush()
    emit(event="start", test="t1")
    emit(event="result", test="t1", status="pass")
    emit(event="start", test="t2")
    f.write('{"event": "result", "test": "t2", '); f.flush()
    time.sleep(0.5)
    f.write('"status": "fail"}\n'); f.flush()
    if "--hang" in rest:
        emit(event="start", test="t3")
        time.sleep(600)
    emit(event="exit", code=3)
sys.exit(3)
'''


@pytest.fixture
def fake(tmp_path):
    path = tmp_path / "fake_bootstrap.py"
    path.write_text(FAKE_BOOTSTRAP)
    return path


def env(tmp_path):
    return OdooEnv(python=Path(sys.executable), odoo_src=tmp_path, addons_path=[], data_dir=tmp_path,
                   pg=PostgresConfig(), version="18.0", demo=None)


def run(tmp_path, fake, args, **kw):
    seen = []
    kw.setdefault("cancel", threading.Event())
    kw.setdefault("timeout", 30)
    result = run_odoo(env(tmp_path), args, tmp_path / "events", on_event=seen.append,
                      stdout=tmp_path / "out", bootstrap=fake, **kw)
    return result, seen


def test_streams_events_including_lines_written_in_two_chunks(tmp_path, fake):
    result, seen = run(tmp_path, fake, [])
    assert result.returncode == 3 and not result.timed_out and not result.cancelled
    assert result.unfinished == []
    assert [(e["event"], e.get("test"), e.get("status")) for e in seen] == [
        ("start", "t1", None), ("result", "t1", "pass"), ("start", "t2", None),
        ("result", "t2", "fail"), ("exit", None, None)]


def test_timeout_kills_the_process_and_reports_the_unfinished_test(tmp_path, fake):
    t0 = time.monotonic()
    result, _ = run(tmp_path, fake, ["--hang"], timeout=2)
    assert result.timed_out and result.unfinished == ["t3"]
    assert time.monotonic() - t0 < 20


def test_cancel_kills_the_process(tmp_path, fake):
    cancel = threading.Event()
    threading.Timer(1.5, cancel.set).start()
    result, _ = run(tmp_path, fake, ["--hang"], cancel=cancel, timeout=60)
    assert result.cancelled and result.unfinished == ["t3"]


def test_odoo_runs_with_runbots_environment_marker(tmp_path, fake):
    run(tmp_path, fake, [])
    assert "ODOO_RUNBOT=1" in (tmp_path / "out").read_text()


def test_tail_lines(tmp_path):
    path = tmp_path / "log"
    path.write_text("\n".join(str(i) for i in range(100)))
    assert tail_lines(path, 3) == "97\n98\n99"
    assert tail_lines(tmp_path / "missing", 3) == ""


def test_install_command_uses_pip_only_when_the_venv_has_it(tmp_path):
    bin_dir = tmp_path / "venv" / "bin"
    bin_dir.mkdir(parents=True)
    python = bin_dir / "python"
    assert install_command(python, ["websocket-client", "setuptools<81"]) == \
        f"uv pip install --python {python} websocket-client 'setuptools<81'"
    (bin_dir / "pip").write_text("")
    assert install_command(python, ["websocket-client"]) == f"{python} -m pip install websocket-client"


STRAY = """Starting Odoo
Exception in thread Thread-1 (_boom):
Traceback (most recent call last):
  File "/usr/lib/python3.12/threading.py", line 1075, in _bootstrap_inner
    self.run()
    ^^^^^^^^^^
RuntimeError: first
some other output
Traceback (most recent call last):
  File "/a.py", line 1, in f
KeyError: 'x'

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "/a.py", line 3, in f
ValueError: second
done
"""


def test_stray_tracebacks_are_found_with_chained_ones_kept_together(tmp_path):
    out = tmp_path / "worker-0.out"
    out.write_text(STRAY)

    blocks = stray_tracebacks(out)

    assert [b.splitlines()[-1] for b in blocks] == ["RuntimeError: first", "ValueError: second"]
    assert [b.splitlines()[0] for b in blocks] == ["Exception in thread Thread-1 (_boom):",
                                                   "Traceback (most recent call last):"]  # see below
    assert "KeyError: 'x'" in blocks[1]
    assert stray_tracebacks(tmp_path / "missing.out") == []


CHAINED_DETAIL = """Exception in thread odoo.service.cron.cron0:
Traceback (most recent call last):
  File "/odoo/odoo/sql_db.py", line 354, in execute
    res = self._obj.execute(query, params)
psycopg2.errors.UniqueViolation: duplicate key value violates unique constraint "res_partner_ref_uniq"
DETAIL:  Key (ref)=(A1) already exists.


The above exception was the direct cause of the following exception:

Traceback (most recent call last):
  File "/odoo/odoo/models.py", line 9, in create
odoo.exceptions.ValidationError: The operation cannot be completed
DETAIL:  Key (ref)=(A1) already exists.
next output
"""


def test_a_chain_whose_message_spans_lines_stays_one_traceback(tmp_path):
    out = tmp_path / "worker-0.out"
    out.write_text(CHAINED_DETAIL)

    [block] = stray_tracebacks(out)

    lines = block.splitlines()
    assert lines[0] == "Exception in thread odoo.service.cron.cron0:"
    assert lines[-1] == "odoo.exceptions.ValidationError: The operation cannot be completed"
    assert "DETAIL:  Key (ref)=(A1) already exists." in lines[:-1]


def test_a_traceback_at_the_start_or_right_after_another_has_no_line_before(tmp_path):
    out = tmp_path / "worker-0.out"
    tb = 'Traceback (most recent call last):\n  File "/a.py", line {n}, in f\nKeyError: {n}\n'
    out.write_text(tb.format(n=1) + tb.format(n=2))

    blocks = stray_tracebacks(out)

    assert [b.splitlines()[0] for b in blocks] == ["Traceback (most recent call last):"] * 2
    assert [b.splitlines()[-1] for b in blocks] == ["KeyError: 1", "KeyError: 2"]


def test_extra_environment_reaches_odoo(tmp_path, fake):
    run(tmp_path, fake, [], extra_env={"ODOOCI_TRACE_ROOTS": "/repo/psae_x"})
    assert "ODOOCI_TRACE_ROOTS=/repo/psae_x" in (tmp_path / "out").read_text()


def test_stray_blocks_reads_the_events_next_to_the_out_file(tmp_path):
    from odoo_ci.worker import stray_blocks

    out = tmp_path / "worker-0.out"
    out.write_text('Traceback (most recent call last):\n  File "/a.py", line 1, in f\nKeyError: 1\n')
    hooked = "Exception in thread cron0:\nTraceback (most recent call last):\n  File \"/b.py\", line 2, in g\nValueError: 2"
    (tmp_path / "worker-0.events").write_text(
        '{"event": "start", "test": "t1"}\n'
        + json.dumps({"event": "stray", "traceback": hooked, "test": "t1"}) + "\n")

    assert stray_blocks(out) == [
        ('Traceback (most recent call last):\n  File "/a.py", line 1, in f\nKeyError: 1', None), (hooked, "t1")]
    assert stray_blocks(tmp_path / "missing.out") == []


def test_a_message_continued_right_before_the_next_traceback_is_not_its_header(tmp_path):
    out = tmp_path / "worker-0.out"
    out.write_text('Traceback (most recent call last):\n  File "/a.py", line 1, in f\n'
                   'psycopg2.errors.UniqueViolation: duplicate key\nDETAIL:  Key (ref)=(A1) already exists.\n'
                   'Traceback (most recent call last):\n  File "/b.py", line 2, in g\nKeyError: 2\n')

    blocks = stray_tracebacks(out)

    assert [b.splitlines()[0] for b in blocks] == ["Traceback (most recent call last):"] * 2


def test_pythons_header_right_after_a_traceback_starts_the_next_block(tmp_path):
    out = tmp_path / "worker-0.out"
    out.write_text('Traceback (most recent call last):\n  File "/a.py", line 1, in f\nKeyError: 1\n'
                   'Exception ignored in: <function C.__del__ at 0x7f>\n'
                   'Traceback (most recent call last):\n  File "/b.py", line 2, in __del__\nKeyError: 2\n')

    blocks = stray_tracebacks(out)

    assert [b.splitlines()[0] for b in blocks] == ["Traceback (most recent call last):",
                                                   "Exception ignored in: <function C.__del__ at 0x7f>"]


PRIORITY_BOOTSTRAP = r'''
import os, subprocess, sys
sys.path.insert(0, {bootstrap_dir!r})
import bootstrap  # the real one: stdlib only
bootstrap.apply_oom_score_adj()
ionice = subprocess.run(["ionice", "-p", str(os.getpid())], capture_output=True, text=True).stdout.strip()
with open("/proc/self/oom_score_adj") as f:
    print(f"nice={{os.nice(0)}} ionice={{ionice}} oom={{f.read().strip()}}", flush=True)
'''


@pytest.mark.skipif(not Path("/proc/self/oom_score_adj").exists(), reason="Linux only")
@pytest.mark.parametrize("low", [True, False])
def test_a_low_priority_process_is_niced_idle_and_first_to_be_killed(tmp_path, low):
    import shutil

    from odoo_ci.worker import BOOTSTRAP

    if not shutil.which("ionice"):
        pytest.skip("no ionice")
    stub = tmp_path / "priority_bootstrap.py"
    stub.write_text(PRIORITY_BOOTSTRAP.format(bootstrap_dir=str(BOOTSTRAP.parent)))
    run(tmp_path, stub, [], low_priority=low)

    line = (tmp_path / "out").read_text().strip().splitlines()[-1]
    before = Path("/proc/self/oom_score_adj").read_text().strip()
    if low:
        assert line == "nice=19 ionice=idle oom=1000"
    else:
        assert line.startswith(f"nice={os.nice(0)} ") and "idle" not in line and line.endswith(f"oom={before}")


def test_low_priority_prefix_without_ionice():
    from odoo_ci.worker import low_priority_prefix

    assert low_priority_prefix(which=lambda tool: f"/usr/bin/{tool}") == ["nice", "-n", "19", "ionice", "-c3"]
    assert low_priority_prefix(which=lambda tool: None if tool == "ionice" else f"/usr/bin/{tool}") == [
        "nice", "-n", "19"]
