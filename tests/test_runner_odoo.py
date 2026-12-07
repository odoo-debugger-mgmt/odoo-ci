import dataclasses
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from odoo_ci.pgdb import PgAdmin
from odoo_ci.runner import Runner
from odoo_ci.sources import SourceManager
from odoo_ci.store import Store
from odoo_ci.templates import TemplateManager
from tests.helpers import (add_origin, build_client_repo, commit_all, git, make_repo, manifest, uninit_clone,
                           write_files)

pytestmark = [pytest.mark.odoo, pytest.mark.pg]


@pytest.fixture(scope="module")
def stack(odoo_cfg, tmp_path_factory):
    fixtures = Path(__file__).parent / "fixtures"
    tmp = tmp_path_factory.mktemp("runner")
    version = next(iter(odoo_cfg.versions))
    repo = build_client_repo(tmp, fixtures, version)
    store = Store(tmp / "s.sqlite")
    pg = PgAdmin(odoo_cfg.postgres, odoo_cfg.data_dir / "odoo")
    sources = SourceManager(odoo_cfg)
    templates = TemplateManager(odoo_cfg, store, pg, sources)
    runner = Runner(odoo_cfg, store, sources, templates, pg)
    yield SimpleNamespace(repo=repo, store=store, pg=pg, runner=runner, version=version)
    for t in store.list_templates():
        pg.drop(t["dbname"])


def start(stack, mode, cancel_after=None, **args):
    """Run `mode` now. Runs never reuse an earlier identical run unless `reuse=True`: each test checks
    what Odoo does."""
    pid = stack.store.upsert_project(stack.repo, stack.repo.name, stack.version)
    payload = {"repo": str(stack.repo), "mode": mode, "modules": [], "tags": None, "from_run": None, "reuse": False}
    payload.update(args)
    run_id = stack.store.create_run(pid, mode, payload)
    shutil.rmtree(stack.runner.cfg.data_dir / "runs" / str(run_id), ignore_errors=True)  # ids restart per store
    cancel = threading.Event()
    if cancel_after is not None:
        threading.Timer(cancel_after, cancel.set).start()
    stack.runner.execute(run_id, cancel)
    return stack.store.get_run(run_id)


def run_databases(stack, run_id):
    """The run's own databases: a prefix would also match run 1x's."""
    name = stack.runner.run_db(run_id)
    return [db for db in stack.pg.list(name) if db == name or db.startswith(f"{name}_")]


def outcomes(stack, run_id):
    return {(r["klass"], r["method"]): r["status"] for r in stack.store.results(run_id)
            if r["klass"] and r["status"] != "warn"}


def test_module_run_reports_every_outcome_and_cleans_up(stack):
    run = start(stack, "module", modules=["odooci_fixture", "odooci_fixture_two"])

    assert run["status"] == "failed", run["error"]
    got = outcomes(stack, run["id"])
    assert got[("TestFixtureOutcomes", "test_pass")] == "pass"
    assert got[("TestFixtureOutcomes", "test_fail")] == "fail"
    assert got[("TestFixtureOutcomes", "test_error")] == "error"
    assert got[("TestFixtureOutcomes", "test_skip")] == "skip"
    assert got[("TestFixtureSetupError", "setUpClass")] == "error"
    assert got[("TestFixtureTwo", "test_two_pass")] == "pass"
    log_ids = [r["test_id"] for r in stack.store.results(run["id"], ["error"]) if r["test_id"].startswith("log:")]
    assert log_ids == ["log:odoo.addons.odooci_fixture.tests.test_fixture"]
    assert run["tags_spec"] == "/odooci_fixture,/odooci_fixture_two"
    venv = [w for w in run["warnings"] if "venv" in w]  # advisory, depends on how venv-18.0 is kept
    assert all(w.startswith("the project venv differs from what runbot installs:") for w in venv), venv
    assert run["head_sha"] and run["base_sha"] and "odoo" in run["snapshot"]
    failure = stack.store.result(next(r["id"] for r in stack.store.results(run["id"], ["fail"])))
    assert "deliberate failure" in failure["traceback"] and failure["log_tail"]
    assert run_databases(stack, run["id"]) == []


def test_rerun_failed_runs_only_the_failures(stack):
    first = start(stack, "module", modules=["odooci_fixture"])
    rerun = start(stack, "failed", from_run=first["id"])

    assert "/odooci_fixture:TestFixtureOutcomes.test_fail" in rerun["tags_spec"]
    assert "/odooci_fixture:TestFixtureSetupError" in rerun["tags_spec"]
    assert "test_pass" not in rerun["tags_spec"]
    assert ("TestFixtureOutcomes", "test_pass") not in outcomes(stack, rerun["id"])
    assert outcomes(stack, rerun["id"])[("TestFixtureOutcomes", "test_fail")] == "fail"


def test_changed_mode_runs_changed_modules_and_reuses_the_template(stack):
    templates_before = len(stack.store.list_templates())
    test_file = stack.repo / "odooci_fixture_two" / "tests" / "test_two.py"
    original = test_file.read_text()
    test_file.write_text(original + "\n# touched\n")
    try:
        run = start(stack, "changed")
    finally:
        test_file.write_text(original)

    assert run["status"] == "passed", run["error"]
    assert run["tags_spec"] == "/odooci_fixture_two"
    assert len(stack.store.list_templates()) == templates_before


def test_nothing_changed_passes_with_a_warning(stack):
    run = start(stack, "changed")
    assert run["status"] == "passed" and run["tags_spec"] == ""
    assert any("no module changed" in w for w in run["warnings"])


def test_broken_new_module_ends_in_error_with_an_install_result(stack):
    write_files(stack.repo, {
        "odooci_broken/__init__.py": "import logging\nlogging.getLogger(__name__).warning('odooci_broken imported')\n",
        "odooci_broken/__manifest__.py": repr({"name": "broken", "version": "1.0", "depends": ["base"],
                                               "data": ["data.xml"], "license": "LGPL-3"}),
        "odooci_broken/data.xml": "<odoo><record id='x' model='res.partner'>"
                                  "<field name='no_such_field'>1</field></record></odoo>",
    })
    try:
        run = start(stack, "changed")
    finally:
        shutil.rmtree(stack.repo / "odooci_broken")

    assert run["status"] == "error"
    [install] = [r for r in stack.store.results(run["id"]) if r["test_id"] == "install"]
    assert "odooci_broken" in install["message"]
    assert stack.store.result(install["id"])["log_tail"]
    assert run_databases(stack, run["id"]) == []
    assert [r["message"] for r in stack.store.results(run["id"], ["warn"])
            if r["message"] == "odooci_broken imported"]  # a run that stops early keeps its warnings


def test_cancel_marks_the_run_cancelled_and_drops_its_databases(stack):
    started = time.monotonic()
    run = start(stack, "tags", cancel_after=5, tags="odooci_slow")
    assert run["status"] == "cancelled"
    assert time.monotonic() - started < 60  # did not wait for the 120 s test
    assert run_databases(stack, run["id"]) == []
    leftovers = subprocess.run(["pgrep", "-f", stack.runner.run_db(run["id"])], capture_output=True)
    assert leftovers.returncode == 1  # no Odoo process left for this run


def test_a_traceback_printed_outside_logging_fails_the_run_like_runbot(stack):
    run = start(stack, "tags", tags="odooci_stray")

    stray = [r for r in stack.store.results(run["id"]) if r["test_id"] == "stderr"]
    assert run["status"] == "failed", run["error"]
    assert [(r["status"], r["message"]) for r in stray] == \
        [("error", "RuntimeError: deliberate stray traceback "
                   "(during odooci_fixture:TestFixtureStrayTraceback.test_thread_dies)")]  # a hooked thread: its test
    assert stray[0]["fingerprint"]
    assert stack.store.result(stray[0]["id"])["traceback"].startswith("Exception in thread ")
    assert outcomes(stack, run["id"]) == {("TestFixtureStrayTraceback", "test_thread_dies"): "pass"}


def test_a_traceback_logged_at_info_fails_the_run_like_runbot(stack):
    run = start(stack, "tags", tags="odooci_logged_tb")

    results = stack.store.results(run["id"])
    logged = [r for r in results if r["test_id"].startswith("log:") and r["status"] == "error"]
    assert run["status"] == "failed", run["error"]
    assert [(r["status"], r["message"], r["klass"]) for r in logged] == \
        [("error", "deliberate traceback logged with info", "TestFixtureLoggedTraceback")]
    assert "ValueError: deliberate info traceback" in stack.store.result(logged[0]["id"])["traceback"]
    assert [r["status"] for r in results if r["method"] == "test_logs_tracebacks"
            and not r["test_id"].startswith("log:")] == ["pass"]
    assert stack.store.result(logged[0]["id"])["level"] == "INFO"
    [warned] = [r for r in results if r["status"] == "warn" and r["klass"] == "TestFixtureLoggedTraceback"]
    assert (warned["message"], warned["occurrences"]) == ("deliberate traceback logged with warning", 1)
    assert "ValueError: deliberate warning traceback" in stack.store.result(warned["id"])["traceback"]


def at_install_results(stack, run_id):
    return [r for r in stack.store.results(run_id)
            if (r["klass"], r["method"]) == ("TestFixtureAtInstall", "test_at_install") and r["status"] != "warn"]


def test_full_run_adds_an_at_install_part_and_workers_skip_at_install_tests(stack):
    run = start(stack, "full")

    got = at_install_results(stack, run["id"])
    assert len(got) == 1, got
    assert got[0]["status"] == "pass" and got[0]["worker"] == run["workers"]
    assert run_databases(stack, run["id"]) == []
    passing = stack.store.results(run["id"], ["pass"])
    assert all(isinstance(r["queries"], int) for r in passing if r["worker"] < run["workers"])
    assert all(r["queries"] is None for r in passing if r["worker"] == run["workers"])
    assert any(r["worker"] < run["workers"] for r in passing)


def test_changed_modules_run_their_at_install_tests_on_a_fresh_database(stack):
    test_file = stack.repo / "odooci_fixture" / "tests" / "test_fixture.py"
    original = test_file.read_text()
    test_file.write_text(original + "\n# touched\n")
    try:
        run = start(stack, "changed")
    finally:
        test_file.write_text(original)

    got = at_install_results(stack, run["id"])
    assert len(got) == 1, got
    assert got[0]["status"] == "pass", stack.store.result(got[0]["id"])["traceback"]
    assert got[0]["worker"] == run["workers"]  # the fresh-database part, not prepare
    assert run_databases(stack, run["id"]) == []


def test_module_needed_only_from_a_submodule_fails_like_runbot(stack, tmp_path):
    files = {
        "psae_needs_inner/__init__.py": "",
        "psae_needs_inner/__manifest__.py": manifest(depends=["inner_tool"], license="LGPL-3"),
        "psae-internal/inner_tool/__init__.py": "",
        "psae-internal/inner_tool/__manifest__.py": manifest(license="LGPL-3"),
    }
    repo = make_repo(tmp_path / "psae-subs", files, branch=f"{stack.version}-subs")
    add_origin(repo, tmp_path / "psae-subs-origin.git", ["staging"])
    pid = stack.store.upsert_project(repo, repo.name, stack.version)
    run_id = stack.store.create_run(pid, "module", {"repo": str(repo), "mode": "module",
                                                    "modules": ["psae_needs_inner"], "tags": None,
                                                    "from_run": None})
    stack.runner.execute(run_id, threading.Event())
    run = stack.store.get_run(run_id)

    assert run["status"] == "error"
    assert "`inner_tool` (needed by psae_needs_inner)" in run["error"]
    assert "is only in the repo's submodule `psae-internal`" in run["error"]
    assert "build 801228" in run["error"]


def test_a_module_from_an_uninitialized_submodule_gets_one_error_before_any_template(stack, tmp_path):
    clone = uninit_clone(tmp_path, {"psae_needs_inner/__init__.py": "",
                                    "psae_needs_inner/__manifest__.py": manifest(depends=["inner_tool"],
                                                                                 license="LGPL-3")},
                         {"inner_tool/__init__.py": "", "inner_tool/__manifest__.py": manifest(license="LGPL-3")},
                         branch=f"{stack.version}-uninit")
    git(tmp_path / "parent", "branch", "staging")  # the clone's origin is the parent: its base branch
    git(clone, "fetch", "-q", "origin")
    pid = stack.store.upsert_project(clone, "psae-uninit", stack.version)
    run_id = stack.store.create_run(pid, "module", {"repo": str(clone), "mode": "module",
                                                    "modules": ["psae_needs_inner"], "tags": None,
                                                    "from_run": None})
    stack.runner.execute(run_id, threading.Event())
    run = stack.store.get_run(run_id)

    assert run["status"] == "error"
    assert "submodule `psae-internal` is not initialized and may provide it" in run["error"]
    assert "not available or not installable" not in run["error"]
    assert [t for t in stack.store.list_templates() if t["project_id"] == pid] == []


def test_a_young_repo_installs_no_country_module_odoo_would_skip(stack, tmp_path):
    """The base branch has no module yet, so there is no base scope to subtract: Odoo alone
    decides auto_install modules, as on runbot (l10n_fr_hr_holidays needs a French company)."""
    repo = make_repo(tmp_path / "psae-young", {"README.md": "young repo\n"}, branch=f"{stack.version}-young")
    add_origin(repo, tmp_path / "psae-young-origin.git", ["staging"])
    write_files(repo, {"psae_leave/__init__.py": "",
                       "psae_leave/__manifest__.py": manifest(depends=["hr_holidays"], license="LGPL-3")})
    commit_all(repo, "add psae_leave")
    pid = stack.store.upsert_project(repo, repo.name, stack.version)
    run_id = stack.store.create_run(pid, "changed", {"repo": str(repo), "mode": "changed", "modules": [],
                                                     "tags": None, "from_run": None})
    rdir = stack.runner.cfg.data_dir / "runs" / str(run_id)
    shutil.rmtree(rdir, ignore_errors=True)  # run ids restart with each test session's store
    stack.runner.execute(run_id, threading.Event())
    run = stack.store.get_run(run_id)

    log = (rdir / "prepare.log").read_text()
    assert run["status"] in ("passed", "failed"), run["error"]
    assert "module hr_holidays: creating or updating database tables" in log
    assert "l10n_fr_hr_holidays" not in log and "l10n_in_hr_holidays" not in log
    assert run["tags_spec"] == "/psae_leave"


def test_a_worker_database_has_the_base_url_of_the_worker_port(stack):
    """The template is installed on Odoo's default port (8069), workers listen on their own: runbot
    installs and tests on one port, so tests building URLs from `http_port` pass there."""
    run = start(stack, "module", modules=["odooci_fixture_two"])
    assert outcomes(stack, run["id"])[("TestFixtureTwo", "test_base_url_is_the_http_port")] == "pass"
    assert run["status"] == "passed", run["error"]


def test_two_workers_split_modules_and_clean_up(stack):
    run = start(stack, "module", modules=["odooci_fixture", "odooci_fixture_two"])
    assert run["workers"] == 2
    assert {r["worker"] for r in stack.store.results(run["id"])} == {0, 1}
    assert run_databases(stack, run["id"]) == []  # prepared DB and both worker clones


def test_a_module_heavier_than_its_share_is_split_and_runs_each_test_once(stack):
    first = start(stack, "module", modules=["odooci_fixture"])
    second = start(stack, "module", modules=["odooci_fixture"])

    assert second["workers"] == 2
    assert {r["worker"] for r in stack.store.results(second["id"]) if r["klass"]} == {0, 1}
    assert outcomes(stack, second["id"]) == outcomes(stack, first["id"])
    ids = [r["test_id"] for r in stack.store.results(second["id"]) if r["status"] != "warn"]
    assert len(ids) == len(set(ids))


def test_rerun_failed_reruns_at_install_failures_too(stack):
    pid = stack.store.upsert_project(stack.repo, stack.repo.name, stack.version)
    source = stack.store.create_run(pid, "full", {})
    stack.store.add_result(source, {
        "test_id": "odoo.addons.odooci_fixture.tests.test_fixture.TestFixtureAtInstall.test_at_install",
        "module": "odooci_fixture", "klass": "TestFixtureAtInstall", "method": "test_at_install",
        "status": "fail", "duration": 1.0, "worker": None})

    run = start(stack, "failed", from_run=source)

    got = at_install_results(stack, run["id"])
    assert len(got) == 1 and got[0]["status"] == "pass", (run["tags_spec"], got)
    assert got[0]["worker"] == run["workers"]  # on a fresh database, not in a worker


def test_full_run_with_a_change_reports_each_at_install_test_once(stack):
    test_file = stack.repo / "odooci_fixture" / "tests" / "test_fixture.py"
    original = test_file.read_text()
    test_file.write_text(original + "\n# touched again\n")
    try:
        run = start(stack, "full")
    finally:
        test_file.write_text(original)

    got = at_install_results(stack, run["id"])
    assert len(got) == 1, got
    assert got[0]["worker"] == run["workers"]


def test_fast_run_selects_the_change_explains_it_and_warns(stack):
    test_file = stack.repo / "odooci_fixture_two" / "tests" / "test_two.py"
    broken = stack.repo / "odooci_fixture_two" / "broken.py"  # not imported by the module
    original, original_cfg = test_file.read_text(), stack.runner.cfg
    test_file.write_text(original + "\n# touched for a fast run\n")
    broken.write_text("def oops(:\n")
    stack.runner.cfg = dataclasses.replace(original_cfg, fast_threshold=0.0)
    try:
        run = start(stack, "fast")
    finally:
        stack.runner.cfg = original_cfg
        test_file.write_text(original)
        broken.unlink()

    assert run["status"] == "passed", run["error"]
    assert run["tags_spec"] == "/odooci_fixture_two"
    assert run["selection"]["reasons"] == {"/odooci_fixture_two": ["changed in this branch"]}
    assert run["selection"]["total_classes"] > 1  # base's post_install classes are indexed too
    assert any("cannot parse odooci_fixture_two/broken.py" in w for w in run["warnings"])
    assert any("odoo-ci run --full" in w for w in run["warnings"])


def test_baseline_runs_the_base_branch_not_the_working_tree(stack):
    test_file = stack.repo / "odooci_fixture" / "tests" / "test_fixture.py"
    original = test_file.read_text()
    test_file.write_text(original.replace('self.assertEqual(1, 2, "deliberate failure")', "pass"))
    try:
        run = start(stack, "baseline")
    finally:
        test_file.write_text(original)

    assert run["head_sha"] == run["base_sha"] and run["dirty"] == 0
    assert run["upstream"] is None and run["uncommitted_files"] == []
    assert outcomes(stack, run["id"])[("TestFixtureOutcomes", "test_fail")] == "fail"  # base still fails
    assert len(at_install_results(stack, run["id"])) == 1  # a full run: the at_install part ran
    assert stack.store.find_baseline(run["project_id"], run["snapshot"], run["base_sha"])["id"] == run["id"]


def test_basecheck_reruns_failures_on_the_base_branch(stack):
    pid = stack.store.upsert_project(stack.repo, stack.repo.name, stack.version)
    source = stack.store.create_run(pid, "fast", {})
    for method in ("test_fail", "test_pass"):
        stack.store.add_result(source, {
            "test_id": f"odoo.addons.odooci_fixture.tests.test_fixture.TestFixtureOutcomes.{method}",
            "module": "odooci_fixture", "klass": "TestFixtureOutcomes", "method": method, "status": "fail"})

    run = start(stack, "basecheck", from_run=source)

    assert outcomes(stack, run["id"]) == {("TestFixtureOutcomes", "test_fail"): "fail",
                                          ("TestFixtureOutcomes", "test_pass"): "pass"}


def test_fast_run_treats_own_additions_as_additive_and_runs_the_model_wide_checks(stack):
    extra = stack.repo / "odooci_fixture_two" / "partner_x.py"  # not imported: seen by static analysis only
    extra.write_text('from odoo import fields, models\n\n\nclass Partner(models.Model):\n'
                     '    _inherit = "res.partner"\n\n    x_note = fields.Char()\n\n'
                     '    def _x_label(self):\n        return self.x_note\n')
    try:
        run = start(stack, "fast")
    finally:
        extra.unlink()

    assert run["status"] == "passed", run["error"]
    additive = run["selection"]["additive"]["res.partner"]
    assert "odooci_fixture_two/partner_x.py: own field x_note in Partner" in additive
    assert "odooci_fixture_two/partner_x.py: own method _x_label() in Partner" in additive
    assert "/base:TestModelDeprecations" in run["tags_spec"]
    assert not any(r.startswith("uses ") for rs in run["selection"]["reasons"].values() for r in rs)


def test_warnings_are_reported_once_each_with_how_often_they_were_logged(stack):
    run = start(stack, "module", modules=["odooci_fixture", "odooci_fixture_two"])

    noisy = [r for r in stack.store.results(run["id"], ["warn"]) if "odooci_unknown" in r["message"]]
    assert len(noisy) == 1, noisy
    assert noisy[0]["test_id"] == "log:odoo.fields" and noisy[0]["level"] == "WARNING"
    assert noisy[0]["occurrences"] >= run["workers"] == 2  # every worker loads the registry
    assert run["log_warnings"] == {"unlabelled": len(stack.store.results(run["id"], ["warn"]))}


def test_warnings_never_fail_a_run(stack):
    run = start(stack, "tags", tags="/odooci_fixture_two")

    assert run["status"] == "passed", run["error"]
    assert any("odooci_unknown" in r["message"] for r in stack.store.results(run["id"], ["warn"]))


def test_a_run_names_the_files_runbot_will_not_see(stack):
    init = stack.repo / "odooci_fixture_two" / "__init__.py"
    wizard = stack.repo / "odooci_fixture_two" / "wizard.py"
    original = init.read_text()
    init.write_text(original + "from . import wizard\n")
    wizard.write_text("X = 1\n")
    try:
        run = start(stack, "module", modules=["odooci_fixture_two"])
    finally:
        init.write_text(original)
        wizard.unlink()

    assert run["status"] == "passed", run["error"]
    assert run["uncommitted_files"] == [{"path": "odooci_fixture_two/wizard.py", "ignored": False,
                                         "effect": "install",
                                         "why": "imported by odooci_fixture_two/__init__.py",
                                         "export_ignored": False}]
    assert [w for w in run["warnings"] if w.startswith("runbot will not see 1 path that is not committed")]
    assert run["upstream"] == {"ref": None, "ahead": None, "behind": None}  # only staging is pushed


def committed_tree(stack, run_id):
    return stack.runner.cfg.data_dir / "runs" / str(run_id) / "committed"


def test_committed_run_tests_head_not_the_working_tree(stack):
    test_file = stack.repo / "odooci_fixture" / "tests" / "test_fixture.py"
    extra = stack.repo / "odooci_fixture" / "extra.txt"
    original = test_file.read_text()
    test_file.write_text(original.replace('self.assertEqual(1, 2, "deliberate failure")', "pass"))
    extra.write_text("not committed\n")
    try:
        run = start(stack, "module", modules=["odooci_fixture"], committed=True)
    finally:
        test_file.write_text(original)
        extra.unlink()

    assert outcomes(stack, run["id"])[("TestFixtureOutcomes", "test_fail")] == "fail"  # HEAD still fails
    assert run["committed"] is True and run["uncommitted_files"] == []
    assert not committed_tree(stack, run["id"]).exists()


def test_committed_export_is_removed_even_when_the_run_errors(stack):
    run = start(stack, "module", modules=["not_a_module"], committed=True)
    assert run["status"] == "error"
    assert not committed_tree(stack, run["id"]).exists()


FRESH_DATA = ("<odoo><data noupdate='1'><record id='partner' model='res.partner'>"
              "<field name='name'>{name}</field></record></data></odoo>")


def fresh_repo(stack, tmp_path, expect="new"):
    """A module whose `noupdate` record the branch changes: `-u` keeps the old value, a fresh install
    (runbot's) loads the new one. Committed with "old" at the base; the working tree says "new".
    Its test expects `expect`."""
    files = {
        "psae_fresh/__init__.py": ("import logging\n\n\ndef post_init(*args):\n"
                                   "    logging.getLogger(__name__).warning('psae_fresh installed')\n"),
        "psae_fresh/__manifest__.py": manifest(data=["data.xml"], license="LGPL-3", post_init_hook="post_init"),
        "psae_fresh/data.xml": FRESH_DATA.format(name="old"),
        "psae_fresh/tests/__init__.py": "from . import test_fresh\n",
        "psae_fresh/tests/test_fresh.py": (
            "from odoo.tests import TransactionCase, tagged\n\n\n"
            "@tagged('post_install', '-at_install')\n"
            "class TestFresh(TransactionCase):\n"
            "    def test_the_record_has_the_new_name(self):\n"
            f"        self.assertEqual(self.env.ref('psae_fresh.partner').name, {expect!r})\n"),
    }
    repo = make_repo(tmp_path / "psae-fresh", files, branch=f"{stack.version}-fresh")
    add_origin(repo, tmp_path / "psae-fresh-origin.git", ["staging"])
    write_files(repo, {"psae_fresh/data.xml": FRESH_DATA.format(name="new")})
    return repo


def start_in(stack, repo, mode, from_run=None):
    pid = stack.store.upsert_project(repo, repo.name, stack.version)
    run_id = stack.store.create_run(pid, mode, {"repo": str(repo), "mode": mode, "modules": [], "tags": None,
                                                "from_run": from_run, "reuse": False})
    rdir = stack.runner.cfg.data_dir / "runs" / str(run_id)
    shutil.rmtree(rdir, ignore_errors=True)  # run ids restart with each test session's store
    stack.runner.execute(run_id, threading.Event())
    return stack.store.get_run(run_id), rdir


def test_a_full_run_installs_the_head_tree_fresh_and_reuses_it(stack, tmp_path):
    repo = fresh_repo(stack, tmp_path)

    first, first_dir = start_in(stack, repo, "full")
    second, second_dir = start_in(stack, repo, "full")

    for run in (first, second):  # Odoo's own tests run too, and some fail on any machine: no status check
        assert run["status"] in ("passed", "failed") and run["error"] is None, run["error"]
        got = outcomes(stack, run["id"])
        assert got[("TestFresh", "test_the_record_has_the_new_name")] == "pass"
    assert (first_dir / "template.log").exists() and not (first_dir / "prepare.log").exists()
    assert not (second_dir / "template.log").exists()  # the same tree: the fresh install is reused
    install_time = lambda run: sorted((r["test_id"], r["message"]) for r in stack.store.results(run["id"])
                                      if r["klass"] is None and r["test_id"] != "install")
    assert install_time(first) == install_time(second)
    for run in (first, second):  # from the head install (replayed in the second run), not the at_install part
        [hook] = [r for r in stack.store.results(run["id"], ["warn"]) if r["message"] == "psae_fresh installed"]
        assert hook["worker"] is None, hook


def test_a_failing_head_install_is_an_install_error(stack, tmp_path):
    repo = fresh_repo(stack, tmp_path)
    write_files(repo, {"psae_fresh/data.xml": "<odoo><record id='x' model='res.partner'>"
                                              "<field name='no_such_field'>1</field></record></odoo>",
                       "psae_fresh/__init__.py": ("import logging\nlogging.getLogger(__name__).warning('psae_fresh imported')\n\n\n"
                                                 "def post_init(*args):\n    pass\n")})

    run, _ = start_in(stack, repo, "full")

    assert run["status"] == "error"
    [install] = [r for r in stack.store.results(run["id"]) if r["test_id"] == "install"]
    assert "psae_fresh" in install["message"] and stack.store.result(install["id"])["log_tail"]
    assert [r for r in stack.store.results(run["id"], ["warn"]) if r["message"] == "psae_fresh imported"]
    assert not [t for t in stack.store.list_templates() if t["kind"] == "head" and t["status"] == "ready"
                and t["tree"] == str(repo)]
    assert run_databases(stack, run["id"]) == []


def test_an_identical_second_run_reuses_the_results(stack):
    first = start(stack, "module", modules=["odooci_fixture_two"])
    second = start(stack, "module", modules=["odooci_fixture_two"], reuse=True)
    third = start(stack, "module", modules=["odooci_fixture_two"])

    assert second["reused_from"] == first["id"] and second["status"] == first["status"]
    assert outcomes(stack, second["id"]) == outcomes(stack, first["id"])
    assert any(f"results reused from run {first['id']}" in w for w in second["warnings"])
    rdir = stack.runner.cfg.data_dir / "runs"
    assert not list((rdir / str(second["id"])).glob("worker-*.log"))
    assert third["reused_from"] is None and list((rdir / str(third["id"])).glob("worker-*.log"))


def test_a_browser_test_that_fails_once_is_flaky(stack, tmp_path):
    import uuid

    marker = f"odooci-flaky-{uuid.uuid4().hex}"
    files = {
        "psae_flaky/__init__.py": "",
        "psae_flaky/__manifest__.py": manifest(license="LGPL-3"),
        "psae_flaky/tests/__init__.py": "from . import test_flaky\n",
        "psae_flaky/tests/test_flaky.py": (
            "import os\nimport tempfile\n\nfrom odoo.tests import TransactionCase, tagged\n\n\n"
            "@tagged('post_install', '-at_install')\n"
            "class TestFlakyTour(TransactionCase):\n"
            "    def _never_called(self):\n"
            "        self.browser_js('/', '')  # the index counts the class as a browser test\n\n"
            "    def test_once(self):\n"
            f"        path = os.path.join(tempfile.gettempdir(), {marker!r})\n"
            "        if not os.path.exists(path):\n"
            "            open(path, 'w').close()\n"
            "            self.fail('the first attempt fails')\n"),
    }
    repo = make_repo(tmp_path / "psae-flaky", files, branch=f"{stack.version}-flaky")
    add_origin(repo, tmp_path / "psae-flaky-origin.git", ["staging"])
    pid = stack.store.upsert_project(repo, repo.name, stack.version)
    run_id = stack.store.create_run(pid, "module", {"repo": str(repo), "mode": "module", "modules": ["psae_flaky"],
                                                    "tags": None, "from_run": None, "reuse": False})
    shutil.rmtree(stack.runner.cfg.data_dir / "runs" / str(run_id), ignore_errors=True)
    stack.runner.execute(run_id, threading.Event())
    run = stack.store.get_run(run_id)

    [result] = [r for r in stack.store.results(run_id) if r["method"] == "test_once"]
    assert result["status"] == "fail" and result["label"] == "flaky", result
    assert any("passed on a retry" in w for w in run["warnings"])
    assert run_databases(stack, run_id) == []


def test_a_traced_baseline_fills_the_impact_map(stack, monkeypatch):
    monkeypatch.setattr(stack.runner, "cfg", dataclasses.replace(stack.runner.cfg, trace=True))
    run = start(stack, "baseline")

    assert run["status"] in ("passed", "failed"), run["error"]
    rows = stack.store._query("SELECT path, qualname, test FROM impact WHERE run_id = ?", (run["id"],))
    assert rows and all(r["path"].startswith("odooci_fixture") for r in rows), rows[:5]
    assert any("TestFixtureAtInstall" in r["test"] for r in rows)  # the at_install part is traced too


def test_rerun_failed_of_a_full_run_keeps_the_fresh_install(stack, tmp_path):
    # -u keeps a noupdate record's old value: a rerun on the base template would pass what runbot fails
    repo = fresh_repo(stack, tmp_path, expect="old")

    full, _ = start_in(stack, repo, "full")
    rerun, rerun_dir = start_in(stack, repo, "failed", from_run=full["id"])

    for run in (full, rerun):
        assert outcomes(stack, run["id"])[("TestFresh", "test_the_record_has_the_new_name")] == "fail", run
    assert not (rerun_dir / "prepare.log").exists()  # no -u on the base template
