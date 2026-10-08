from odoo_ci.changes import analyse_changes
from odoo_ci.gitutil import changed_paths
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
    assert changes.touched == {"sale.order": ["psae_x/views/sale.xml: view view_order_form_x"]}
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
