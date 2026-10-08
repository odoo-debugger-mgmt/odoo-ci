import io

from odoo_ci import ui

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
