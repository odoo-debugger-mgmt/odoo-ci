from pathlib import Path

from odoo_ci.changes import ChangeSet
from odoo_ci.index import ModuleIndex
from odoo_ci.index import TestClass as IndexedClass  # alias: pytest would try to collect TestClass
from odoo_ci.manifest import ModuleInfo
from odoo_ci.selector import select_tests


def tc(module, klass, models=(), browser=False, post=True, standard=True):
    return IndexedClass(module, klass, post, standard, browser, tuple(models))


DEPENDS = {"base": (), "web": ("base",), "sale": ("base",), "stock": ("base",),
           "sale_stock": ("sale", "stock"), "psae_a": ("sale",), "psae_b": ("psae_a",),
           "psae_c": ("stock",)}
INDEX = {n: ModuleInfo(n, Path("/x") / n, d, False, True) for n, d in DEPENDS.items()}
TESTS = {
    "base": ModuleIndex("base", ("res.partner",), (tc("base", "TestInvisibleField", ("ir.ui.view",)),
                                                   tc("base", "TestPartner", ("res.partner",)))),
    "web": ModuleIndex("web", (), (tc("web", "WebSuite", browser=True), tc("web", "TestRoutes"))),
    "sale": ModuleIndex("sale", ("sale.order",), (tc("sale", "TestSale", ("sale.order",)),
                                                  tc("sale", "TestOther", ("product.product",)),
                                                  tc("sale", "TestSaleAt", ("sale.order",), post=False))),
    "stock": ModuleIndex("stock", ("stock.picking",), (tc("stock", "TestPicking", ("stock.picking", "sale.order")),)),
    "sale_stock": ModuleIndex("sale_stock", ("sale.order", "stock.picking"),
                              (tc("sale_stock", "TestSaleStock", ("sale.order",)),
                               tc("sale_stock", "TestTour", browser=True))),
    "psae_a": ModuleIndex("psae_a", ("sale.order",), (tc("psae_a", "TestA", ("sale.order",)),)),
    "psae_b": ModuleIndex("psae_b", (), (tc("psae_b", "TestB"),)),
    "psae_c": ModuleIndex("psae_c", ("stock.picking",), (tc("psae_c", "TestC", browser=True),)),
}
SCOPE = sorted(INDEX)
ROOTS = ["psae_a", "psae_b", "psae_c"]


def select(changes, version="18.0"):
    return select_tests(changes, TESTS, SCOPE, ROOTS, INDEX, version)


def test_changed_modules_and_client_dependents_run_whole():
    sel = select(ChangeSet(modules=["psae_a"]))
    assert sel.specs == ["/psae_a", "/psae_b"]
    assert sel.reasons == {"/psae_a": ["changed in this branch"],
                           "/psae_b": ["client module depending on a changed module"]}


def test_touched_model_selects_classes_using_it_in_modules_extending_it():
    sel = select(ChangeSet(modules=["psae_a"], touched={"sale.order": ["psae_a/models/sale.py: class SaleOrder"]}))
    # stock.TestPicking uses sale.order but stock does not extend it; TestSaleAt is at_install
    assert sel.specs == ["/base:TestEveryModel", "/base:TestModelDeprecations", "/psae_a", "/psae_b",
                         "/sale:TestSale", "/sale_stock:TestSaleStock"]
    assert sel.reasons["/sale:TestSale"] == ["uses sale.order, changed in psae_a/models/sale.py: class SaleOrder"]


def test_high_impact_change_selects_every_class_using_the_model():
    sel = select(ChangeSet(modules=["psae_a"],
                           blast={"sale.order": ["psae_a/models/sale.py: write() override in SaleOrder"]}))
    assert sel.specs == ["/base:TestEveryModel", "/base:TestModelDeprecations", "/psae_a", "/psae_b",
                         "/sale:TestSale", "/sale_stock:TestSaleStock", "/stock:TestPicking"]
    assert sel.reasons["/stock:TestPicking"] == [
        "uses sale.order; high-impact change: psae_a/models/sale.py: write() override in SaleOrder"]


def test_view_change_selects_the_view_wide_tests_on_versions_that_have_them():
    changes = ChangeSet(modules=["psae_a"], views=["psae_a/views/sale.xml: view_order_form_x"])
    assert "/base:TestInvisibleField" in select(changes).specs
    assert select(changes, version="17.0").specs == ["/psae_a", "/psae_b"]


def test_asset_change_selects_js_suites_client_tours_and_patched_modules_tours():
    changes = ChangeSet(modules=["psae_c"], assets=["psae_c/static/src/x.js"],
                        patched={"sale_stock": ["psae_c/static/src/x.js imports @sale_stock"]})
    sel = select(changes)
    assert sel.specs == ["/psae_c", "/sale_stock:TestTour", "/web:WebSuite"]
    assert sel.reasons["/web:WebSuite"] == ["browser test; assets changed: psae_c/static/src/x.js"]


def test_new_dependency_runs_whole_and_absorbs_class_specs_with_coverage():
    sel = select(ChangeSet(modules=["psae_a"], added_deps={"sale": ["psae_a/__manifest__.py now depends on sale"]},
                           touched={"sale.order": ["psae_a/models/sale.py: class SaleOrder"]}))
    assert sel.specs == ["/base:TestEveryModel", "/base:TestModelDeprecations", "/psae_a", "/psae_b", "/sale",
                         "/sale_stock:TestSaleStock"]
    assert sel.reasons["/sale"] == ["newly in scope: psae_a/__manifest__.py now depends on sale"]
    # post_install standard classes in scope: base 2, web 2, sale 2, stock 1, sale_stock 2, psae_* 3 = 12;
    # selected: 5 classes + the 2 every-model checks
    assert (sel.selected_classes, sel.total_classes) == (7, 12)
    assert sel.to_json()["coverage"] == 0.583


def test_nothing_changed_selects_nothing():
    sel = select(ChangeSet())
    assert sel.specs == [] and sel.coverage == 0.0


def test_an_added_dependency_already_in_scope_before_the_change_is_not_run_whole():
    changes = ChangeSet(modules=["psae_a"],
                        added_deps={"sale": ["psae_a/__manifest__.py now depends on sale"],
                                    "stock": ["psae_a/__manifest__.py now depends on stock"]})
    base_scope = [m for m in SCOPE if m != "stock"]  # sale was already there, stock is new

    sel = select_tests(changes, TESTS, SCOPE, ROOTS, INDEX, "18.0", base_scope=base_scope)

    assert "/sale" not in sel.specs
    assert sel.reasons["/stock"] == ["newly in scope: psae_a/__manifest__.py now depends on stock"]


def test_additive_changes_select_no_class_but_the_model_wide_checks():
    sel = select(ChangeSet(modules=["psae_a"],
                           additive={"sale.order": ["psae_a/models/sale.py: own field x in SaleOrder"]}))
    assert sel.specs == ["/base:TestEveryModel", "/base:TestModelDeprecations", "/psae_a", "/psae_b"]
    assert sel.reasons["/base:TestModelDeprecations"] == ["checks every model; changed: sale.order"]
    assert sel.to_json()["additive"] == {"sale.order": ["psae_a/models/sale.py: own field x in SaleOrder"]}


def test_model_wide_checks_follow_the_version_and_touched_models_are_not_listed_as_additive():
    changes = ChangeSet(modules=["psae_a"],
                        touched={"sale.order": ["psae_a/models/sale.py: action_confirm() override in SaleOrder"]},
                        additive={"sale.order": ["psae_a/models/sale.py: own field x in SaleOrder"],
                                  "res.partner": ["psae_a/models/partner.py: own method _x() in Partner"]})
    sel = select(changes, version="16.0")
    assert "/base:TestModelDeprecations" in sel.specs and "/base:TestEveryModel" not in sel.specs
    assert sel.reasons["/base:TestModelDeprecations"] == ["checks every model; changed: res.partner (+1 more)"]
    assert sel.additive == {"res.partner": ["psae_a/models/partner.py: own method _x() in Partner"]}


def test_a_settings_change_selects_the_check_that_executes_every_settings_model():
    sel = select(ChangeSet(modules=["psae_a"], additive={
        "res.config.settings": ["psae_a/models/settings.py: own field x in ResConfigSettings"]}))
    assert sel.reasons["/base:TestResConfigExecute"] == [
        "checks every settings model; changed: psae_a/models/settings.py: own field x in ResConfigSettings"]


VIEW = {"sale.order": ["psae_a/views/sale.xml: view view_order_form_x"]}


def with_sale_classes(*classes):
    return {**TESTS, "sale": ModuleIndex("sale", ("sale.order",), classes)}


def test_a_view_change_selects_form_and_browser_classes_only():
    tests = with_sale_classes(IndexedClass("sale", "TestForm", True, True, False, ("sale.order",), True),
                              tc("sale", "TestSaleTour", ("sale.order",), browser=True),
                              tc("sale", "TestPlain", ("sale.order",)))
    sel = select_tests(ChangeSet(modules=["psae_a"], views=["psae_a/views/sale.xml: view_order_form_x"],
                                 view_touched=VIEW), tests, SCOPE, ROOTS, INDEX, "18.0")
    assert "/sale:TestForm" in sel.specs and "/sale:TestSaleTour" in sel.specs
    assert "/sale:TestPlain" not in sel.specs
    assert sel.reasons["/sale:TestForm"] == [
        "opens a form or runs a browser on sale.order, view changed in psae_a/views/sale.xml: view view_order_form_x"]
    assert "/base:TestEveryModel" in sel.specs  # the model-wide checks still see the model


def test_a_model_touched_by_code_and_view_keeps_the_wide_rule():
    tests = with_sale_classes(tc("sale", "TestPlain", ("sale.order",)))
    sel = select_tests(ChangeSet(modules=["psae_a"], view_touched=VIEW,
                                 touched={"sale.order": ["psae_a/models/sale.py: class SaleOrder"]}),
                       tests, SCOPE, ROOTS, INDEX, "18.0")
    assert "/sale:TestPlain" in sel.specs


def test_a_report_change_selects_base_test_reports():
    sel = select(ChangeSet(modules=["psae_a"], reports=["psae_a/report/x.xml: report_x_document"]))
    assert sel.reasons["/base:TestReports"] == ["renders every report; changed: psae_a/report/x.xml: report_x_document"]


def test_reports_rule_needs_base_in_scope():
    scope = [m for m in SCOPE if m != "base"]
    sel = select_tests(ChangeSet(modules=["psae_a"], reports=["psae_a/report/x.xml: r"]), TESTS, scope, ROOTS,
                       INDEX, "18.0")
    assert "/base:TestReports" not in sel.specs


def test_a_view_change_selects_classes_opening_a_form_through_a_helper():
    helper_user = IndexedClass("sale", "TestViaHelper", True, True, False, ("sale.order",), False, ("init_order",))
    tests = {**with_sale_classes(helper_user, tc("sale", "TestPlain", ("sale.order",))),
             "web": ModuleIndex("web", (), TESTS["web"].tests, form_helpers=("init_order",))}
    sel = select_tests(ChangeSet(modules=["psae_a"], view_touched=VIEW), tests, SCOPE, ROOTS, INDEX, "18.0")
    assert "/sale:TestViaHelper" in sel.specs and "/sale:TestPlain" not in sel.specs


SALE_CHANGE = ChangeSet(modules=["psae_a"], touched={"sale.order": ["psae_a/models/sale.py: action_x() override in SaleOrder"]},
                        functions={"sale.order": {("psae_a/models/sale.py", "SaleOrder.action_x")}})


def test_a_traced_function_selects_the_tests_that_ran_it():
    impact = lambda functions: {("psae_a/models/sale.py", "SaleOrder.action_x"): {
        "odoo.addons.stock.tests.t.TestPicking.test_x"}}  # stock does not extend sale.order: static misses it
    sel = select_tests(SALE_CHANGE, TESTS, SCOPE, ROOTS, INDEX, "18.0", impact=impact)
    assert "/stock:TestPicking" in sel.specs
    assert "/sale:TestSale" in sel.specs  # union with the static rules (spec §5), never instead of them
    assert sel.reasons["/stock:TestPicking"] == ["ran SaleOrder.action_x, changed in psae_a/models/sale.py"]


def test_an_untraced_function_falls_back_to_the_static_rule():
    sel = select_tests(SALE_CHANGE, TESTS, SCOPE, ROOTS, INDEX, "18.0", impact=lambda functions: {})
    assert "/sale:TestSale" in sel.specs  # never reached by any test (new code): static rule (b)


def test_without_impact_data_selection_is_unchanged():
    assert select_tests(SALE_CHANGE, TESTS, SCOPE, ROOTS, INDEX, "18.0").specs == \
        select_tests(ChangeSet(modules=SALE_CHANGE.modules, touched=SALE_CHANGE.touched), TESTS, SCOPE, ROOTS,
                     INDEX, "18.0").specs


def test_a_touched_model_with_a_client_report_selects_test_reports():
    tests = {**TESTS, "psae_a": ModuleIndex("psae_a", ("sale.order",), (tc("psae_a", "TestA", ("sale.order",)),),
                                            reports=("sale.order",))}
    sel = select_tests(ChangeSet(modules=["psae_c"], touched={"sale.order": ["psae_c/models/x.py: field x"]}),
                       tests, SCOPE, ROOTS, INDEX, "18.0")
    assert sel.reasons["/base:TestReports"] == [
        "renders every report; sale.order has a client report in psae_a"]
    plain = select_tests(ChangeSet(modules=["psae_c"], touched={"stock.picking": ["psae_c/models/x.py: f"]}),
                         tests, SCOPE, ROOTS, INDEX, "18.0")
    assert "/base:TestReports" not in plain.specs


def test_a_touched_model_selects_the_tests_of_models_delegating_to_it():
    from odoo_ci.index import ModelDecl

    tests = {**TESTS, "psae_c": ModuleIndex("psae_c", ("acme.member",), (tc("psae_c", "TestMember", ("acme.member",)),),
                                            decls=(ModelDecl("acme.member", (), (), (), delegates=("res.partner",)),))}
    sel = select_tests(ChangeSet(modules=["psae_a"], touched={"res.partner": ["psae_a/models/p.py: field x"]}),
                       tests, SCOPE, ROOTS, INDEX, "18.0")
    assert "delegates to res.partner (_inherits), changed in psae_a/models/p.py: field x" in \
        sel.reasons["/psae_c:TestMember"]


def test_models_changed_only_in_their_views_are_not_listed_as_additive():
    sel = select(ChangeSet(modules=["psae_a"], additive={"sale.order": ["psae_a/models/s.py: own field x"]},
                           view_touched={"sale.order": ["psae_a/views/v.xml: view v"]}))
    assert sel.additive == {}


def test_a_high_impact_change_reaches_every_class_using_a_model_that_delegates_to_it():
    from odoo_ci.index import ModelDecl

    tests = {**TESTS, "psae_c": ModuleIndex("psae_c", ("acme.member",), (),
                                            decls=(ModelDecl("acme.member", (), (), (), delegates=("res.partner",)),)),
             "stock": ModuleIndex("stock", ("stock.picking",), (tc("stock", "TestMembers", ("acme.member",)),))}
    sel = select_tests(ChangeSet(modules=["psae_a"], blast={"res.partner": ["psae_a/models/p.py: required field x"]}),
                       tests, SCOPE, ROOTS, INDEX, "18.0")
    assert sel.reasons["/stock:TestMembers"] == [
        "delegates to res.partner (_inherits); high-impact change: psae_a/models/p.py: required field x"]


def test_dropped_specs_keep_the_selection_as_chosen():
    from odoo_ci.selector import drop_specs

    sel = {"specs": ["/a", "/b:TestB"], "reasons": {"/a": ["x"], "/b:TestB": ["y"]}, "additive": {}}
    assert drop_specs(sel, ["/b:TestB"], "not installed") == {**sel, "dropped": {"/b:TestB": "not installed"}}
