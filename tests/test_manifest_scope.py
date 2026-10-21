import os
from pathlib import Path

import pytest

from odoo_ci.errors import ScopeError
from odoo_ci.manifest import module_containers, read_manifest, scan_addons
from odoo_ci.scope import (client_modules, compute_scope, dependents, modules_to_install, scope_added,
                           submodule_only_deps)
from tests.helpers import commit_all, git, make_repo, manifest, write_files


def mod(root: Path, name: str, **manifest) -> Path:
    d = root / name
    d.mkdir(parents=True)
    data = {"name": name, "version": "1.0"}
    data.update(manifest)
    (d / "__manifest__.py").write_text(repr(data))
    return d


@pytest.fixture
def std(tmp_path):
    root = tmp_path / "std"
    mod(root, "base", depends=[])
    mod(root, "product", depends=["base"])
    mod(root, "stock", depends=["product"])
    mod(root, "sale", depends=["product"])
    return root


def test_scope_is_dependency_closure_plus_base(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "acme_stock", depends=["stock"])
    index = scan_addons([client, std])
    assert compute_scope(["acme_stock"], index) == ["acme_stock", "base", "product", "stock"]


def test_auto_install_true_needs_all_depends(tmp_path, std):
    mod(std, "sale_stock", depends=["sale", "stock"], auto_install=True)
    client = tmp_path / "client"
    mod(client, "both", depends=["sale", "stock"])
    mod(client, "only_stock", depends=["stock"])
    index = scan_addons([client, std])
    assert "sale_stock" in compute_scope(["both"], index)
    assert "sale_stock" not in compute_scope(["only_stock"], index)


def test_auto_install_list_triggers_on_subset_and_pulls_its_depends(tmp_path, std):
    mod(std, "stock_bridge", depends=["stock", "sale"], auto_install=["stock"])
    client = tmp_path / "client"
    mod(client, "acme", depends=["stock"])
    scope = compute_scope(["acme"], scan_addons([client, std]))
    assert "stock_bridge" in scope and "sale" in scope


def test_missing_dependency_names_the_chain(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "acme", depends=["ghost"])
    with pytest.raises(ScopeError, match="'ghost'.*acme -> ghost"):
        compute_scope(["acme"], scan_addons([client, std]))


def test_not_installable_dependency_is_an_error(tmp_path, std):
    mod(std, "old", depends=["base"], installable=False)
    client = tmp_path / "client"
    mod(client, "acme", depends=["old"])
    with pytest.raises(ScopeError, match="'old'"):
        compute_scope(["acme"], scan_addons([client, std]))


def test_first_addons_dir_wins(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "sale", depends=["base"])
    assert scan_addons([client, std])["sale"].path == client / "sale"


def test_module_without_depends_depends_on_base(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "bare")
    assert scan_addons([client, std])["bare"].depends == ("base",)


def test_client_modules_lists_installable_root_modules(tmp_path):
    client = tmp_path / "client"
    mod(client, "a")
    mod(client, "b", installable=False)
    (client / "docs").mkdir()
    mod(client / "psae-internal", "inner")
    assert client_modules(client) == ["a"]
    assert client_modules(client, modules=("x", "y"), exclude=("y",)) == ["x"]
    assert client_modules(client, exclude=("a",)) == []


def test_module_containers_finds_dirs_holding_modules(tmp_path):
    client = tmp_path / "client"
    mod(client, "a")
    mod(client / "psae-internal", "inner")
    (client / "empty-submodule").mkdir()
    (client / ".git").mkdir()
    assert module_containers(client) == [client / "psae-internal"]


def test_module_containers_finds_nested_dirs_holding_modules(tmp_path):
    client = tmp_path / "client"
    mod(client, "a")
    mod(client / "psae-internal", "inner")
    mod(client / "odoo-ps" / "psae-internal", "deep")
    mod(client / "vendor" / "x" / "y", "deepest")          # depth 3: still found
    mod(client / "too" / "deep" / "for" / "us", "lost")    # depth 4: not searched
    (client / "odoo-ps" / "empty").mkdir()                 # uninitialized nested submodule
    assert module_containers(client) == [
        client / "odoo-ps" / "psae-internal",
        client / "psae-internal",
        client / "vendor" / "x" / "y",
    ]


def test_module_containers_skips_modules_hidden_dirs_and_node_modules(tmp_path):
    client = tmp_path / "client"
    mod(client, "a")
    mod(client / "a" / "tests", "fixture")      # inside a module: not a container
    mod(client / ".cache" / "sub", "hidden")
    mod(client / "node_modules" / "pkg", "js")
    assert module_containers(client) == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any directory")
def test_module_containers_skips_unreadable_dirs(tmp_path):
    client = tmp_path / "client"
    mod(client / "odoo-ps" / "psae-internal", "deep")
    locked = client / "docker" / "volumes" / "pgdata"   # e.g. a postgres volume of another user
    locked.mkdir(parents=True)
    locked.chmod(0)
    try:
        assert module_containers(client) == [client / "odoo-ps" / "psae-internal"]
    finally:
        locked.chmod(0o755)


def test_module_containers_does_not_follow_symlinks(tmp_path):
    outside = tmp_path / "odoo-18.0"
    mod(outside / "addons", "stock")
    client = tmp_path / "client"
    mod(client / "psae-internal", "inner")
    (client / "odoo").symlink_to(outside)                # a developer's convenience link
    (client / "psae-internal" / "back").symlink_to(client)  # a loop
    assert module_containers(client) == [client / "psae-internal"]


def test_dependents_include_changed_and_transitive_users(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "a", depends=["stock"])
    mod(client, "b", depends=["a"])
    mod(client, "c", depends=["sale"])
    index = scan_addons([client, std])
    assert dependents({"a"}, ["a", "b", "c"], index) == {"a", "b"}
    assert dependents({"product"}, ["a", "b", "c"], index) == {"a", "b", "c"}


def test_bad_manifest_raises_scope_error(tmp_path):
    d = tmp_path / "broken"
    d.mkdir()
    (d / "__manifest__.py").write_text("{'name': ")
    with pytest.raises(ScopeError, match="cannot parse"):
        read_manifest(d / "__manifest__.py")


def test_scope_added_is_what_the_change_may_add_to_the_scope():
    # compute_scope over-approximates auto_install (e.g. Odoo 18 skips country-specific
    # l10n_* modules on a DB whose company has no country): what the template did not
    # install at base is not expected after prepare either.
    base_scope = ["account", "base", "l10n_be", "psae_a"]
    head_scope = ["account", "base", "l10n_be", "psae_a", "psae_new", "sale"]
    installed = {"account", "base", "psae_a"}

    assert scope_added(head_scope, base_scope, installed) == ["psae_new", "sale"]


def test_modules_to_install_leave_auto_install_modules_to_odoo(tmp_path, std):
    # Odoo 18+ auto-installs a country-specific module only for a company in its country,
    # which compute_scope cannot know. Subtracting the base scope does not help when the base
    # branch has no module yet: prepare installed every l10n_* module, runbot (-i <client
    # modules>) none.
    mod(std, "account", depends=["product"])
    mod(std, "l10n_cl", depends=["account"], auto_install=["account"], countries=["cl"])
    mod(std, "sale_stock", depends=["sale", "stock"], auto_install=True)
    client = tmp_path / "client"
    mod(client, "psae_x", depends=["account", "sale"])
    index = scan_addons([client, std])

    assert "l10n_cl" in compute_scope(["psae_x"], index)
    assert modules_to_install(["psae_x"], index, {"base"}) == ["account", "product", "psae_x", "sale"]
    assert modules_to_install(["psae_x"], index, {"account", "base", "product"}) == ["psae_x", "sale"]


def test_submodule_only_deps_names_the_missing_module_and_its_submodule(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "a", depends=["inner", "product"])
    mod(client / "psae-internal", "inner", depends=["base"])
    without = scan_addons([client, std])
    with_containers = scan_addons([client, client / "psae-internal", std])

    assert submodule_only_deps(["a"], client, without) == [("inner", "a", "psae-internal")]
    assert submodule_only_deps(["a"], client, with_containers) == []


def test_submodule_only_deps_names_a_nested_submodule_by_its_path(tmp_path, std):
    client = tmp_path / "client"
    mod(client, "a", depends=["deep", "product"])
    mod(client / "odoo-ps" / "psae-internal", "deep", depends=["base"])
    without = scan_addons([client, std])
    assert submodule_only_deps(["a"], client, without) == [("deep", "a", "odoo-ps/psae-internal")]


def test_module_containers_of_a_checkout_skip_untracked_and_ignored_folders(tmp_path):
    repo = make_repo(tmp_path / "r", {".gitignore": "ignored/\n", "vendor/x/__manifest__.py": manifest()})
    write_files(repo, {"backup/old/y/__manifest__.py": manifest(), "ignored/z/__manifest__.py": manifest()})
    assert module_containers(repo) == [repo / "vendor"]


def test_module_containers_of_a_checkout_include_submodules(tmp_path):
    sub = make_repo(tmp_path / "sub", {"m/__manifest__.py": manifest()})
    repo = make_repo(tmp_path / "r", {"top/__manifest__.py": manifest()})
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "odoo-ps/psae-internal")
    commit_all(repo, "add submodule")
    assert repo / "odoo-ps" / "psae-internal" in module_containers(repo)


def test_untracked_folder_does_not_trigger_the_submodule_only_check(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__init__.py": "", "a/__manifest__.py": manifest(depends=["y"])})
    write_files(repo, {"backup/old/y/__manifest__.py": manifest()})
    assert submodule_only_deps(["a"], repo, scan_addons([repo])) == []
