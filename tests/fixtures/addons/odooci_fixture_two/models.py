from odoo import fields, models


class ResPartnerIndustry(models.Model):
    """A NOT NULL column from a module loaded after odooci_fixture, on a model odooci_fixture does
    not define (so `-u odooci_fixture` keeps the constraint): on a database where both are
    installed, odooci_fixture's at_install tests insert without it while odooci_fixture_two is not
    loaded yet (like sale_stock's res.config.settings.default_picking_policy)."""
    _inherit = "res.partner.industry"

    odooci_late = fields.Char(required=True, default="late")

    # an unknown field parameter: Odoo logs a WARNING at every registry load (runbot: yellow)
    odooci_noisy = fields.Char(odooci_unknown=True)
