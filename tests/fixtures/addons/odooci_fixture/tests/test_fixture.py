import logging
import time

from odoo.tests import TransactionCase, tagged

_logger = logging.getLogger(__name__)


@tagged("post_install", "-at_install")
class TestFixtureOutcomes(TransactionCase):
    def test_pass(self):
        self.assertTrue(self.env["res.partner"].create({"name": "odoo-ci"}))

    def test_fail(self):
        self.assertEqual(1, 2, "deliberate failure")

    def test_error(self):
        raise ValueError("deliberate error")

    def test_skip(self):
        self.skipTest("deliberate skip")


@tagged("post_install", "-at_install")
class TestFixtureSetupError(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        raise RuntimeError("deliberate setUpClass error")

    def test_never_runs(self):
        pass


@tagged("post_install", "-at_install")
class TestFixtureLogError(TransactionCase):
    def test_logs_error(self):
        _logger.error("deliberate stray error")


@tagged("-standard", "odooci_slow", "post_install", "-at_install")
class TestFixtureSlow(TransactionCase):
    """Only runs when asked for with --test-tags odooci_slow (used to test cancellation)."""

    def test_slow(self):
        time.sleep(120)


class TestFixtureAtInstall(TransactionCase):
    """Default tags (standard, at_install): runbot runs it in its at_install build."""

    def test_at_install(self):
        self.assertTrue(self.env["res.partner"].search([], limit=1))
