from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestFixtureTwo(TransactionCase):
    def test_two_pass(self):
        self.assertTrue(self.env["res.users"].search([], limit=1))
