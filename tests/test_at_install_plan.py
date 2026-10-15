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
    assert plan("full", ["/changed"]) == AtInstall(ROOTS, None)
    assert plan("baseline", []) == AtInstall(ROOTS, None)
    # module/changed/fast: the at_install tests of what the run installs or updates
    assert plan("module", ["/x"], to_update=["changed"]) == AtInstall(["changed"], ["/changed"])
    assert plan("fast", ["/x"], to_install=["new"], to_update=["changed", "post_only"]) == \
        AtInstall(["changed", "new", "post_only"], ["/changed", "/new"])
    assert plan("changed", ["/post_only"], to_update=["post_only"]) is None  # nothing at_install
    assert plan("changed", ["/x"], to_install=["new"], may_install=["auto"], skipped={"auto"}) == \
        AtInstall(["new"], ["/new"])  # Odoo skipped auto: neither tested nor passed to -i
    assert plan("changed", ["/x"], to_install=["new"], may_install=["auto"]) == \
        AtInstall(["new"], ["/auto", "/new"])
    assert plan("module", ["/changed"]) is None  # nothing installed or updated
    # tags/failed/basecheck: the specs' at_install tests, on the modules they name
    assert plan("failed", ["/changed:A.test_x", "/post_only:P.test_y"]) == \
        AtInstall(["changed"], ["/changed:A.test_x"])
    assert plan("basecheck", ["/post_only:P.test_y"]) is None
    assert plan("tags", ["odooci_stray"]) == AtInstall(ROOTS, ["odooci_stray"])
