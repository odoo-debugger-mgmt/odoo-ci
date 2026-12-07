from odoo.tests import TransactionCase, tagged
from odoo.tools import config


@tagged("post_install", "-at_install")
class TestFixtureTwo(TransactionCase):
    def test_two_pass(self):
        self.assertTrue(self.env["res.users"].search([], limit=1))

    def test_base_url_is_the_http_port(self):
        # as project's TestProjectSharingPortalAccess.test_wizard_confirm (18.0+): runbot installs and
        # tests on the same port, so the database's base URL names the port of the Odoo testing it
        base_url = self.env["ir.config_parameter"].sudo().get_param("web.base.url")
        self.assertEqual(base_url, f"http://localhost:{config['http_port']}")
