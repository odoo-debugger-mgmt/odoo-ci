from odoo_ci.index import ModuleIndex
from odoo_ci.index import TestClass as IndexedClass  # alias: pytest would try to collect TestClass
from odoo_ci.runner import AtInstall, at_install_plan


def index_of(**classes):
    return {m: ModuleIndex(m, (), tuple(IndexedClass(m, k, post, True, False, ()) for k, post in cs))
            for m, cs in classes.items()}


TESTS = index_of(new=[("A", False)], changed=[("A", False), ("P", True)], post_only=[("P", True)],
                 auto=[("A", False)])
ROOTS = ["changed", "new", "post_only"]


def plan(mode, specs, **kw):
    args = {"roots": ROOTS, "to_install": [], "to_update": [], "may_install": [], "skipped": set(),
            "tests": TESTS}
    args.update(kw)
    return at_install_plan(mode, specs, **args)


def test_at_install_plan_per_mode():
    # full/baseline: every client module, every at_install test (runbot's at_install build)
    assert plan("full", ["/changed"]) == AtInstall(ROOTS, None, client_modules=True)
    assert plan("baseline", []) == AtInstall(ROOTS, None, client_modules=True)
    # module/changed/fast: the at_install tests of what the run installs or updates
    assert plan("module", ["/x"], to_update=["changed"]) == AtInstall(["changed"], ["/changed"])
    assert plan("fast", ["/x"], to_install=["new"], to_update=["changed", "post_only"]) == \
        AtInstall(["changed", "new", "post_only"], ["/changed", "/new"])
    assert plan("changed", ["/post_only"], to_update=["post_only"]) is None  # nothing at_install
    assert plan("changed", ["/x"], to_install=["new"], may_install=["auto"], skipped={"auto"}) == \
        AtInstall(["new"], ["/new"])  # Odoo skipped auto: neither tested nor passed to -i
    assert plan("changed", ["/x"], to_install=["new"], may_install=["auto"]) == \
        AtInstall(["auto", "new"], ["/auto", "/new"])  # Odoo installed auto with the whole project
    assert plan("module", ["/changed"]) is None  # nothing installed or updated
    # tags/failed/basecheck: the specs' at_install tests, on the modules they name
    assert plan("failed", ["/changed:A.test_x", "/post_only:P.test_y"]) == \
        AtInstall(["changed"], ["/changed:A.test_x"])
    assert plan("basecheck", ["/post_only:P.test_y"]) is None
    assert plan("tags", ["odooci_stray"]) == AtInstall(ROOTS, ["odooci_stray"], client_modules=True)
    # Odoo reads exclusions alone as `standard` minus them: at_install tests of every module
    assert plan("tags", ["-/post_only"]) == AtInstall(ROOTS, ["-/post_only"], client_modules=True)


def test_reruns_of_a_full_run_install_every_client_module_like_it():
    # its at_install tests ran beside every client module: a closure-only install could pass
    for mode in ("failed", "basecheck"):
        assert plan(mode, ["/changed:A.test_x", "/post_only:P.test_y"], source_mode="full") == \
            AtInstall(ROOTS, ["/changed:A.test_x"], client_modules=True)
    assert plan("basecheck", ["/changed:A.test_x"], source_mode="changed") == \
        AtInstall(["changed"], ["/changed:A.test_x"])
    assert plan("failed", ["/post_only:P.test_y"], source_mode="full") is None


def test_a_failed_fresh_install_blames_runbot_only_when_it_installs_like_runbot():
    message, problem = AtInstall(ROOTS, None, client_modules=True).failure(255)
    assert message == ("installing the client modules on a fresh database failed (exit 255); "
                       "runbot's at_install build fails the same way")
    assert problem == ("at_install part: installing the client modules on a fresh database failed; "
                       "see the 'install' result")

    message, problem = AtInstall(["changed", "new"], ["/changed"]).failure(255)
    assert "runbot" in message and "fails the same way" not in message
    assert message.startswith("installing changed, new (and their dependencies) on a fresh database "
                              "failed (exit 255)")
    assert "--full" in message
    assert problem == ("at_install part: installing changed, new on a fresh database failed; "
                       "see the 'install' result")


def test_exact_modes_skip_the_at_install_tests_of_modules_the_project_lacks():
    tests = {**TESTS, **index_of(l10n_xx=[("A", False)])}
    assert plan("tags", ["/l10n_xx", "/changed"], tests=tests, available={"changed", "new", "post_only"}) == \
        AtInstall(["changed"], ["/changed"])
    assert plan("tags", ["/l10n_xx"], tests=tests, available={"changed"}) is None


def test_the_index_is_loaded_only_for_the_modules_the_plan_reads():
    from odoo_ci.runner import index_modules

    kw = {"to_install": ["new"], "may_install": ["auto"], "to_update": ["changed"]}
    assert index_modules("full", ["/sale"], **kw) == set()
    assert index_modules("tags", ["/sale:TestX", "post_install"], **kw) == {"sale"}
    assert index_modules("fast", ["/sale:TestX", "/stock"], **kw) == {"new", "auto", "changed"}


def test_exact_specs_are_filtered_item_by_item():
    tests = {**TESTS, **index_of(sale=[("A", False)])}
    have = {"changed", "new", "post_only"}
    assert plan("tags", ["/changed,/new"], tests=tests, available=have) == \
        AtInstall(["changed", "new"], ["/changed", "/new"])
    assert plan("tags", ["/changed:A,/sale"], tests=tests, available=have) == AtInstall(["changed"], ["/changed:A"])
    assert plan("tags", ["at_install/sale"], tests=tests, available=have) is None
    assert plan("tags", ["/changed.test_x"], tests=tests, available=have) == AtInstall(["changed"], ["/changed.test_x"])
