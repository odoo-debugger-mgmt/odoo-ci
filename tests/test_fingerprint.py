from odoo_ci.fingerprint import clean, fingerprint, last_line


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
    assert clean(' File "/x/y/z.py", line 7 ') == 'File "z.py", line N'
    assert last_line("Traceback\n  File x\nKeyError: 'k'\n\n") == "KeyError: 'k'"
    assert last_line(None) == "" and fingerprint(None) == fingerprint("")
