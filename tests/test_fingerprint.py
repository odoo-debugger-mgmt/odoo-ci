from odoo_ci.fingerprint import clean, fingerprint, last_line, result_fingerprint


def test_same_error_from_other_paths_lines_addresses_and_databases_has_one_fingerprint():
    a = fingerprint('bad value in "/home/a/runs/1/client/psae_x/models/x.py", line 12 '
                    "at 0x7f3a2b on odooci_run_1_w0",
                    'Traceback (most recent call last):\n  File "/a/b.py", line 3, in f\nValueError: boom')
    b = fingerprint('bad value in "/srv/sources/abc/psae_x/models/x.py", line 40 '
                    "at 0x55aa on odooci_run_2_w1",
                    'Traceback (most recent call last):\n  File "/c/d.py", line 9, in f\nValueError: boom')
    assert a == b and len(a) == 16


def test_other_messages_exceptions_and_record_ids_have_other_fingerprints():
    assert fingerprint("boom") != fingerprint("bang")
    request = "Exception during request handling."
    assert fingerprint(request, "Traceback ...\nValueError: a") != \
        fingerprint(request, "Traceback ...\nKeyError: 'b'")
    assert fingerprint("res.partner(1,) is locked") != fingerprint("res.partner(2,) is locked")


def test_clean_and_last_line():
    assert clean(' File "/home/y/z.py", line 7 ') == 'File "z.py", line N'
    assert last_line("Traceback\n  File x\nKeyError: 'k'\n\n") == "KeyError: 'k'"
    assert last_line(None) == "" and fingerprint(None) == fingerprint("")


def test_browser_errors_from_other_worker_ports_and_bundle_positions_have_one_fingerprint():
    stack = ("Tour odooci_tour failed at step 3\n"
             "    at run (http://{host}:{port}/web/assets/{bundle}/web.assets_tests.min.js:{line}:{col})")
    a = fingerprint(stack.format(host="127.0.0.1", port=8070, bundle="1a2b", line=12, col=3456))
    b = fingerprint(stack.format(host="127.0.0.1", port=8073, bundle="9f8e", line=40, col=17))
    c = fingerprint(stack.format(host="localhost", port=8069, bundle="1a2b", line=12, col=3456))
    d = fingerprint(stack.format(host="localhost", port=8072, bundle="1a2b", line=1, col=2))
    other_step = fingerprint(stack.replace("step 3", "step 4").format(
        host="127.0.0.1", port=8070, bundle="1a2b", line=12, col=3456))
    assert a == b and c == d and a != other_step


def test_request_routes_relative_paths_and_urls_keep_their_directories():
    assert fingerprint("GET /my/orders/5 failed") != fingerprint("GET /shop/cart/5 failed")
    assert fingerprint("bad request on /web/image/res.partner/3/avatar_128") != \
        fingerprint("bad request on /web/image/res.users/3/avatar_128")
    assert fingerprint("cannot load psae_x/data/a.xml") != fingerprint("cannot load psae_y/data/a.xml")
    assert clean("GET /my/orders/5 failed") == "GET /my/orders/5 failed"
    assert clean("see http://localhost:8069/odoo/sales/5") == "see http://localhost:P/odoo/sales/5"


def test_filesystem_paths_lose_their_directories_wherever_a_token_starts():
    for text, expected in [
        ("No such file or directory: '/tmp/odooci-1/a.pdf'", "No such file or directory: 'a.pdf'"),
        ('File "/home/u/src/abc/odoo/models.py"', 'File "models.py"'),
        ("PosixPath('/opt/odoo/addons/web/x.js')", "PosixPath('x.js')"),
        ("path=/srv/data/filestore/odooci_run_1/ab/abcd", "path=abcd"),
        ("loading /Users/me/odoo/a.xml", "loading a.xml"),
        ("[/var/lib/odoo/sessions/x]", "[x]"),
    ]:
        assert clean(text) == expected, text


def test_asset_bundle_ids_in_urls_are_cleaned():
    for unique in ("1a2b3c4", "12-1a2b3c4", "debug"):  # 17+, 16, debug assets
        assert clean(f"GET /web/assets/{unique}/web.assets_tests.min.js") == \
            "GET /web/assets/?/web.assets_tests.min.js"


def test_a_stored_result_fingerprint_ignores_the_repeat_count_of_a_stray_traceback():
    tb = 'Traceback (most recent call last):\n  File "/home/a.py", line 1, in f\nRuntimeError: boom'
    assert result_fingerprint("stderr", "RuntimeError: boom (printed 3 times)", tb) == \
        fingerprint("RuntimeError: boom", tb)
    assert result_fingerprint("log:odoo.x", "boom", tb) == fingerprint("boom", tb)


def test_timestamps_and_dates_in_messages_are_cleaned():
    query = ("bad query: b'INSERT INTO \"res_config_settings\" (\"company_id\", \"create_date\") "
             "VALUES (1, \\'{ts}\\') RETURNING \"id\"'")
    a = fingerprint(query.format(ts="2026-10-14 13:44:15.520823"))
    b = fingerprint(query.format(ts="2026-10-15 09:01:02.000001"))
    assert a == b
    assert clean("on 2026-10-14T13:44:15 and 2026-10-14 13:44:15 or 2026-10-13") == \
        "on <ts> and <ts> or <date>"
    assert fingerprint("order 2026/5 failed") != fingerprint("order 2026/6 failed")  # not a date
