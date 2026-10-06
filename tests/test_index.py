from odoo_ci.index import index_cache_dir, index_module, load_index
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
