import os
from pathlib import Path

import pytest

from odoo_ci.errors import ScopeError
from odoo_ci.manifest import module_containers, read_manifest, scan_addons
from odoo_ci.scope import (SUBMODULE_RUNBOT_NOTE, MissingDependency, client_modules, compute_scope,
                           dependency_closure, dependents, explain_missing, missing_dependencies,
                           modules_to_install, scope_added, submodule_only_deps)
from tests.helpers import commit_all, git, make_repo, manifest, uninit_clone, write_files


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


def test_missing_dependency_from_an_initialized_submodule(tmp_path, std):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest(depends=["inner", "product"]),
                                      "psae-internal/inner/__manifest__.py": manifest()})
    without = scan_addons([repo, std])
    assert missing_dependencies(["a"], repo, without, repo, "HEAD") == [
        MissingDependency("inner", ("a",), submodule="psae-internal")]
    assert missing_dependencies(["a"], repo, scan_addons([repo, repo / "psae-internal", std]), repo, "HEAD") == []


def test_missing_dependency_names_a_nested_submodule_by_its_path(tmp_path, std):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest(depends=["deep", "product"]),
                                      "odoo-ps/psae-internal/deep/__manifest__.py": manifest()})
    assert missing_dependencies(["a"], repo, scan_addons([repo, std]), repo, "HEAD") == [
        MissingDependency("deep", ("a",), submodule="odoo-ps/psae-internal")]


def test_missing_dependency_from_an_uninitialized_submodule(tmp_path, std):
    clone = uninit_clone(tmp_path, {"a/__manifest__.py": manifest(depends=["inner"])},
                         {"inner/__manifest__.py": manifest()})
    assert missing_dependencies(["a"], clone, scan_addons([clone, std]), clone, "HEAD") == [
        MissingDependency("inner", ("a",), uninitialized=("psae-internal",))]


def test_an_initialized_provider_wins_over_uninitialized_submodules(tmp_path, std):
    clone = uninit_clone(tmp_path, {"a/__manifest__.py": manifest(depends=["inner"]),
                                    "vendor/inner/__manifest__.py": manifest()},
                         {"other/__manifest__.py": manifest()})
    assert missing_dependencies(["a"], clone, scan_addons([clone, std]), clone, "HEAD") == [
        MissingDependency("inner", ("a",), submodule="vendor")]


def test_a_missing_module_with_no_submodule_is_unknown(tmp_path, std):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest(depends=["b"]),
                                      "b/__manifest__.py": manifest(depends=["ghost"])})
    assert missing_dependencies(["a"], repo, scan_addons([repo, std]), repo, "HEAD") == [
        MissingDependency("ghost", ("a", "b"))]


def test_a_module_two_roots_need_is_reported_once(tmp_path, std):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest(depends=["ghost"]),
                                      "b/__manifest__.py": manifest(depends=["ghost"])})
    assert missing_dependencies(["a", "b"], repo, scan_addons([repo, std]), repo, "HEAD") == [
        MissingDependency("ghost", ("a",))]


def test_a_present_uninstallable_module_is_left_to_dependency_closure(tmp_path, std):
    repo = make_repo(tmp_path / "r", {"a/__manifest__.py": manifest(depends=["old"]),
                                      "old/__manifest__.py": manifest(installable=False)})
    index = scan_addons([repo, std])
    assert missing_dependencies(["a"], repo, index, repo, "HEAD") == []
    with pytest.raises(ScopeError, match="not installable"):
        dependency_closure(["a"], index)


def test_an_untracked_folder_is_no_provider(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/__init__.py": "", "a/__manifest__.py": manifest(depends=["y"])})
    write_files(repo, {"backup/old/y/__manifest__.py": manifest()})
    assert missing_dependencies(["a"], repo, scan_addons([repo]), repo, "HEAD") == [MissingDependency("y", ("a",))]


ROOT = Path("/w/psae-x")
NOTE_TEXT = ('psxrunbot does not mount submodules: its install of this repo fails the same way (build 801228); '
             'the lasting fix is copying the module into the repo or a psxrunbot trigger dependency '
             '(docs/backlog.md "Submodules").')


def test_explain_an_uninitialized_submodule():
    dep = MissingDependency("base_record_rules", ("psae_product_visibility",), uninitialized=("psae-internal",))
    assert SUBMODULE_RUNBOT_NOTE == NOTE_TEXT
    assert explain_missing(dep, repo_root=ROOT, submodules_on=False, addons_path=[]) == (
        "`base_record_rules` (needed by psae_product_visibility) is not on the addons path. The repo's submodule "
        "`psae-internal` is not initialized and may provide it: `git -C /w/psae-x submodule update --init "
        "psae-internal`, then `submodules = true` in `.odoo-ci.toml` to test with it. " + NOTE_TEXT,
        "git -C /w/psae-x submodule update --init psae-internal, then submodules = true in .odoo-ci.toml")
    message, fix = explain_missing(dep, repo_root=ROOT, submodules_on=True, addons_path=[])
    assert "update --init psae-internal`. psxrunbot" in message and "submodules = true" not in message
    assert fix == "git -C /w/psae-x submodule update --init psae-internal"


def test_explain_several_uninitialized_submodules():
    dep = MissingDependency("x", ("a",), uninitialized=("one", "two"))
    message, _ = explain_missing(dep, repo_root=ROOT, submodules_on=False, addons_path=[])
    assert ("The repo's submodules `one`, `two` are not initialized and one of them may provide it: "
            "`git -C /w/psae-x submodule update --init one two`") in message


def test_explain_an_initialized_submodule():
    dep = MissingDependency("inner", ("a",), submodule="psae-internal")
    assert explain_missing(dep, repo_root=ROOT, submodules_on=False, addons_path=[]) == (
        "`inner` (needed by a) is not on the addons path: it is only in the repo's submodule `psae-internal`, "
        "which odoo-ci leaves out by default, as psxrunbot does. Set `submodules = true` in `.odoo-ci.toml` to "
        "test with it. " + NOTE_TEXT,
        "submodules = true in .odoo-ci.toml (psxrunbot still fails: copy the module into the repo)")


def test_explain_an_unknown_module():
    dep = MissingDependency("ghost", ("a", "b"))
    assert explain_missing(dep, repo_root=ROOT, submodules_on=False,
                           addons_path=[ROOT, Path("/src/odoo/addons")]) == (
        "`ghost` (needed by a -> b) is not on the addons path: /w/psae-x, /src/odoo/addons.",
        "check the depends of b in its __manifest__.py, or add `ghost` to the repo")


def test_commands_quote_the_repo_path():
    dep = MissingDependency("x", ("a",), uninitialized=("psae-internal",))
    message, fix = explain_missing(dep, repo_root=Path("/w/my repo"), submodules_on=True, addons_path=[])
    assert "git -C '/w/my repo' submodule update --init psae-internal" in message
    assert fix == "git -C '/w/my repo' submodule update --init psae-internal"
