from pathlib import Path

from odoo_ci.fingerprint import clean, fingerprint, last_line, result_fingerprint, same_failure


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


def py_warning(root, header_line, test, caller_line):
    """A py.warnings record as Odoo logs it (odoo/netsvc.py showwarning_with_traceback): the header,
    then the stack up to the warning, which names the test that triggered it (run 42 of a client)."""
    return (f"{root}/stock_reserve/model/stock_reserve.py:{header_line}: DeprecationWarning: "
            "check_access_rule() is deprecated\n"
            '  File "/home/u/odoo/odoo/tests/case.py", line 184, in _callTestMethod\n'
            "    method()\n"
            f'  File "{root}/stock_reserve/tests/test_stock_reserve.py", line 44, in {test}\n'
            "    reservation_1 = self._create_stock_reservation(6)\n"
            f'  File "{root}/stock_reserve/model/stock_reserve.py", line {caller_line}, in get_location_from_ref\n'
            '    location.check_access_rule("read")\n')


def test_a_python_warning_has_one_fingerprint_whichever_test_triggers_it_and_wherever_its_line_moved():
    base = py_warning("/home/u/.local/share/odoo-ci/trees/7f3a", 53, "test_cron_release", 53)
    branch = py_warning("/home/u/Dev/custom/psae-thg", 57, "test_cron_reserve", 57)

    assert result_fingerprint("log:py.warnings", branch, None) == \
        result_fingerprint("log:py.warnings", base, None)
    other = branch.replace("check_access_rule() is deprecated", "name_get() is deprecated")
    assert result_fingerprint("log:py.warnings", other, None) != \
        result_fingerprint("log:py.warnings", base, None)


def test_paths_under_configured_roots_lose_their_directories():
    from odoo_ci.fingerprint import add_filesystem_roots

    message = 'bad value in "/workspaces/acme/odoo/addons/x.py" and route /web/content/5'
    assert clean(message) == message  # /workspaces is not a known root
    add_filesystem_roots([Path("/workspaces/acme"), Path("relative/dir")])
    assert clean(message) == 'bad value in "x.py" and route /web/content/5'


def test_load_config_registers_its_paths(tmp_path):
    from odoo_ci.config import load_config

    path = tmp_path / "config.toml"
    path.write_text('[general]\ndata_dir = "/dataroot/ci"\n'
                    '[versions."18.0"]\nvenv = "/venvroot/v18"\n[versions."18.0".sources.odoo]\npath = "/srcroot/odoo"\n')
    load_config(path)
    assert clean('at "/dataroot/ci/src/odoo@1/x.py" "/venvroot/v18/lib/y.py" "/srcroot/odoo/z.py"') == 'at "x.py" "y.py" "z.py"'


def test_a_configured_path_does_not_make_its_first_directory_a_root():
    from odoo_ci.fingerprint import add_filesystem_roots

    add_filesystem_roots([Path("/odoo/src")])  # sources in a devcontainer
    assert clean("/odoo/src/addons/sale/models/x.py") == "x.py"
    assert clean("tour failed at /odoo/action-12/5") == "tour failed at /odoo/action-12/5"  # an Odoo 17.2+ route


def test_warnings_naming_processes_have_one_fingerprint_across_runs():
    a = clean("Killing chrome descendants-or-self of 4242: 2 remaining\n- chrome (zombie)")
    b = clean("Killing chrome descendants-or-self of 977: 1 remaining\n- chrome (zombie)")
    assert a == b
    a = clean("A child process was found, terminating it: psutil.Process(pid=49, name='python', "
              "status='running', started='11:09:52')")
    b = clean("A child process was found, terminating it: psutil.Process(pid=7, name='python', "
              "status='running', started='09:01:02')")
    assert a == b and "name='python'" in a
    assert clean("A child process was found, pid is 123, process may hang") == \
        clean("A child process was found, pid is 9, process may hang")


SIGNUP = ('AssertionError: \'href="http://localhost:{port}/web/signup\' not found in \'<a href="http://localhost:8069'
          '/web/signup?db={db}&amp;token={token}&amp;redirect=%2Fmail%2Fview%3Fmodel%3Dproject.project%26res_id%3D{rid}">'
          '\' : The message link should contain the url to register to the portal')


def test_tokens_in_urls_are_cleaned():
    a = SIGNUP.format(port=18073, db="odooci_run_bd2c50ab_183_w4", rid=29,
                      token="Ad1M_GoAAAAArWWLlNrsJm7-vZFUKfrSNWyYxmJFr2iHGkayxvthcFFbNDUyLCBbXSwgbnVsbCwgInNpZ251cCJd")
    b = SIGNUP.format(port=18070, db="odooci_run_bd2c50ab_185_w1", rid=29,
                      token="AfVP_GoAAAAAPj0TGMDkXS1GgfDyeRww4qD9_axGpUVxyTDZJSU_JpFbNTIsIFtdLCBudWxsLCAic2lnbnVwIl0")
    assert fingerprint(a) == fingerprint(b)
    assert clean("/my/orders/5?access_token=0f3a9c&x=1") == "/my/orders/5?access_token=?&x=1"


def test_the_same_failure_of_one_test_ignores_record_ids_in_urls():
    """Record ids depend on which tests ran before in the same database (a basecheck runs fewer than
    a full run): in a URL they say nothing about the error. Elsewhere they stay."""
    a = SIGNUP.format(port=18073, db="odooci_run_x_183_w4", token="Ad1M_GoAAAAArWWLlNrsJm7", rid=29)
    b = SIGNUP.format(port=18070, db="odooci_run_x_185_w1", token="AfVP_GoAAAAAPj0TGMDkXS1", rid=10)
    assert fingerprint(a) != fingerprint(b) and same_failure(a, b)
    assert not same_failure("res.partner(1,) is locked", "res.partner(2,) is locked")
    assert not same_failure("AssertionError: 1 != 2", "AssertionError: 5 != 7")
    assert not same_failure("see http://x/web?id=1 boom", "see http://x/web?id=1 bang")
    assert not same_failure(None, "boom") and same_failure(None, None)
