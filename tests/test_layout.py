from odoo_ci import layout


def make_tree(root, *dirs, venvs=()):
    for name in dirs:
        (root / name / ".git").mkdir(parents=True)
    for name in venvs:
        (root / name / "bin").mkdir(parents=True)
        (root / name / "bin" / "python").write_text("")


def test_detect_finds_the_usual_layout_across_roots(tmp_path):
    make_tree(tmp_path, "odoo-18.0", "enterprise-18.0", "odoo-17.0", venvs=["venv-18.0"])
    other = tmp_path / "other"
    make_tree(other, "design-themes-18.0", "odoo-18.0")
    found = layout.detect([tmp_path, other, tmp_path / "missing"])
    assert found == {
        "17.0": {"venv": None, "sources": {"odoo": tmp_path / "odoo-17.0"}},
        "18.0": {"venv": tmp_path / "venv-18.0",
                 "sources": {"odoo": tmp_path / "odoo-18.0", "enterprise": tmp_path / "enterprise-18.0",
                             "design-themes": other / "design-themes-18.0"}},
    }
