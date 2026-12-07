import dataclasses
import shutil
import threading
import time

import pytest

from odoo_ci.config import PostgresConfig
from odoo_ci.errors import TemplateError
from odoo_ci.gitutil import content_key, merge_base
from odoo_ci.manifest import scan_addons
from odoo_ci.odoo_cmd import build_odoo_env
from odoo_ci.pgdb import PgAdmin, namespace
from odoo_ci.project import resolve_project
from odoo_ci.scope import client_modules, compute_scope
from odoo_ci.sources import SourceManager
from odoo_ci.store import Store
from odoo_ci.templates import TemplateManager, install_error, install_warnings, template_key, tree_key
from tests.helpers import make_config


def test_template_key_is_stable_and_sensitive():
    base = dict(version="18.0", shas={"odoo": "a", "enterprise": "b"}, content_key="c",
                scope=["base", "sale"], demo=None)
    key = template_key(**base)
    assert key == template_key(**{**base, "scope": ["sale", "base"],
                                  "shas": {"enterprise": "b", "odoo": "a"}})
    for change in ({"shas": {"odoo": "z", "enterprise": "b"}}, {"content_key": "d"},
                   {"scope": ["base"]}, {"demo": False}, {"version": "17.0"}):
        assert template_key(**{**base, **change}) != key
    assert key == "05fe8d5ae364a9da"  # base keys never change: existing templates stay valid
    assert template_key(**base, kind="head") != key


class FakeSources:
    def __init__(self):
        self.kept = None

    def gc(self, keep):
        self.kept = keep
        return []


@pytest.mark.pg
def test_gc_keeps_most_recently_used_templates(tmp_path):
    cfg = make_config(tmp_path / "data", max_templates=2)
    store = Store(tmp_path / "s.sqlite")
    pg = PgAdmin(PostgresConfig(), cfg.data_dir / "odoo")
    sources = FakeSources()
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    names = [f"odooci_tpl_gctest{i}" for i in range(4)]
    try:
        for i, name in enumerate(names):
            pg.create_empty(name)
            store.put_template(f"gctest{i}", name, pid, "ready", installed=["base"],
                               snapshot={"odoo": f"/src/odoo@{i}"}, tree=f"/trees/t@{i}")
            time.sleep(0.01)
        for i in (3, 1):  # most recent last
            store.touch_template(f"gctest{i}")
            time.sleep(0.01)

        dropped = TemplateManager(cfg, store, pg, sources).gc()

        assert sorted(dropped) == [names[0], names[2]]
        assert pg.exists(names[1]) and pg.exists(names[3]) and not pg.exists(names[0])
        assert {t["key"] for t in store.list_templates()} == {"gctest1", "gctest3"}
        assert {str(p) for p in sources.kept} == {"/src/odoo@1", "/src/odoo@3", "/trees/t@1", "/trees/t@3"}
    finally:
        for name in names:
            pg.drop(name)


def prepare(odoo_cfg, repo, tmp_path):
    store = Store(tmp_path / "s.sqlite")
    pg = PgAdmin(odoo_cfg.postgres, odoo_cfg.data_dir / "odoo")
    sources = SourceManager(odoo_cfg)
    project = resolve_project(repo, odoo_cfg)
    snapshot = sources.current(project.version)
    base = merge_base(repo, "HEAD", project.base_ref)
    tree, _ = sources.export_client_tree(project, base)
    env = build_odoo_env(odoo_cfg, project, snapshot, tree)
    roots = client_modules(tree)
    kwargs = dict(project_id=store.upsert_project(repo, repo.name, project.version), env=env,
                  snapshot=snapshot, content_key=content_key(repo, base), tree=tree, roots=roots,
                  scope=compute_scope(roots, scan_addons(env.scan_dirs())), logdir=tmp_path,
                  cancel=threading.Event())
    return TemplateManager(odoo_cfg, store, pg, sources), store, pg, kwargs


@pytest.mark.odoo
@pytest.mark.pg
def test_template_is_built_once_then_reused(odoo_cfg, client_repo, tmp_path):
    tm, store, pg, kwargs = prepare(odoo_cfg, client_repo, tmp_path)
    first = tm.ensure(**kwargs)
    try:
        assert pg.exists(first.dbname)
        assert {"base", "odooci_fixture", "odooci_fixture_two"} <= set(first.installed)
        created = store.get_template(first.key)["created_at"]

        second = tm.ensure(**kwargs)

        assert second.dbname == first.dbname
        assert store.get_template(first.key)["created_at"] == created
        assert pg.list("odooci_tmp_") == []
    finally:
        pg.drop(first.dbname)
        store.delete_template(first.key)


@pytest.mark.odoo
@pytest.mark.pg
def test_failed_install_raises_and_leaves_no_database(odoo_cfg, client_repo, tmp_path):
    tm, store, pg, kwargs = prepare(odoo_cfg, client_repo, tmp_path)
    broken_tree = tmp_path / "broken-tree"
    shutil.copytree(kwargs["tree"], broken_tree)
    module = broken_tree / "odooci_broken"
    module.mkdir()
    (module / "__init__.py").write_text("")
    (module / "__manifest__.py").write_text(repr({
        "name": "broken", "version": "1.0", "depends": ["base"], "data": ["data.xml"],
        "license": "LGPL-3"}))
    (module / "data.xml").write_text(
        "<odoo><record id='x' model='res.partner'>"
        "<field name='no_such_field'>1</field></record></odoo>")
    env = dataclasses.replace(kwargs["env"], addons_path=[broken_tree, *kwargs["env"].addons_path[1:]])
    kwargs.update(env=env, tree=broken_tree, roots=["odooci_broken"], scope=["base", "odooci_broken"],
                  content_key="broken")

    with pytest.raises(TemplateError, match="odooci_broken"):
        tm.ensure(**kwargs)

    assert pg.list("odooci_tmp_") == []
    assert [t["status"] for t in store.list_templates()] == ["failed"]


def test_ensure_announces_a_build_only_when_it_builds(tmp_path, monkeypatch):
    """The run's phase says "building the template" only when one is built, not on a cache hit."""
    from types import SimpleNamespace

    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    pg = SimpleNamespace(exists=lambda name: True)
    tm = TemplateManager(make_config(tmp_path / "data"), store, pg, FakeSources())
    monkeypatch.setattr(tm, "_build", lambda key, *args: f"built {key}")
    kwargs = dict(project_id=pid, env=SimpleNamespace(version="18.0", demo=None),
                  snapshot=SimpleNamespace(shas=lambda: {"odoo": "a"}), content_key="c", tree=tmp_path,
                  roots=["m"], scope=["base", "m"], logdir=tmp_path, cancel=threading.Event())
    announced = []
    key = template_key("18.0", {"odoo": "a"}, "c", ["base", "m"], None)
    assert tm.ensure(**kwargs, on_build=lambda: announced.append(1)) == f"built {key}"
    assert announced == [1]

    store.put_template(key, "odooci_tpl_x", pid, "ready", installed=["base", "m"], snapshot={}, tree="/t")
    announced.clear()
    assert tm.ensure(**kwargs, on_build=lambda: announced.append(1)).dbname == "odooci_tpl_x"
    assert announced == []


def test_a_failed_install_names_its_first_error_not_an_info_traceback():
    events = [{"event": "log_error", "level": "INFO", "message": "Failed to render template: x"},
              {"event": "log_error", "level": "ERROR", "message": "inconsistent states\nmore"},
              {"event": "log_error", "level": "CRITICAL", "message": "later"}]

    assert install_error(events) == "inconsistent states"
    assert install_error(events[:1]) == "no error was logged"
    assert install_error([]) == "no error was logged"


def test_install_warnings_survive_a_traceback_logged_with_an_empty_message():
    events = [{"event": "log_error", "logger": "odoo.addons.x", "level": "INFO", "message": ""},
              {"event": "log_error", "logger": "odoo.sql_db", "level": "ERROR", "message": "bad\nquery"}]

    assert install_warnings(events) == ["the base install logged an error (odoo.addons.x): ",
                                        "the base install logged an error (odoo.sql_db): bad"]


STRAY = "Exception in thread x:\nTraceback (most recent call last):\n  File \"/a.py\", line 1, in f\nKeyError: 'k'"


def warning_event(logger, message):
    return {"event": "log_warning", "logger": logger, "level": "WARNING", "message": message, "traceback": None}


def test_install_warnings_report_stray_tracebacks_once_each():
    assert install_warnings([], [STRAY, STRAY]) == [
        "the base install printed a traceback (runbot's install build fails on it): KeyError: 'k'"]


def test_install_warnings_summarise_warning_lines():
    tracking = warning_event("odoo.fields", "Field a.b: unknown parameter 'tracking'\nmore")
    events = [tracking, tracking, warning_event("odoo.models", "")]

    assert install_warnings(events) == [
        "the base install logged 2 distinct WARNING lines (runbot's install build turns yellow); "
        "first: odoo.fields: Field a.b: unknown parameter 'tracking'"]
    assert install_warnings(events[:1]) == [
        "the base install logged 1 distinct WARNING line (runbot's install build turns yellow); "
        "first: odoo.fields: Field a.b: unknown parameter 'tracking'"]


def test_a_template_build_reports_its_warnings_and_printed_tracebacks(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from odoo_ci import templates
    from odoo_ci.worker import WorkerResult

    def fake_run_odoo(env, args, events, *, on_event, cancel, timeout, stdout, **kwargs):
        on_event(warning_event("odoo.fields", "Field a.b: unknown parameter 'tracking'"))
        stdout.write_text(STRAY + "\n")
        return WorkerResult(returncode=0)

    monkeypatch.setattr(templates, "run_odoo", fake_run_odoo)
    monkeypatch.setattr(templates, "odoo_args", lambda *a, **k: [])
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    pg = SimpleNamespace(drop=lambda name: None, installed_modules=lambda name: ["base", "m"],
                         rename=lambda a, b: None)
    tm = TemplateManager(make_config(tmp_path / "data"), store, pg, FakeSources())

    template = tm._build("k1", pid, SimpleNamespace(version="18.0", demo=None),
                         SimpleNamespace(revs={}), tmp_path, ["m"], tmp_path, threading.Event())

    assert template.warnings == [
        "the base install printed a traceback: KeyError: 'k' (runbot's install build shows it only as yellow: "
        "it also logged WARNING lines)",
        "the base install logged 1 distinct WARNING line (runbot's install build turns yellow); "
        "first: odoo.fields: Field a.b: unknown parameter 'tracking'"]


def test_with_warning_lines_printed_and_info_tracebacks_only_keep_the_build_yellow():
    # runbot checks tracebacks only in a build no WARNING made yellow (build_config._check_error)
    info = {"event": "log_error", "logger": "odoo.addons.mail", "level": "INFO",
            "message": "Failed to render template", "traceback": "Traceback ...\nValueError: x"}
    error = {"event": "log_error", "logger": "odoo.sql_db", "level": "ERROR", "message": "bad query",
             "traceback": None}
    warned = install_warnings([error, info, warning_event("odoo.fields", "Field a.b: unknown parameter")],
                              [STRAY])
    yellow = " (runbot's install build shows it only as yellow: it also logged WARNING lines)"
    assert warned[:3] == [
        "the base install logged an error (odoo.sql_db): bad query",
        "the base install logged an error (odoo.addons.mail): Failed to render template" + yellow,
        "the base install printed a traceback: KeyError: 'k'" + yellow]
    assert install_warnings([info], [STRAY]) == [
        "the base install logged an error (odoo.addons.mail): Failed to render template",
        "the base install printed a traceback (runbot's install build fails on it): KeyError: 'k'"]


def module(tree, name, files):
    (tree / name).mkdir(parents=True)
    (tree / name / "__manifest__.py").write_text("{'name': '%s'}" % name)
    for rel, text in files.items():
        (tree / name / rel).parent.mkdir(parents=True, exist_ok=True)
        (tree / name / rel).write_text(text)


def test_tree_key_follows_module_files_only(tmp_path):
    tree = tmp_path / "repo"
    module(tree, "a", {"models.py": "x = 1"})
    module(tree, "b", {"models.py": "y = 1"})
    (tree / "README").write_text("hello")
    index = scan_addons([tree])
    key = lambda: tree_key(tree, ["a"], index)
    first = key()

    (tree / "README").write_text("changed")
    (tree / "a" / "__pycache__").mkdir()
    (tree / "a" / "__pycache__" / "m.cpython-312.pyc").write_bytes(b"x")
    (tree / "b" / "models.py").write_text("y = 2")  # not in roots
    assert key() == first

    (tree / "a" / "models.py").write_text("x = 2")
    second = key()
    assert second != first
    (tree / "a" / "data").mkdir()
    (tree / "a" / "data" / "x.xml").write_text("<odoo/>")
    assert key() != second
    assert len(first) == 16


def test_gc_keeps_base_and_head_templates_apart(tmp_path):
    from types import SimpleNamespace

    cfg = make_config(tmp_path / "data", max_templates=2)
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    dropped: list[str] = []
    pg = SimpleNamespace(drop=dropped.append)
    for kind in (None, "head"):
        for i in range(3):  # oldest first
            store.put_template(f"{kind}{i}", f"odooci_tpl_{kind}{i}", pid, "ready", installed=["base"],
                               snapshot={}, tree="/t", kind=kind)
            time.sleep(0.01)

    TemplateManager(cfg, store, pg, FakeSources()).gc()

    assert sorted(dropped) == ["odooci_tpl_None0", "odooci_tpl_head0"]
    assert {t["key"] for t in store.list_templates()} == {"None1", "None2", "head1", "head2"}


def head_manager(tmp_path, monkeypatch, returncode=0):
    """A TemplateManager whose Odoo runs are faked: each build logs one warning and prints a traceback."""
    from types import SimpleNamespace

    from odoo_ci import templates
    from odoo_ci.worker import WorkerResult

    builds = []

    def fake_run_odoo(env, args, events, *, on_event, cancel, timeout, stdout, **kwargs):
        builds.append(args)
        on_event(warning_event("odoo.fields", "Field a.b: unknown parameter 'tracking'"))
        stdout.write_text(STRAY + "\n")
        return WorkerResult(returncode=returncode)

    monkeypatch.setattr(templates, "run_odoo", fake_run_odoo)
    monkeypatch.setattr(templates, "odoo_args", lambda env, **kw: ["-i", ",".join(kw["install"])])
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    pg = SimpleNamespace(drop=lambda name: None, installed_modules=lambda name: ["base", "m"],
                         rename=lambda a, b: None, exists=lambda name: True)
    tm = TemplateManager(make_config(tmp_path / "data"), store, pg, FakeSources())
    tree = tmp_path / "repo"
    module(tree, "m", {"models.py": "x = 1"})
    kwargs = dict(project_id=pid, env=SimpleNamespace(version="18.0", demo=None),
                  snapshot=SimpleNamespace(shas=lambda: {"odoo": "a"}, revs={}), tree=tree, roots=["m"],
                  scope=["base", "m"], index=scan_addons([tree]), logdir=tmp_path, cancel=threading.Event())
    return tm, store, kwargs, builds


def test_a_background_build_is_niced_with_the_lanes_timeout(tmp_path, monkeypatch):
    from odoo_ci import templates
    from odoo_ci.lanes import make_lanes
    from odoo_ci.worker import WorkerResult

    tm, _, kwargs, _ = head_manager(tmp_path, monkeypatch)
    seen = []
    monkeypatch.setattr(templates, "run_odoo", lambda env, args, events, **kw: seen.append(kw)
                        or WorkerResult(returncode=0))
    lanes = make_lanes(tm.cfg)

    tm.ensure_head(**kwargs, lane=lanes["background"])
    (kwargs["tree"] / "m" / "models.py").write_text("x = 2")  # another key
    tm.ensure_head(**kwargs, lane=lanes["foreground"])

    assert [(kw["low_priority"], kw["timeout"]) for kw in seen] == [(True, 4 * tm.cfg.run_timeout),
                                                                     (False, tm.cfg.run_timeout)]


def test_ensure_head_builds_once_and_keeps_its_events(tmp_path, monkeypatch):
    tm, store, kwargs, builds = head_manager(tmp_path, monkeypatch)
    announced = []

    first = tm.ensure_head(**kwargs, on_build=lambda: announced.append(1))
    second = tm.ensure_head(**kwargs, on_build=lambda: announced.append(1))

    assert builds == [["-i", "m"]] and announced == [1]
    assert first.dbname == second.dbname == f"odooci_tpl_{namespace(tm.cfg.data_dir)}_{first.key}"
    assert first.installed == ["base", "m"]
    assert first.events == second.events
    assert [e["logger"] for e in first.events["events"]] == ["odoo.fields"]
    assert first.events["strays"] == [STRAY] and first.events["log"] == str(tmp_path / "template.log")
    assert store.get_template(first.key)["kind"] == "head"


def test_a_failing_head_install_leaves_no_ready_template(tmp_path, monkeypatch):
    tm, store, kwargs, builds = head_manager(tmp_path, monkeypatch, returncode=255)

    head = tm.ensure_head(**kwargs)

    assert head.dbname is None and head.returncode == 255 and not head.timed_out
    assert head.events["strays"] == [STRAY]
    assert store.get_template(head.key)["status"] == "failed"
    tm.ensure_head(**kwargs)
    assert len(builds) == 2  # a failed install is built again


def test_the_head_key_covers_in_tree_modules_the_roots_depend_on(tmp_path, monkeypatch):
    tm, store, kwargs, builds = head_manager(tmp_path, monkeypatch)
    tree = kwargs["tree"]
    module(tree, "dep", {"models.py": "y = 1"})  # in the tree and in scope, not a root (submodules, `modules =`)
    kwargs = {**kwargs, "scope": ["base", "dep", "m"], "index": scan_addons([tree])}

    tm.ensure_head(**kwargs)
    (tree / "dep" / "models.py").write_text("y = 2")
    tm.ensure_head(**kwargs)

    assert len(builds) == 2


def base_manager(tmp_path, monkeypatch, affected_reasons):
    from types import SimpleNamespace

    from odoo_ci import templates
    from odoo_ci.worker import WorkerResult

    builds, dropped = [], []
    monkeypatch.setattr(templates, "run_odoo", lambda env, args, events, **kw: builds.append(args)
                        or WorkerResult(returncode=0))
    monkeypatch.setattr(templates, "odoo_args", lambda env, **kw: ["-i", ",".join(kw["install"])])
    monkeypatch.setattr(templates, "affected", lambda cfg, version, old, new, scope: affected_reasons)
    store = Store(tmp_path / "s.sqlite")
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    pg = SimpleNamespace(drop=dropped.append, installed_modules=lambda name: ["base", "m"],
                         rename=lambda a, b: None, exists=lambda name: True)
    tm = TemplateManager(make_config(tmp_path / "data", max_templates=1), store, pg, FakeSources())
    old_key = template_key("18.0", {"odoo": "a"}, "c", ["base", "m"], None)
    store.put_template(old_key, f"odooci_tpl_{old_key}", pid, "ready", installed=["base", "m"], snapshot={},
                       tree="/t", params={"version": "18.0", "shas": {"odoo": "a"}, "client": "c",
                                          "scope": ["base", "m"], "demo": None})
    kwargs = dict(project_id=pid, env=SimpleNamespace(version="18.0", demo=None),
                  snapshot=SimpleNamespace(shas=lambda: {"odoo": "b"}, revs={}), content_key="c", tree=tmp_path,
                  roots=["m"], scope=["base", "m"], logdir=tmp_path, cancel=threading.Event())
    return tm, store, kwargs, builds, dropped, old_key


def test_a_template_is_carried_over_when_the_update_misses_the_scope(tmp_path, monkeypatch):
    tm, store, kwargs, builds, dropped, old_key = base_manager(tmp_path, monkeypatch, [])

    template = tm.ensure(**kwargs)

    assert builds == [] and template.dbname == f"odooci_tpl_{old_key}"
    assert template.warnings and "carried over" in template.warnings[0]
    assert store.get_template(template.key)["carried_from"] == old_key


def test_a_template_is_rebuilt_when_the_update_touches_the_scope(tmp_path, monkeypatch):
    tm, store, kwargs, builds, dropped, old_key = base_manager(tmp_path, monkeypatch, ["odoo: m (x.py)"])

    template = tm.ensure(**kwargs)

    assert len(builds) == 1 and template.dbname != f"odooci_tpl_{old_key}"


def test_gc_keeps_a_database_another_row_uses(tmp_path, monkeypatch):
    tm, store, kwargs, builds, dropped, old_key = base_manager(tmp_path, monkeypatch, [])
    time.sleep(0.01)
    template = tm.ensure(**kwargs)  # carried: two rows, one database; max_templates is 1

    tm.gc()

    assert {t["key"] for t in store.list_templates()} == {template.key}
    assert dropped == []  # the old row went, its database stays: the carried row uses it


def test_a_template_is_rebuilt_when_the_update_touches_a_module_it_installed_outside_the_scope(tmp_path, monkeypatch):
    # account installs the company's l10n_* in a post-init hook: installed, not in the computed scope
    tm, store, kwargs, builds, dropped, old_key = base_manager(tmp_path, monkeypatch, [])
    from odoo_ci import templates
    monkeypatch.setattr(templates, "affected", lambda cfg, version, old, new, scope:
                        ["odoo: l10n_x (addons/l10n_x/data.xml)"] if "l10n_x" in scope else [])
    row = store.get_template(old_key)
    store.put_template(old_key, row["dbname"], row["project_id"], "ready", installed=["base", "m", "l10n_x"],
                       snapshot={}, tree="/t", params=row["params"])

    tm.ensure(**kwargs)

    assert len(builds) == 1


def build_manager(tmp_path, monkeypatch, odoo):
    """base_manager with `odoo(kw)` in place of the Odoo run (kw: run_odoo's keywords), no carry-over."""
    from odoo_ci import templates

    tm, store, kwargs, *_ = base_manager(tmp_path, monkeypatch, ["odoo: m (x.py)"])
    monkeypatch.setattr(templates, "run_odoo", lambda env, args, events, **kw: odoo(kw))
    return tm, store, kwargs


def in_thread(target, **kwargs):
    out = {}

    def run():
        try:
            out["value"] = target(**kwargs)
        except BaseException as e:  # noqa: BLE001 - handed to the test
            out["error"] = e

    thread = threading.Thread(target=run)
    thread.start()
    return thread, out


def test_two_threads_build_one_key_once(tmp_path, monkeypatch):
    from odoo_ci.worker import WorkerResult

    calls = []

    def odoo(kw):
        calls.append(kw)
        time.sleep(0.3)
        return WorkerResult(returncode=0)

    tm, _, kwargs = build_manager(tmp_path, monkeypatch, odoo)
    first, a = in_thread(tm.ensure, **{**kwargs, "cancel": threading.Event()})
    second, b = in_thread(tm.ensure, **{**kwargs, "cancel": threading.Event()})
    first.join(5)
    second.join(5)

    assert len(calls) == 1
    assert a["value"].dbname == b["value"].dbname


def test_a_run_waiting_for_a_build_that_fails_gets_the_failure(tmp_path, monkeypatch):
    """The same key installs the same modules: the waiter does not install them again to fail the same way."""
    from odoo_ci.errors import TemplateError
    from odoo_ci.worker import WorkerResult

    calls = []

    def odoo(kw):
        calls.append(kw)
        time.sleep(0.3)
        return WorkerResult(returncode=255)

    tm, _, kwargs = build_manager(tmp_path, monkeypatch, odoo)
    first, a = in_thread(tm.ensure, **{**kwargs, "cancel": threading.Event()})
    time.sleep(0.1)
    second, b = in_thread(tm.ensure, **{**kwargs, "cancel": threading.Event()})
    first.join(5)
    second.join(5)

    assert len(calls) == 1
    assert isinstance(a["error"], TemplateError) and isinstance(b["error"], TemplateError)
    assert str(b["error"]) == str(a["error"])
    with pytest.raises(TemplateError):  # a later run (not a waiter) tries again
        tm.ensure(**{**kwargs, "cancel": threading.Event()})
    assert len(calls) == 2


def test_a_run_waiting_for_a_head_install_that_fails_gets_the_failure(tmp_path, monkeypatch):
    tm, store, kwargs, builds = head_manager(tmp_path, monkeypatch, returncode=255)
    from odoo_ci import templates

    real = templates.run_odoo
    monkeypatch.setattr(templates, "run_odoo", lambda *a, **kw: (time.sleep(0.3), real(*a, **kw))[1])
    first, a = in_thread(tm.ensure_head, **{**kwargs, "cancel": threading.Event()})
    time.sleep(0.1)
    second, b = in_thread(tm.ensure_head, **{**kwargs, "cancel": threading.Event()})
    first.join(5)
    second.join(5)

    assert len(builds) == 1
    assert a["value"].dbname is None and b["value"].dbname is None and b["value"].returncode == 255


def test_different_keys_build_at_the_same_time(tmp_path, monkeypatch):
    from odoo_ci.worker import WorkerResult

    running, peak, lock = [0], [0], threading.Lock()

    def odoo(kw):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.3)
        with lock:
            running[0] -= 1
        return WorkerResult(returncode=0)

    tm, _, kwargs = build_manager(tmp_path, monkeypatch, odoo)
    first, _ = in_thread(tm.ensure, **{**kwargs, "content_key": "c1"})
    second, _ = in_thread(tm.ensure, **{**kwargs, "content_key": "c2"})
    first.join(5)
    second.join(5)

    assert peak[0] == 2


def blocking_background_odoo(calls, started, release=None):
    """A background build runs until stopped (then waits for `release`, if given); a foreground one at once."""
    from odoo_ci.worker import WorkerResult

    def odoo(kw):
        calls.append(kw["low_priority"])
        if not kw["low_priority"] or len(calls) > 1:  # only the first background build blocks
            return WorkerResult(returncode=0)
        started.set()
        deadline = time.monotonic() + 5
        while not kw["cancel"].is_set() and time.monotonic() < deadline:
            time.sleep(0.02)
        if release is not None:
            release.wait(5)
        return WorkerResult(returncode=None, cancelled=kw["cancel"].is_set())
    return odoo


def test_the_foreground_takes_a_background_build_over(tmp_path, monkeypatch):
    from odoo_ci.lanes import make_lanes

    calls, started = [], threading.Event()
    tm, _, kwargs = build_manager(tmp_path, monkeypatch, blocking_background_odoo(calls, started))
    lanes = make_lanes(tm.cfg)
    background_cancel = threading.Event()
    thread, out = in_thread(tm.ensure, **{**kwargs, "cancel": background_cancel, "lane": lanes["background"]})
    assert started.wait(5)

    mine = tm.ensure(**{**kwargs, "cancel": threading.Event()}, lane=lanes["foreground"])
    thread.join(5)

    assert calls == [True, False]  # the niced build stopped; the foreground built at normal priority
    assert "error" not in out and out["value"].dbname == mine.dbname  # the background run goes on with it
    assert not background_cancel.is_set()


def test_a_cancelled_taker_releases_the_key(tmp_path, monkeypatch):
    from odoo_ci.errors import RunCancelled
    from odoo_ci.lanes import make_lanes

    calls, started, release = [], threading.Event(), threading.Event()
    tm, _, kwargs = build_manager(tmp_path, monkeypatch, blocking_background_odoo(calls, started, release))
    lanes = make_lanes(tm.cfg)
    background, bg_out = in_thread(tm.ensure, **{**kwargs, "cancel": threading.Event(), "lane": lanes["background"]})
    assert started.wait(5)
    taker_cancel = threading.Event()
    taker, taker_out = in_thread(tm.ensure, **{**kwargs, "cancel": taker_cancel, "lane": lanes["foreground"]})
    time.sleep(0.3)  # it asked the background build to stop, and waits for it

    taker_cancel.set()  # the user cancels the foreground run before the build stopped
    taker.join(5)
    release.set()
    background.join(5)

    assert isinstance(taker_out.get("error"), RunCancelled)
    assert not background.is_alive() and "error" not in bg_out, bg_out  # it built the key itself
    assert calls == [True, True]


def test_tree_key_ignores_editor_and_hidden_files(tmp_path):
    tree = tmp_path / "repo"
    module(tree, "a", {"models.py": "x = 1"})
    index = scan_addons([tree])
    first = tree_key(tree, ["a"], index)

    for name in (".models.py.swp", "models.py~", ".DS_Store", "#models.py#"):
        (tree / "a" / name).write_text("junk")
    (tree / "a" / ".idea").mkdir()
    (tree / "a" / ".idea" / "workspace.xml").write_text("junk")

    assert tree_key(tree, ["a"], index) == first


def gc_store(tmp_path, **cfg_kw):
    from types import SimpleNamespace

    cfg = make_config(tmp_path / "data", **cfg_kw)
    store = Store(tmp_path / "s.sqlite")
    dropped: list[str] = []
    return cfg, store, SimpleNamespace(drop=dropped.append), dropped


def test_gc_keeps_head_templates_per_project(tmp_path):
    cfg, store, pg, dropped = gc_store(tmp_path)
    for project in ("a", "b"):
        pid = store.upsert_project(tmp_path / project, project, "18.0")
        for i in range(2):
            store.put_template(f"{project}{i}", f"odooci_tpl_{project}{i}", pid, "ready", installed=["base"],
                               snapshot={}, tree="/t", kind="head")
            time.sleep(0.01)

    TemplateManager(cfg, store, pg, FakeSources()).gc()

    assert dropped == [] and len(store.list_templates()) == 4


def test_gc_counts_databases_not_carried_rows(tmp_path):
    cfg, store, pg, dropped = gc_store(tmp_path, max_templates=2)
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    for key, db in (("old", "odooci_tpl_old"), ("mid", "odooci_tpl_mid"), ("carried", "odooci_tpl_mid"),
                    ("new", "odooci_tpl_new")):  # oldest first; "carried" shares mid's database
        store.put_template(key, db, pid, "ready", installed=["base"], snapshot={}, tree="/t")
        time.sleep(0.01)

    TemplateManager(cfg, store, pg, FakeSources()).gc()

    assert dropped == ["odooci_tpl_old"]  # two databases kept: mid's (newest row: carried) and new's
    assert {t["key"] for t in store.list_templates()} == {"carried", "new"}


def test_gc_removes_failed_rows_after_a_day(tmp_path):
    cfg, store, pg, dropped = gc_store(tmp_path)
    pid = store.upsert_project(tmp_path / "repo", "repo", "18.0")
    for key in ("stale", "recent"):
        store.put_template(key, f"odooci_tpl_{key}", pid, "failed", installed=[], snapshot={}, tree="/t")
    store._exec("UPDATE templates SET created_at = ?, last_used_at = ? WHERE key = 'stale'",
                (time.time() - 2 * 86400, time.time() - 2 * 86400))

    TemplateManager(cfg, store, pg, FakeSources()).gc()

    assert {t["key"] for t in store.list_templates()} == {"recent"}


def test_tree_key_follows_directory_symlinks_once(tmp_path):
    from odoo_ci.manifest import ModuleInfo

    shared = tmp_path / "repo" / "shared"  # inside the repo: followed
    shared.mkdir(parents=True)
    (shared / "data.xml").write_text("<odoo/>")
    module = tmp_path / "repo" / "m"
    module.mkdir(parents=True)
    (module / "__manifest__.py").write_text("{}")
    (module / "data").symlink_to(shared, target_is_directory=True)
    (module / "loop").symlink_to(module, target_is_directory=True)  # must not recurse forever
    index = {"m": ModuleInfo("m", module, (), False, True)}

    before = tree_key(tmp_path / "repo", ["m"], index)
    (shared / "data.xml").write_text("<odoo><data/></odoo>")
    assert tree_key(tmp_path / "repo", ["m"], index) != before


def test_tree_key_hashes_a_link_out_of_the_tree_by_its_target(tmp_path):
    from odoo_ci.manifest import ModuleInfo

    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "big.bin").write_text("v1")
    module = tmp_path / "repo" / "m"
    module.mkdir(parents=True)
    (module / "lib").symlink_to(outside, target_is_directory=True)
    index = {"m": ModuleInfo("m", module, (), False, True)}

    before = tree_key(tmp_path / "repo", ["m"], index)
    (outside / "big.bin").write_text("v2")  # outside the repo: not read
    assert tree_key(tmp_path / "repo", ["m"], index) == before



def test_gc_skips_a_pinned_template(tmp_path, monkeypatch):
    """A run pins the template it got until it has cloned it: a build in the other lane (max_templates
    is 1 here) must not drop it in between; once unpinned, the next gc does."""
    from types import SimpleNamespace

    tm, store, kwargs, _, dropped, _ = base_manager(tmp_path, monkeypatch, ["odoo: m (x.py)"])
    mine = tm.ensure(**kwargs, pin=True)
    other = {**kwargs, "snapshot": SimpleNamespace(shas=lambda: {"odoo": "c"}, revs={})}
    dropped.clear()  # the build drops its own names first

    tm.ensure(**other)

    assert mine.dbname not in dropped and store.get_template(mine.key) is not None
    tm.unpin(mine.dbname)
    tm.gc()
    assert mine.dbname in dropped and store.get_template(mine.key) is None


def test_a_reused_template_is_pinned_too(tmp_path, monkeypatch):
    tm, store, kwargs, builds, dropped, _ = base_manager(tmp_path, monkeypatch, ["odoo: m (x.py)"])
    built = tm.ensure(**kwargs)
    reused = tm.ensure(**kwargs, pin=True)
    dropped.clear()  # the build drops its own names first
    store.put_template("newer", "odooci_tpl_newer", kwargs["project_id"], "ready", installed=["base"],
                       snapshot={}, tree="/t")

    tm.gc()

    assert len(builds) == 1 and reused.dbname == built.dbname and reused.dbname not in dropped


def test_the_source_gc_runs_outside_the_template_guard(tmp_path):
    """SourceManager.gc deletes folders (and used to wait for an export in progress): the template guard,
    which every ensure() of the other lane needs, is not held meanwhile."""
    cfg, store, pg, _ = gc_store(tmp_path)
    seen = []

    class Sources:
        def gc(self, keep):
            seen.append(tm._guard.locked())
            return []

    tm = TemplateManager(cfg, store, pg, Sources())
    tm.gc()

    assert seen == [False]


def test_the_other_lanes_gc_cannot_drop_a_template_being_carried_over(tmp_path, monkeypatch):
    """The carry-over picks a ready row, reuses its database under the new key and pins it: a gc of the
    other lane (a build that just finished; max_templates is 1 and a newer template exists) that runs
    in between must not leave the run with a dropped database."""
    from odoo_ci import templates

    tm, store, kwargs, builds, dropped, old_key = base_manager(tmp_path, monkeypatch, [])
    time.sleep(0.01)
    store.put_template("newer", "odooci_tpl_newer", kwargs["project_id"], "ready", installed=["base"],
                       snapshot={}, tree="/t")
    alive = {f"odooci_tpl_{old_key}", "odooci_tpl_newer"}
    tm.pg.drop = lambda name: (dropped.append(name), alive.discard(name))
    tm.pg.rename = lambda a, b: alive.add(b)
    tm.pg.exists = lambda name: name in alive
    real_put = store.put_template

    def put_then_gc(key, dbname, *args, **kw):  # the other lane's gc, as soon as the carry writes its row
        result = real_put(key, dbname, *args, **kw)
        if kw.get("carried_from"):
            gc, _ = in_thread(tm.gc)
            gc.join(0.3)
        return result

    monkeypatch.setattr(store, "put_template", put_then_gc)
    monkeypatch.setattr(templates, "affected", lambda *a: (in_thread(tm.gc)[0].join(0.3), [])[1])

    template = tm.ensure(**kwargs, pin=True)

    assert template.dbname in alive, "the run got a template database the other lane's gc dropped"
    assert store.get_template(template.key)["dbname"] == template.dbname
    tm.gc()
    assert template.dbname in alive  # pinned until the run has cloned it
