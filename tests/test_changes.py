from odoo_ci.changes import analyse_changes
from odoo_ci.gitutil import changed_paths, export_tree
from odoo_ci.index import ModelDecl, ModuleIndex, model_members
from odoo_ci.manifest import scan_addons
from odoo_ci.testspec import changed_modules, module_for_path
from tests.helpers import commit_all, git, make_repo, manifest

SALE = '''from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    note_x = fields.Char()

    def action_x(self):
        return True


class Partner(models.Model):
    _inherit = "res.partner"

    flag = fields.Boolean()
'''

VIEWS = '''<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <record id="view_order_form_x" model="ir.ui.view">
        <field name="name">sale.order.form.x</field>
        <field name="model">sale.order</field>
        <field name="arch" type="xml"><form><field name="note_x"/></form></field>
    </record>
    <record id="action_x" model="ir.actions.act_window">
        <field name="name">X</field>
        <field name="res_model">sale.order</field>
    </record>
</odoo>
'''

ACCESS = "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink\n" \
         "access_order_x,order x,sale.model_sale_order,base.group_user,1,0,0,0\n"

KNOWN = {"sale.order", "res.partner", "stock.picking", "ir.actions.act_window"}


def repo_with_module(tmp_path):
    files = {
        "README.md": "readme\n",
        "psae_x/__init__.py": "",
        "psae_x/__manifest__.py": manifest(depends=["sale"]),
        "psae_x/models/sale.py": SALE,
        "psae_x/views/sale.xml": VIEWS,
        "psae_x/security/ir.model.access.csv": ACCESS,
        "psae_x/static/src/x.js": 'import { patch } from "@web/core/utils/patch";\n',
        "psae_x/tests/__init__.py": "",
    }
    repo = make_repo(tmp_path / "psae-acme", files, branch="18.0-x")
    return repo, git(repo, "rev-parse", "HEAD")


def analyse(repo, base):
    index = scan_addons([repo])
    return analyse_changes(repo, base, changed_paths(repo, base), index, KNOWN)


def edit(repo, rel, old, new):
    path = repo / rel
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def test_a_changed_method_touches_only_its_model(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "return True", "return False")
    changes = analyse(repo, base)
    assert changes.modules == ["psae_x"]
    assert changes.touched == {"sale.order": ["psae_x/models/sale.py: class SaleOrder"]}
    assert changes.blast == {}


def test_write_override_and_required_field_are_high_impact(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    def action_x(self):",
         "    def write(self, vals):\n        return super().write(vals)\n\n    def action_x(self):")
    edit(repo, "psae_x/models/sale.py", "    flag = fields.Boolean()",
         "    flag = fields.Boolean()\n    ref_y = fields.Char(required=True)")
    changes = analyse(repo, base)
    assert changes.blast == {
        "sale.order": ["psae_x/models/sale.py: write() override in SaleOrder"],
        "res.partner": ["psae_x/models/sale.py: required field ref_y in Partner"],
    }


def test_view_change_and_record_rule(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/views/sale.xml", '<field name="note_x"/>', '<field name="note_x" invisible="1"/>')
    edit(repo, "psae_x/views/sale.xml", "</odoo>",
         '    <record id="rule_x" model="ir.rule">\n        <field name="name">x</field>\n'
         '        <field name="model_id" ref="sale.model_sale_order"/>\n    </record>\n</odoo>')
    changes = analyse(repo, base)
    assert changes.views == ["psae_x/views/sale.xml: view_order_form_x"]
    assert changes.view_touched == {"sale.order": ["psae_x/views/sale.xml: view view_order_form_x"]}
    assert changes.touched == {}
    assert changes.blast == {"sale.order": ["psae_x/views/sale.xml: record rule rule_x"]}


def test_access_rule_change_is_high_impact(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/security/ir.model.access.csv", "1,0,0,0", "1,1,0,0")
    changes = analyse(repo, base)
    assert list(changes.blast) == ["sale.order"]
    assert "access rule access_order_x" in changes.blast["sale.order"][0]


def test_new_dependency_and_assets(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/__manifest__.py", "'sale'", "'sale', 'stock'")
    (repo / "psae_x/static/src/x.js").write_text(
        'import { patch } from "@web/core/utils/patch";\nimport { Chatter } from "@mail/chatter";\n')
    changes = analyse(repo, base)
    assert list(changes.added_deps) == ["stock"]
    assert changes.assets == ["psae_x/static/src/x.js"]
    assert set(changes.patched) == {"mail", "web"}


def test_untracked_and_deleted_files_count(tmp_path):
    repo, base = repo_with_module(tmp_path)
    (repo / "psae_x/models/picking.py").write_text(
        'from odoo import models\n\n\nclass Picking(models.Model):\n    _inherit = "stock.picking"\n')
    (repo / "psae_x/models/sale.py").unlink()
    changes = analyse(repo, base)
    assert set(changes.touched) == {"stock.picking", "sale.order", "res.partner"}


def test_unparsable_working_file_is_noted_and_its_module_still_counts(tmp_path):
    repo, base = repo_with_module(tmp_path)
    (repo / "psae_x/models/sale.py").write_text(SALE + "\n    def broken(:\n")
    (repo / "psae_x/views/sale.xml").write_text("<odoo><record")
    changes = analyse(repo, base)
    assert changes.modules == ["psae_x"]
    assert any("psae_x/models/sale.py" in n for n in changes.notes)
    assert any("psae_x/views/sale.xml" in n for n in changes.notes)


def test_files_outside_modules_are_ignored(tmp_path):
    repo, base = repo_with_module(tmp_path)
    (repo / "README.md").write_text("changed\n")
    changes = analyse(repo, base)
    assert changes.modules == [] and changes.touched == {}


def test_module_for_path_and_changed_modules_agree(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    index = scan_addons([repo])
    assert module_for_path("psae_x/models/sale.py", repo, index) == "psae_x"
    assert module_for_path("README.md", repo, index) is None
    assert changed_modules(["psae_x/models/sale.py", "README.md"], repo, index) == ["psae_x"]


def test_a_file_moved_to_another_module_changes_both(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    (repo / "psae_y").mkdir()
    (repo / "psae_y/__init__.py").write_text("")
    (repo / "psae_y/__manifest__.py").write_text(manifest(depends=["sale"]))
    base = commit_all(repo, "add psae_y")
    (repo / "psae_y/models").mkdir()
    git(repo, "mv", "psae_x/models/sale.py", "psae_y/models/sale.py")
    commit_all(repo, "move sale.py")
    changes = analyse(repo, base)
    assert changes.modules == ["psae_x", "psae_y"]
    assert "psae_x/models/sale.py: class SaleOrder" in changes.touched["sale.order"]


def test_a_moved_submodule_pointer_marks_its_modules_changed(tmp_path):
    repo, base = repo_with_module(tmp_path)
    (repo / "sub" / "psae_s").mkdir(parents=True)
    (repo / "sub/psae_s/__init__.py").write_text("")
    (repo / "sub/psae_s/__manifest__.py").write_text(manifest())
    index = scan_addons([repo, repo / "sub"])
    assert analyse_changes(repo, base, ["sub"], index, KNOWN).modules == ["psae_s"]


def test_a_configured_external_diff_or_color_does_not_hide_changed_lines(tmp_path):
    repo, base = repo_with_module(tmp_path)
    git(repo, "config", "diff.external", "true")
    git(repo, "config", "color.diff", "always")
    edit(repo, "psae_x/models/sale.py", "return True", "return False")
    assert analyse(repo, base).touched == {"sale.order": ["psae_x/models/sale.py: class SaleOrder"]}


def test_a_changed_binary_file_does_not_break_the_analysis(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    font = repo / "psae_x/static/fonts/x.ttf"
    font.parent.mkdir(parents=True)
    font.write_bytes(b"\x00\x01\xd6\xff font v1")
    base = commit_all(repo, "add a font")
    font.write_bytes(b"\x00\x01\xd6\xff font v2")
    changes = analyse(repo, base)
    assert changes.modules == ["psae_x"]


MEMBERS = model_members({
    "sale": ModuleIndex("sale", ("sale.order",), (), decls=(
        ModelDecl("sale.order", ("name", "state"), ("action_confirm",), ("mail.thread",)),)),
    "mail": ModuleIndex("mail", ("mail.thread",), (), decls=(
        ModelDecl("mail.thread", (), ("message_post",), ()),)),
    "base": ModuleIndex("base", ("res.partner",), (), decls=(
        ModelDecl("res.partner", ("name", "email"), (), ()),)),
}, frozenset({"copy", "default_get", "create", "write", "unlink"}))


def classify(repo, base):
    index = scan_addons([repo])
    return analyse_changes(repo, base, changed_paths(repo, base), index, KNOWN, members=MEMBERS)


def test_own_fields_and_methods_are_additive(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "return True", "return False")
    changes = classify(repo, base)
    assert changes.touched == {} and changes.blast == {}
    assert changes.additive == {"sale.order": ["psae_x/models/sale.py: own method action_x() in SaleOrder"]}


def test_a_new_class_with_only_own_members_is_additive(tmp_path):
    repo, base = repo_with_module(tmp_path)
    (repo / "psae_x/models/picking.py").write_text(
        'from odoo import fields, models\n\n\nclass Picking(models.Model):\n    _inherit = "stock.picking"\n\n'
        '    x_ref = fields.Char(default="X")\n\n    def _x_label(self):\n        return self.x_ref\n')
    changes = classify(repo, base)
    assert changes.touched == {} and changes.blast == {}
    assert changes.additive == {"stock.picking": ["psae_x/models/picking.py: _inherit in Picking",
                                                  "psae_x/models/picking.py: own field x_ref in Picking",
                                                  "psae_x/models/picking.py: own method _x_label() in Picking"]}


def test_overrides_of_other_modules_mixins_and_the_orm_touch(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    def action_x(self):",
         "    def action_confirm(self):\n        return super().action_confirm()\n\n"
         "    def message_post(self, **kwargs):\n        return super().message_post(**kwargs)\n\n"
         "    def copy(self, default=None):\n        return super().copy(default)\n\n"
         "    def default_get(self, fields):\n        return {}\n\n"  # replaces the ORM's, no super()
         "    def action_x(self):")
    changes = classify(repo, base)
    assert changes.touched == {"sale.order": ["psae_x/models/sale.py: action_confirm() override in SaleOrder",
                                              "psae_x/models/sale.py: message_post() override in SaleOrder",
                                              "psae_x/models/sale.py: copy() override in SaleOrder",
                                              "psae_x/models/sale.py: default_get() override in SaleOrder"]}
    assert changes.additive == {}


def test_an_own_helper_used_by_other_client_code_touches(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    (repo / "psae_x/models/sale.py").write_text(
        'from odoo import models\n\n\nclass SaleOrder(models.Model):\n    _inherit = "sale.order"\n\n'
        '    def action_confirm(self):\n        self._x_check()\n        return super().action_confirm()\n\n'
        '    def _x_check(self):\n        return True\n')
    base = commit_all(repo, "override calling a helper")
    edit(repo, "psae_x/models/sale.py", "        return True", "        return False")
    changes = classify(repo, base)
    assert changes.touched == {
        "sale.order": ["psae_x/models/sale.py: _x_check() used by other client code, in SaleOrder"]}
    assert changes.additive == {}


def test_stored_computes_required_fields_and_computed_defaults_are_not_additive(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    note_x = fields.Char()\n",
         '    note_x = fields.Char()\n'
         '    total_x = fields.Float(compute="_compute_total_x", store=True)\n'
         '    label_x = fields.Char(compute="_compute_label_x")\n'
         '    ref_x = fields.Char(required=True)\n'
         '    when_x = fields.Date(default=lambda self: fields.Date.today())\n\n'
         '    def _compute_total_x(self):\n        self.total_x = 0\n\n'
         '    def _compute_label_x(self):\n        self.label_x = ""\n')
    changes = classify(repo, base)
    p = "psae_x/models/sale.py"
    assert changes.blast == {"sale.order": [f"{p}: stored computed field total_x in SaleOrder",
                                            f"{p}: required field ref_x in SaleOrder",
                                            f"{p}: _compute_total_x() computes stored field total_x in SaleOrder"]}
    assert changes.touched == {"sale.order": [f"{p}: field when_x with a computed default in SaleOrder",
                                              f"{p}: _compute_label_x() computes field label_x in SaleOrder"]}
    assert changes.additive == {"sale.order": [f"{p}: own field label_x in SaleOrder"]}


def test_a_removed_override_and_a_class_attribute_touch(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    head = 'from odoo import models\n\n\nclass SaleOrder(models.Model):\n    _inherit = "sale.order"\n'
    (repo / "psae_x/models/sale.py").write_text(
        head + '\n    def action_confirm(self):\n        return super().action_confirm()\n')
    base = commit_all(repo, "an override")
    (repo / "psae_x/models/sale.py").write_text(head + '    _order = "date_order desc"\n')
    changes = classify(repo, base)
    assert changes.touched == {"sale.order": ["psae_x/models/sale.py: action_confirm() override in SaleOrder",
                                              "psae_x/models/sale.py: _order changed in SaleOrder"]}


OVERRIDE = ('from odoo import fields, models\n\n\nclass SaleOrder(models.Model):\n    _inherit = "sale.order"\n\n'
            '    x_disc = fields.Float(default=0.0)\n\n'
            '    def action_confirm(self):\n        self.x_disc\n        return super().action_confirm()\n')


def repo_with_override(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    (repo / "psae_x/models/sale.py").write_text(OVERRIDE)
    return repo, commit_all(repo, "an override reading an own field")


def test_a_class_moved_to_another_model_still_touches_the_one_it_left(tmp_path):
    repo, base = repo_with_override(tmp_path)
    edit(repo, "psae_x/models/sale.py", '_inherit = "sale.order"', '_inherit = "res.partner"')
    changes = classify(repo, base)
    assert "psae_x/models/sale.py: action_confirm() override in SaleOrder" in changes.touched["sale.order"]


def test_a_class_given_its_own_name_still_touches_the_model_it_extended(tmp_path):
    repo, base = repo_with_override(tmp_path)
    edit(repo, "psae_x/models/sale.py", '    _inherit = "sale.order"\n',
         '    _name = "x.order"\n    _inherit = "sale.order"\n')
    changes = classify(repo, base)
    assert "psae_x/models/sale.py: action_confirm() override in SaleOrder" in changes.touched["sale.order"]


def test_an_existing_own_field_used_by_client_code_touches_when_changed_or_removed(tmp_path):
    repo, base = repo_with_override(tmp_path)
    used = ["psae_x/models/sale.py: field x_disc used by other client code, in SaleOrder"]
    edit(repo, "psae_x/models/sale.py", "default=0.0", "default=10.0")
    assert classify(repo, base).touched == {"sale.order": used}
    edit(repo, "psae_x/models/sale.py", "    x_disc = fields.Float(default=10.0)\n", "")
    assert classify(repo, base).touched == {"sale.order": used}


def test_a_compute_of_a_redefined_field_is_high_impact(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    def action_x(self):",
         '    state = fields.Selection(compute="_x_state")\n\n    def _x_state(self):\n        pass\n\n'
         "    def action_x(self):")
    changes = classify(repo, base)
    assert changes.blast == {"sale.order": [("psae_x/models/sale.py: _x_state() computes redefined field state "
                                             "in SaleOrder")]}
    assert changes.touched == {"sale.order": ["psae_x/models/sale.py: field state redefined in SaleOrder"]}


def test_an_own_helper_called_from_a_qweb_template_touches(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    (repo / "psae_x/views/report.xml").write_text(
        '<odoo>\n    <template id="report_x" inherit_id="account.report_invoice_document">\n'
        '        <xpath expr="//div" position="inside"><span t-out="o._x_amount(2)"/></xpath>\n'
        '    </template>\n</odoo>\n')
    edit(repo, "psae_x/models/sale.py", "    def action_x(self):",
         "    def _x_amount(self, digits):\n        return 1\n\n    def action_x(self):")
    base = commit_all(repo, "a helper used by a report")
    edit(repo, "psae_x/models/sale.py", "        return 1", "        return 2")
    changes = classify(repo, base)
    assert changes.touched == {"sale.order": [("psae_x/models/sale.py: _x_amount() used by other client code, "
                                               "in SaleOrder")]}


def test_analyse_changes_of_a_commit_read_the_export_not_the_working_tree(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "return True", "return False")
    head = commit_all(repo, "change action_x")
    edit(repo, "psae_x/models/sale.py", "    flag = fields.Boolean()",
         "    flag = fields.Boolean()\n    ref_y = fields.Char(required=True)")  # not committed
    export = tmp_path / "exp"
    export_tree(repo, head, export)
    changes = analyse_changes(repo, base, changed_paths(repo, base, head=head), scan_addons([export]), KNOWN,
                              tree=export, head=head)
    assert changes.modules == ["psae_x"]
    assert changes.touched == {"sale.order": ["psae_x/models/sale.py: class SaleOrder"]}
    assert changes.blast == {}


def test_a_view_change_touches_its_model_through_view_touched(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/views/sale.xml", '<field name="note_x"/>', '<field name="note_x" invisible="1"/>')
    changes = analyse(repo, base)
    assert changes.views == ["psae_x/views/sale.xml: view_order_form_x"]
    assert changes.view_touched == {"sale.order": ["psae_x/views/sale.xml: view view_order_form_x"]}
    assert changes.touched == {} and changes.reports == []


def test_report_templates_and_actions_are_report_changes(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    (repo / "psae_x/views/report.xml").write_text(
        '<odoo>\n'
        '    <record id="action_report_x" model="ir.actions.report">\n'
        '        <field name="name">X</field>\n        <field name="model">sale.order</field>\n'
        '    </record>\n'
        '    <template id="report_x_document">\n'
        '        <t t-call="web.external_layout"><div>x</div></t>\n'
        '    </template>\n'
        '    <template id="website_x"><div>site</div></template>\n'
        '</odoo>\n')
    base = commit_all(repo, "reports")
    edit(repo, "psae_x/views/report.xml", "<field name=\"name\">X</field>", "<field name=\"name\">Y</field>")
    edit(repo, "psae_x/views/report.xml", "<div>x</div>", "<div>y</div>")
    edit(repo, "psae_x/views/report.xml", "<div>site</div>", "<div>web</div>")
    changes = analyse(repo, base)
    assert changes.reports == ["psae_x/views/report.xml: action_report_x",
                               "psae_x/views/report.xml: report_x_document"]
    assert "psae_x/views/report.xml: website_x" in changes.views


def test_inherited_report_templates_are_report_changes(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    (repo / "psae_x/views/report_inherit.xml").write_text(
        '<odoo>\n'
        '    <template id="layout_x" inherit_id="web.external_layout_standard">\n'
        '        <xpath expr="//div" position="inside"><span>x</span></xpath>\n'
        '    </template>\n'
        '    <template id="so_x" inherit_id="sale.report_saleorder_document">\n'
        '        <xpath expr="//div" position="inside"><span>x</span></xpath>\n'
        '    </template>\n'
        '    <record id="view_report_x" model="ir.ui.view">\n'
        '        <field name="inherit_id" ref="account.report_invoice_document"/>\n'
        '        <field name="arch" type="xml"><xpath expr="//div" position="inside"><span>x</span></xpath></field>\n'
        '    </record>\n'
        '    <template id="portal_x" inherit_id="portal.portal_my_home">\n'
        '        <xpath expr="//div" position="inside"><span>x</span></xpath>\n'
        '    </template>\n'
        '</odoo>\n')
    base = commit_all(repo, "report inherits")
    text = (repo / "psae_x/views/report_inherit.xml").read_text().replace("<span>x</span>", "<span>y</span>")
    (repo / "psae_x/views/report_inherit.xml").write_text(text)
    changes = analyse(repo, base)
    assert changes.reports == ["psae_x/views/report_inherit.xml: layout_x", "psae_x/views/report_inherit.xml: so_x",
                               "psae_x/views/report_inherit.xml: view_report_x"]


def test_blank_lines_and_comments_inside_a_class_touch_nothing(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    note_x = fields.Char()\n",
         "    note_x = fields.Char()\n\n    # a note for later\n\n")
    changes = classify(repo, base)
    assert changes.touched == {} and changes.blast == {}
    assert changes.additive == {"sale.order": ["psae_x/models/sale.py: comments or blank lines in SaleOrder"]}


def test_a_changed_class_header_still_touches(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "class SaleOrder(models.Model):", "class SaleOrder(models.AbstractModel):")
    changes = classify(repo, base)
    assert changes.touched == {"sale.order": ["psae_x/models/sale.py: bases of SaleOrder changed"]}


def test_a_base_class_change_with_a_body_change_is_touched(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "class SaleOrder(models.Model):", "class SaleOrder(models.AbstractModel):")
    edit(repo, "psae_x/models/sale.py", "return True", "return False")
    changes = classify(repo, base)
    assert changes.touched == {"sale.order": ["psae_x/models/sale.py: bases of SaleOrder changed"]}
    assert changes.additive == {"sale.order": ["psae_x/models/sale.py: own method action_x() in SaleOrder"]}


def test_a_field_declared_with_an_imported_class_is_classified_as_a_field(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "from odoo import api, fields, models\n",
         "from odoo import api, fields, models\nfrom odoo.fields import Char\n")
    base = commit_all(repo, "import Char")
    edit(repo, "psae_x/models/sale.py", "    note_x = fields.Char()\n", "    note_x = fields.Char()\n    note_y = Char()\n")
    changes = classify(repo, base)
    assert changes.touched == {} and changes.additive == {"sale.order": ["psae_x/models/sale.py: own field note_y in SaleOrder"]}


def test_changed_functions_are_recorded_on_both_sides(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "return True", "return False")
    edit(repo, "psae_x/models/sale.py", "    flag = fields.Boolean()", "    flag = fields.Boolean(default=True)")
    changes = classify(repo, base)
    assert changes.functions == {"sale.order": {("psae_x/models/sale.py", "SaleOrder.action_x")}}  # not the field


def test_own_fields_with_orm_meaningful_names_touch(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    flag = fields.Boolean()\n",
         "    flag = fields.Boolean()\n    active = fields.Boolean(default=True)\n    parent_id = fields.Many2one('res.partner')\n")
    changes = classify(repo, base)
    p = "psae_x/models/sale.py"
    assert changes.touched == {"res.partner": [f"{p}: field active changes ORM behaviour in Partner",
                                               f"{p}: field parent_id changes ORM behaviour in Partner"]}


def test_a_selection_default_outside_its_keys_is_high_impact(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    flag = fields.Boolean()\n",
         "    flag = fields.Boolean()\n"
         "    kind_x = fields.Selection([('a', 'A'), ('b', 'B')], default='c')\n"
         "    kind_y = fields.Selection(selection=[('a', 'A')], default='a')\n")
    changes = classify(repo, base)
    assert changes.blast == {"res.partner": ["psae_x/models/sale.py: invalid default 'c' of kind_x in Partner"]}
    assert changes.additive == {"res.partner": ["psae_x/models/sale.py: own field kind_y in Partner"]}


STORED_ELSEWHERE = model_members({
    "sale": ModuleIndex("sale", ("sale.order",), (), decls=(
        ModelDecl("sale.order", ("amount_total",), ("_amount_all",), (), stored_computes=("_amount_all",)),)),
}, frozenset())


def test_a_method_computing_a_stored_field_declared_elsewhere_is_high_impact(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    def action_x(self):",
         "    def _amount_all(self):\n        return super()._amount_all()\n\n    def action_x(self):")
    changes = analyse_changes(repo, base, changed_paths(repo, base), scan_addons([repo]), KNOWN,
                              members=STORED_ELSEWHERE)
    assert changes.blast == {"sale.order": [
        "psae_x/models/sale.py: _amount_all() computes a stored field declared elsewhere, in SaleOrder"]}


def test_a_required_field_declared_with_an_imported_class_is_high_impact_without_an_index(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "from odoo import api, fields, models\n",
         "from odoo import api, fields, models\nfrom odoo.fields import Char\n")
    base = commit_all(repo, "import Char")
    edit(repo, "psae_x/models/sale.py", "    note_x = fields.Char()\n", "    note_x = fields.Char()\n    ref_y = Char(required=True)\n")
    changes = analyse(repo, base)
    assert changes.blast == {"sale.order": ["psae_x/models/sale.py: required field ref_y in SaleOrder"]}


INHERITED_VIEW = '''<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <record id="view_order_form_y" model="ir.ui.view">
        <field name="inherit_id" ref="sale.view_order_form"/>
        <field name="arch" type="xml"><field name="note" position="after"/></field>
    </record>
    <record id="view_unknown_y" model="ir.ui.view">
        <field name="inherit_id" ref="other.view_nobody_knows"/>
        <field name="arch" type="xml"><field name="x" position="after"/></field>
    </record>
</odoo>
'''


def test_an_inherited_view_without_model_touches_its_parents_model(tmp_path):
    repo, base = repo_with_module(tmp_path)
    (repo / "psae_x/views/inherit.xml").write_text(INHERITED_VIEW)
    changes = analyse_changes(repo, base, changed_paths(repo, base), scan_addons([repo]), KNOWN,
                              view_models={"sale.view_order_form": "sale.order"})
    assert changes.view_touched == {"sale.order": ["psae_x/views/inherit.xml: view view_order_form_y"]}
    assert changes.views == ["psae_x/views/inherit.xml: view_order_form_y",
                             "psae_x/views/inherit.xml: view_unknown_y"]


def test_a_comment_only_edit_inside_a_method_is_additive(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "        return True", "        # always confirm\n        return True")
    changes = classify(repo, base)
    assert changes.touched == {} and changes.blast == {}
    assert changes.additive == {"sale.order": ["psae_x/models/sale.py: comments or blank lines in SaleOrder"]}


def test_a_file_starting_with_blank_lines_keeps_old_line_numbers(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    head = '\n\n\nfrom odoo import models\n\n\nclass SaleOrder(models.Model):\n    _inherit = "sale.order"\n'
    (repo / "psae_x/models/sale.py").write_text(
        head + '\n    def action_x(self):\n        return 1\n\n    def action_confirm(self):\n        return super().action_confirm()\n')
    base = commit_all(repo, "blank lines first")
    (repo / "psae_x/models/sale.py").write_text(head + '\n    def action_x(self):\n        return 1\n')
    changes = classify(repo, base)
    assert changes.touched == {"sale.order": ["psae_x/models/sale.py: action_confirm() override in SaleOrder"]}
    assert changes.additive == {}


def test_a_form_feed_does_not_shift_line_numbers(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    text = SALE.replace("from odoo import api, fields, models\n", "from odoo import api, fields, models  # \x0c page\n")
    (repo / "psae_x/models/sale.py").write_text(text)
    base = commit_all(repo, "a form feed")
    edit(repo, "psae_x/models/sale.py", "    note_x = fields.Char()\n", "    note_x = fields.Char()\n    # later\n")
    changes = classify(repo, base)
    assert changes.touched == {} and changes.additive == {
        "sale.order": ["psae_x/models/sale.py: comments or blank lines in SaleOrder"]}


def test_a_line_starting_with_a_hash_inside_a_string_is_code(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    def action_x(self):\n        return True",
         '    def action_x(self):\n        return """\n#header { color: red; }\n"""')
    base = commit_all(repo, "a css string")
    edit(repo, "psae_x/models/sale.py", "#header { color: red; }", "#header { color: blue; }")
    changes = classify(repo, base)
    assert changes.additive == {"sale.order": ["psae_x/models/sale.py: own method action_x() in SaleOrder"]}


def test_a_star_import_from_odoo_fields_still_declares_fields(tmp_path):
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "from odoo import api, fields, models\n",
         "from odoo import api, fields, models\nfrom odoo.fields import *\n")
    base = commit_all(repo, "star import")
    edit(repo, "psae_x/models/sale.py", "    note_x = fields.Char()\n", "    note_x = fields.Char()\n    ref_y = Char(required=True)\n")
    changes = classify(repo, base)
    assert changes.blast == {"sale.order": ["psae_x/models/sale.py: required field ref_y in SaleOrder"]}


def test_a_method_computing_a_stored_field_of_another_class_of_its_module_is_high_impact(tmp_path):
    members = model_members({
        "psae_x": ModuleIndex("psae_x", ("sale.order",), (), decls=(
            ModelDecl("sale.order", ("total_x",), (), (), stored_computes=("_x_total",)),)),
    }, frozenset())
    repo, base = repo_with_module(tmp_path)
    edit(repo, "psae_x/models/sale.py", "    def action_x(self):",
         "    def _x_total(self):\n        self.total_x = 1\n\n    def action_x(self):")
    changes = analyse_changes(repo, base, changed_paths(repo, base), scan_addons([repo]), KNOWN, members=members)
    assert changes.blast == {"sale.order": [
        "psae_x/models/sale.py: _x_total() computes a stored field declared elsewhere, in SaleOrder"]}


def test_functions_of_nested_classes_and_rebased_classes_are_recorded_as_the_tracer_names_them(tmp_path):
    repo, _ = repo_with_module(tmp_path)
    (repo / "psae_x/models/sale.py").write_text(
        'from odoo import models\n\n\nclass Holder:\n    class SaleOrder(models.Model):\n        _inherit = "sale.order"\n\n'
        '        def action_x(self):\n            return 1\n\n        def action_y(self):\n            return 2\n')
    base = commit_all(repo, "a nested model class")
    edit(repo, "psae_x/models/sale.py", "            return 1", "            return 3")
    changes = classify(repo, base)
    assert changes.functions == {"sale.order": {("psae_x/models/sale.py", "Holder.SaleOrder.action_x")}}

    commit_all(repo, "x")
    base = git(repo, "rev-parse", "HEAD")
    edit(repo, "psae_x/models/sale.py", "class SaleOrder(models.Model):", "class SaleOrder(models.AbstractModel):")
    changes = classify(repo, base)
    assert changes.functions == {"sale.order": {("psae_x/models/sale.py", "Holder.SaleOrder.action_x"),
                                                ("psae_x/models/sale.py", "Holder.SaleOrder.action_y")}}
