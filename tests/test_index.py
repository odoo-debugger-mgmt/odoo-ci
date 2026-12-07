import json

from odoo_ci.index import (
    ModelDecl,
    ModuleIndex,
    index_cache_dir,
    index_module,
    load_index,
    model_members,
    orm_members,
)
from odoo_ci.index import MAGIC_FIELDS
from odoo_ci.manifest import module_info
from tests.helpers import manifest, write_files

MODELS = '''
from odoo import fields, models


class Order(models.Model):
    _inherit = "sale.order"


class Thing(models.Model):
    _name = "acme.thing"
    _inherit = ["mail.thread"]


class Both(models.Model):
    _inherit = ["res.partner", "res.users"]
'''

COMMON = '''
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class AcmeCommon(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.order = cls.env["sale.order"].create({})
'''

TESTS_A = '''
from odoo.tests import HttpCase, TransactionCase, tagged
from .common import AcmeCommon


class TestOrders(AcmeCommon):
    def test_confirm(self):
        self.env["account.move"].search([])


@tagged("-standard", "slow")
class TestSlow(TransactionCase):
    def test_slow(self):
        pass


class TestDefault(TransactionCase):
    def test_x(self):
        self.env.ref("base.main_company")


@tagged("post_install", "-at_install")
class TestUi(HttpCase):
    def test_tour(self):
        self.start_tour("/odoo", "acme_tour")
'''

UNUSED = '''
from odoo.tests import TransactionCase


class TestNever(TransactionCase):
    def test_n(self):
        pass
'''


def make_module(root, files):
    write_files(root / "acme", {"__manifest__.py": manifest(), "__init__.py": "", **files})
    return module_info(root / "acme")


def test_models_defined_or_extended(tmp_path):
    info = make_module(tmp_path, {"models/order.py": MODELS, "tests/__init__.py": ""})
    # Thing defines acme.thing; it does not extend mail.thread
    assert index_module(info).models == ("acme.thing", "res.partner", "res.users", "sale.order")


def test_test_classes_tags_inheritance_browser_and_models(tmp_path):
    info = make_module(tmp_path, {"tests/__init__.py": "from . import common, test_a\n",
                                  "tests/common.py": COMMON, "tests/test_a.py": TESTS_A,
                                  "tests/test_unused.py": UNUSED})
    tests = {t.klass: t for t in index_module(info).tests}

    assert set(tests) == {"TestOrders", "TestSlow", "TestDefault", "TestUi"}  # no tests: AcmeCommon
    orders = tests["TestOrders"]
    assert orders.post_install and orders.standard and not orders.browser
    assert orders.models == ("account.move", "sale.order")  # sale.order comes from AcmeCommon
    assert not tests["TestSlow"].standard and not tests["TestSlow"].post_install
    assert not tests["TestDefault"].post_install and "base.main_company" in tests["TestDefault"].models
    assert tests["TestUi"].browser and tests["TestUi"].post_install


def test_test_subpackages_are_followed(tmp_path):
    info = make_module(tmp_path, {"tests/__init__.py": "from . import sub\n",
                                  "tests/sub/__init__.py": "from . import test_s\n",
                                  "tests/sub/test_s.py": UNUSED})
    assert [t.klass for t in index_module(info).tests] == ["TestNever"]


def test_unparsable_files_are_noted_not_fatal(tmp_path):
    info = make_module(tmp_path, {"models/broken.py": "class X(:\n", "models/order.py": MODELS,
                                  "tests/__init__.py": ""})
    index = index_module(info)
    assert "sale.order" in index.models
    assert any("broken.py" in note for note in index.notes)


def test_cacheable_modules_are_read_back_from_the_cache(tmp_path):
    info = make_module(tmp_path / "src", {"models/order.py": MODELS, "tests/__init__.py": ""})
    cache = tmp_path / "cache"
    first = load_index({"acme": info}, cache, cacheable=lambda i: True)
    (info.path / "models" / "order.py").write_text("")  # a cached module is not read again

    assert load_index({"acme": info}, cache, cacheable=lambda i: True) == first
    assert load_index({"acme": info}, cache, cacheable=lambda i: False)["acme"].models == ()
    (cache / "acme.json").write_text("{broken")
    assert load_index({"acme": info}, cache, cacheable=lambda i: True)["acme"].models == ()  # rebuilt


def test_cache_dir_depends_on_version_and_shas_not_key_order(tmp_path):
    a = index_cache_dir(tmp_path, "18.0", {"odoo": "1", "enterprise": "2"})
    assert a == index_cache_dir(tmp_path, "18.0", {"enterprise": "2", "odoo": "1"})
    assert a != index_cache_dir(tmp_path, "18.0", {"odoo": "1", "enterprise": "3"})
    assert a != index_cache_dir(tmp_path, "17.0", {"odoo": "1", "enterprise": "2"})
    assert a.parent == tmp_path / "index"


DECLS = '''
from odoo import fields, models


class Order(models.Model):
    _inherit = "sale.order"

    note = fields.Char()

    def action_x(self):
        return True


class Thing(models.Model):
    _name = "acme.thing"
    _inherit = ["mail.thread"]

    def message_post(self, **kwargs):
        return super().message_post(**kwargs)
'''


def test_model_declarations_list_fields_methods_and_mixins(tmp_path):
    info = make_module(tmp_path, {"models/x.py": DECLS, "tests/__init__.py": ""})
    assert set(index_module(info).decls) == {
        ModelDecl("sale.order", ("note",), ("action_x",), ()),
        ModelDecl("acme.thing", (), ("message_post",), ("mail.thread",)),
    }


def test_orm_members_reads_basemodel_and_its_subclasses(tmp_path):
    (tmp_path / "odoo" / "orm").mkdir(parents=True)
    (tmp_path / "odoo" / "models.py").write_text(
        "from . import fields\n\n\nclass BaseModel:\n    display_name = fields.Char()\n\n"
        "    def copy(self, default=None):\n        pass\n\n\nclass Helper:\n    def not_orm(self):\n        pass\n")
    (tmp_path / "odoo" / "orm" / "models_transient.py").write_text(
        "class TransientModel(BaseModel):\n    def _transient_vacuum(self):\n        pass\n")
    assert orm_members(tmp_path) == {"display_name", "copy", "_transient_vacuum", *MAGIC_FIELDS}


def test_the_fields_the_orm_adds_to_every_model_are_orm_members(tmp_path):
    # Odoo's metaclass adds them (_add_magic_fields): `id` or `create_uid` on a client model is an override
    assert {"id", "display_name", "create_uid", "create_date", "write_uid", "write_date"} <= orm_members(tmp_path)


def test_members_tell_overrides_from_own_names():
    tests = {
        "sale": ModuleIndex("sale", ("sale.order",), (), decls=(
            ModelDecl("sale.order", ("state",), ("action_confirm",), ("mail.thread",)),)),
        "mail": ModuleIndex("mail", ("mail.thread",), (), decls=(
            ModelDecl("mail.thread", (), ("message_post",), ()),)),
        "psae_x": ModuleIndex("psae_x", ("sale.order",), (), decls=(
            ModelDecl("sale.order", ("x_note",), ("_x_helper",), ()),)),
    }
    members = model_members(tests, frozenset({"copy"}))
    assert members.defined_elsewhere("sale.order", "action_confirm", "psae_x")
    assert members.defined_elsewhere("sale.order", "state", "psae_x")
    assert members.defined_elsewhere("sale.order", "message_post", "psae_x")  # mail.thread mixin
    assert members.defined_elsewhere("sale.order", "copy", "psae_x")  # the ORM
    assert not members.defined_elsewhere("sale.order", "_x_helper", "psae_x")  # its own
    assert members.defined_elsewhere("sale.order", "_x_helper", "sale")  # psae_x defines it


def test_a_cache_entry_without_declarations_is_rebuilt(tmp_path):
    info = make_module(tmp_path / "src", {"models/x.py": DECLS, "tests/__init__.py": ""})
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "acme.json").write_text(json.dumps({"name": "acme", "models": [], "tests": [], "notes": []}))
    loaded = load_index({"acme": info}, cache, cacheable=lambda i: True)["acme"]
    assert loaded.models == ("acme.thing", "sale.order") and len(loaded.decls) == 2
    assert load_index({"acme": info}, cache, cacheable=lambda i: True)["acme"] == loaded  # written back


def test_annotated_field_declarations_are_members(tmp_path):
    info = make_module(tmp_path, {"models/p.py": 'from odoo import fields, models\n\n\nclass Partner(models.Model):\n'
                                                 '    _inherit = "res.partner"\n\n'
                                                 '    country_id: ResCountry = fields.Many2one("res.country")\n',
                                  "tests/__init__.py": ""})
    assert index_module(info).decls == (ModelDecl("res.partner", ("country_id",), (), ()),)


FORMS = '''
from odoo.tests import TransactionCase, Form


class TestWithForm(TransactionCase):
    def test_a(self):
        with Form(self.env["sale.order"]) as order:
            order.note = "x"


class TestPlain(TransactionCase):
    def test_b(self):
        self.env["sale.order"].create({})
'''


def test_test_classes_know_whether_they_open_a_form(tmp_path):
    info = make_module(tmp_path, {"tests/__init__.py": "from . import test_forms\n", "tests/test_forms.py": FORMS})
    tests = {t.klass: t for t in index_module(info).tests}

    assert tests["TestWithForm"].forms and not tests["TestPlain"].forms
    assert index_cache_dir(tmp_path, "18.0", {"odoo": "a"}).name.endswith("-v6")


COMMON_HELPERS = '''
from odoo.tests import Form, TransactionCase


class InvoicingCommon(TransactionCase):
    def init_invoice(self, partner):
        with Form(self.env["account.move"]) as move:
            move.partner_id = partner
        return move.save()

    def plain_helper(self):
        return 1
'''

USES_HELPER = '''
from odoo.addons.other.tests.common import InvoicingCommon


class TestUsesHelper(InvoicingCommon):
    def test_a(self):
        self.init_invoice(self.env.ref("base.res_partner_1"))
        self.plain_helper()
'''


def test_form_helpers_and_the_methods_classes_call_are_indexed(tmp_path):
    info = make_module(tmp_path, {"tests/__init__.py": "from . import test_uses\n",  # common.py is not imported
                                  "tests/common.py": COMMON_HELPERS, "tests/test_uses.py": USES_HELPER})
    entry = index_module(info)
    tests = {t.klass: t for t in entry.tests}

    assert entry.form_helpers == ("init_invoice",)
    assert set(tests["TestUsesHelper"].calls) >= {"init_invoice", "plain_helper"}
    assert not tests["TestUsesHelper"].forms


COUNTS = '''
from odoo.tests import TransactionCase


class TestBase(TransactionCase):
    def test_one(self):
        pass

    def test_two(self):
        pass

    def helper(self):
        pass


class TestChild(TestBase):
    def test_three(self):
        pass
'''


def test_test_classes_count_their_test_methods(tmp_path):
    info = make_module(tmp_path, {"tests/__init__.py": "from . import test_counts\n", "tests/test_counts.py": COUNTS})
    tests = {t.klass: t for t in index_module(info).tests}

    assert (tests["TestBase"].tests, tests["TestChild"].tests) == (2, 3)
    assert index_cache_dir(tmp_path, "18.0", {"odoo": "a"}).name.endswith("-v6")


def test_fields_declared_with_imported_field_classes_are_indexed():
    import ast as _ast
    from odoo_ci.index import class_members

    node = _ast.parse("class P(models.Model):\n    _inherit = 'res.partner'\n    x_code = Char()\n"
                      "    x_ref = Many2one('res.users')\n    helper = make_helper()\n").body[0]
    assert class_members(node) == (["x_code", "x_ref"], [])


def test_methods_every_model_gets_from_the_base_model_are_defined_elsewhere():
    from odoo_ci.index import Members
    members = Members(by_model={"base": {"web": frozenset({"web_read"})},
                                "sale.order": {"psae_x": frozenset({"web_read", "x_own"})}},
                      parents={}, orm=frozenset())

    assert members.defined_elsewhere("sale.order", "web_read", "psae_x")  # `_inherit = 'base'` in web
    assert not members.defined_elsewhere("sale.order", "x_own", "psae_x")


REPORTS_XML = """<odoo>
    <record id="action_report_thing" model="ir.actions.report">
        <field name="name">Thing</field>
        <field name="model">sale.order</field>
        <field name="report_name">acme.report_thing</field>
    </record>
    <report id="old_style" model="res.partner" string="Old" report_type="qweb-pdf" name="acme.old"/>
    <record id="not_a_report" model="ir.ui.view"><field name="model">stock.picking</field></record>
</odoo>"""


def test_index_lists_the_models_a_module_reports_on(tmp_path):
    info = make_module(tmp_path, {"report/reports.xml": REPORTS_XML, "tests/data.xml": REPORTS_XML.replace(
        "sale.order", "account.move")})
    assert index_module(info).reports == ("res.partner", "sale.order")


DELEGATES = '''
from odoo import fields, models


class Member(models.Model):
    _name = "acme.member"
    _inherits = {"res.partner": "partner_id"}

    partner_id = fields.Many2one("res.partner", required=True)
    level = fields.Integer(compute="_compute_level", store=True)
    rank = fields.Integer(compute="_compute_rank")

    def _compute_level(self):
        pass
'''


def test_declarations_list_delegations_and_stored_computes(tmp_path):
    info = make_module(tmp_path, {"models/m.py": DELEGATES, "tests/__init__.py": ""})
    [decl] = index_module(info).decls
    assert decl.delegates == ("res.partner",) and decl.stored_computes == ("_compute_level",)


def test_members_follow_delegations_without_looping_and_know_stored_computes():
    tests = {
        "base": ModuleIndex("base", ("res.partner",), (), decls=(
            ModelDecl("res.partner", ("email",), (), (), delegates=("acme.member",)),)),  # a cycle
        "acme": ModuleIndex("acme", ("acme.member",), (), decls=(
            ModelDecl("acme.member", ("level",), ("_compute_level",), (), delegates=("res.partner",),
                      stored_computes=("_compute_level",)),)),
    }
    members = model_members(tests, frozenset())
    assert members.defined_elsewhere("acme.member", "email", "acme")  # through _inherits
    assert not members.defined_elsewhere("acme.member", "nothing", "acme")
    assert members.stored_compute("acme.member", "_compute_level", "psae_x")
    assert members.stored_compute("acme.member", "_compute_level", "acme")  # another class of the module may declare it
    assert not members.stored_compute("acme.member", "_compute_rank", "acme")  # not stored


def test_bare_field_classes_count_only_when_imported_from_odoo_fields(tmp_path):
    source = ('from datetime import date as Date\nfrom odoo import models\nfrom odoo.fields import Char as C\n\n\n'
              'class Partner(models.Model):\n    _inherit = "res.partner"\n\n'
              '    x_name = C()\n    x_day = Date(2026, 1, 1)\n    Json = None\n')
    info = make_module(tmp_path, {"models/p.py": source, "tests/__init__.py": ""})
    assert index_module(info).decls == (ModelDecl("res.partner", ("x_name",), (), ()),)


VIEWS_XML = """<odoo>
    <record id="view_thing_form" model="ir.ui.view">
        <field name="model">acme.thing</field>
        <field name="arch" type="xml"><form/></field>
    </record>
    <record id="sale.view_order_form_acme" model="ir.ui.view">
        <field name="model">sale.order</field>
    </record>
    <record id="view_no_model" model="ir.ui.view"><field name="inherit_id" ref="view_thing_form"/></record>
</odoo>"""


def test_index_lists_its_views_with_their_models(tmp_path):
    info = make_module(tmp_path, {"views/v.xml": VIEWS_XML, "tests/__init__.py": ""})
    assert index_module(info).views == (("acme.view_thing_form", "acme.thing"),
                                        ("sale.view_order_form_acme", "sale.order"))



def test_load_index_writes_through_a_unique_temp_name(tmp_path, monkeypatch):
    """Two lanes may index the same module of a shared cache at once: each writes its own temp file."""
    import os
    import threading
    from pathlib import Path

    write_files(tmp_path / "acme", {"__manifest__.py": manifest(), "__init__.py": ""})
    info = module_info(tmp_path / "acme")
    temps = []
    real = Path.replace

    def spy(self, target):
        temps.append(self.name)
        return real(self, target)

    monkeypatch.setattr(Path, "replace", spy)
    load_index({"acme": info}, tmp_path / "cache", cacheable=lambda i: True)

    assert temps == [f"acme.json.{os.getpid()}.{threading.get_ident()}.tmp"]
