from odoo_ci.config import SourceRepo, VersionConfig
from odoo_ci.invalidation import affected
from tests.helpers import commit_all, git, make_config, make_repo, write_files


def odoo_repo(tmp_path):
    repo = make_repo(tmp_path / "odoo", {"odoo/models.py": "x = 1\n", "addons/stock/models/x.py": "a = 1\n",
                                          "addons/l10n_mx/x.py": "b = 1\n", "odoo/addons/base/models/y.py": "c = 1\n",
                                          "README.md": "odoo\n"}, branch="18.0")
    return repo, git(repo, "rev-parse", "HEAD")


def config_for(tmp_path, repo):
    return make_config(tmp_path / "data", {"18.0": VersionConfig("18.0", tmp_path / "venv", {
        "odoo": SourceRepo("odoo", repo, "18.0")})})


def change(repo, files):
    write_files(repo, files)
    return commit_all(repo, "update")


def test_affected_maps_paths_to_modules_and_framework(tmp_path):
    repo, old = odoo_repo(tmp_path)
    cfg = config_for(tmp_path, repo)
    scope = {"base", "stock", "sale"}

    stock = change(repo, {"addons/stock/models/x.py": "a = 2\n"})
    assert affected(cfg, "18.0", {"odoo": old}, {"odoo": stock}, scope) == ["odoo: stock (addons/stock/models/x.py)"]
    mx = change(repo, {"addons/l10n_mx/x.py": "b = 2\n", "README.md": "new readme\n"})
    assert affected(cfg, "18.0", {"odoo": stock}, {"odoo": mx}, scope) == []
    base = change(repo, {"odoo/addons/base/models/y.py": "c = 2\n"})
    assert affected(cfg, "18.0", {"odoo": mx}, {"odoo": base}, scope) == ["odoo: base (odoo/addons/base/models/y.py)"]
    framework = change(repo, {"odoo/models.py": "x = 2\n"})
    assert affected(cfg, "18.0", {"odoo": base}, {"odoo": framework}, scope) == ["odoo: framework (odoo/models.py)"]
    assert affected(cfg, "18.0", {"odoo": framework}, {"odoo": framework}, scope) == []


def test_unknown_commits_count_as_affected(tmp_path):
    repo, old = odoo_repo(tmp_path)
    cfg = config_for(tmp_path, repo)

    reasons = affected(cfg, "18.0", {"odoo": old}, {"odoo": "f" * 40}, {"base"})
    assert reasons and "odoo" in reasons[0]
    assert affected(cfg, "18.0", {"odoo": old}, {"odoo": old, "enterprise": "e" * 40}, {"base"})  # a new repo


def test_a_file_moved_out_of_a_module_in_scope_affects_it(tmp_path):
    repo, old = odoo_repo(tmp_path)
    cfg = config_for(tmp_path, repo)
    git(repo, "mv", "addons/stock/models/x.py", "addons/l10n_mx/moved.py")
    new = commit_all(repo, "move")

    assert affected(cfg, "18.0", {"odoo": old}, {"odoo": new}, {"stock"}) == ["odoo: stock (addons/stock/models/x.py)"]
