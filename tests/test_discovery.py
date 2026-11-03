from pathlib import Path

import pytest

from odoo_ci import discovery
from odoo_ci.gitutil import remote_urls
from odoo_ci.layout import Checkout
from tests.helpers import git, make_repo


def checkout(path, kind="odoo", version="18.0", order=0):
    return Checkout(kind, version, Path(path), Path(path).parent, order)


def test_remote_urls_and_the_official_remote_wins(tmp_path):
    repo = make_repo(tmp_path / "odoo", {"f": "1"})
    git(repo, "remote", "add", "origin", "git@github.com:me/odoo.git")
    git(repo, "remote", "add", "odoo", "https://github.com/odoo/odoo.git")
    assert remote_urls(repo) == {"origin": "git@github.com:me/odoo.git", "odoo": "https://github.com/odoo/odoo.git"}
    assert discovery.pick_remote(repo, "odoo") == ("odoo", True)
    assert discovery.pick_remote(repo, "enterprise") == ("origin", False)


def test_several_official_remotes_prefer_origin_then_name(tmp_path):
    repo = make_repo(tmp_path / "odoo", {"f": "1"})
    git(repo, "remote", "add", "b", "https://github.com/odoo/odoo")
    git(repo, "remote", "add", "a", "git@github.com:odoo/odoo.git/")
    assert discovery.pick_remote(repo, "odoo") == ("a", True)
    git(repo, "remote", "add", "origin", "https://github.com/odoo/odoo.git")
    assert discovery.pick_remote(repo, "odoo") == ("origin", True)


def test_a_lone_remote_or_none(tmp_path):
    repo = make_repo(tmp_path / "odoo", {"f": "1"})
    assert discovery.pick_remote(repo, "odoo") == (None, False)
    git(repo, "remote", "add", "upstream", "git@github.com:me/odoo.git")
    assert discovery.pick_remote(repo, "odoo") == ("upstream", False)


def test_several_unofficial_remotes_fall_back_to_origin_then_the_first_by_name(tmp_path):
    repo = make_repo(tmp_path / "odoo", {"f": "1"})
    git(repo, "remote", "add", "zed", "git@github.com:me/odoo.git")
    git(repo, "remote", "add", "other", "git@github.com:me/odoo2.git")
    assert discovery.pick_remote(repo, "odoo") == ("other", False)
    git(repo, "remote", "add", "origin", "git@github.com:me/odoo3.git")
    assert discovery.pick_remote(repo, "odoo") == ("origin", False)


@pytest.mark.parametrize("kind, url, official", [
    ("odoo", "git@github.com:odoo/odoo.git", True),
    ("odoo", "https://github.com/odoo/odoo.git", True),
    ("odoo", "https://github.com/odoo/odoo", True),
    ("odoo", "https://github.com/odoo/odoo/", True),
    ("odoo", "https://github.com/odoo/odoo-dev", False),
    ("odoo", "https://github.com/odoo/odoo.git.bak", False),
    ("odoo", "https://github.com/notodoo/odoo", False),
    ("enterprise", "git@github.com:me/enterprise.git", False),
    ("enterprise", "git@github.com:odoo/enterprise.git", True),
    ("design-themes", "git@github.com:odoo/design-themes.git", True),
])
def test_the_official_remote_is_recognised_in_real_url_forms(tmp_path, kind, url, official):
    repo = make_repo(tmp_path / "r", {"f": "1"})
    git(repo, "remote", "add", "up", url)
    assert discovery.pick_remote(repo, kind) == ("up", official)


def test_the_branch_is_the_version_branch_of_the_picked_remote(tmp_path):
    repo = make_repo(tmp_path / "odoo", {"f": "1"}, branch="18.0-my-feature")
    git(repo, "remote", "add", "odoo", "https://github.com/odoo/odoo.git")
    source = discovery.source_for(checkout(repo))
    assert (source.kind, source.version, source.path) == ("odoo", "18.0", repo)
    assert (source.remote, source.official, source.branch, source.fetched) == ("odoo", True, "odoo/18.0", False)
    git(repo, "update-ref", "refs/remotes/odoo/18.0", "HEAD")
    assert discovery.source_for(checkout(repo)).fetched is True


def test_a_checkout_without_a_remote_gets_origin(tmp_path):
    repo = make_repo(tmp_path / "odoo", {"f": "1"})
    source = discovery.source_for(checkout(repo))
    assert (source.remote, source.branch, source.fetched) == (None, "origin/18.0", False)


def src(path, official, fetched, order=0):
    return discovery.Source(checkout(path, order=order), "origin", official, fetched)


@pytest.mark.parametrize("specs, winner, notes", [
    # one best
    ([(True, True), (False, False)], 0, [("odoo 18.0: also found: /s/1 (not used)", False)]),
    ([(False, False), (True, False)], 1, [("odoo 18.0: also found: /s/0 (not used)", False)]),
    # a tie at score 3
    ([(True, True), (True, True)], 0,
     [("several odoo 18.0 checkouts, using /s/0; the others: /s/1; edit the config to choose", True)]),
    # score 0 for all
    ([(False, False), (False, False), (False, False)], 0,
     [("several odoo 18.0 checkouts, using /s/0; the others: /s/1, /s/2; edit the config to choose", True),
      ("odoo 18.0: no official remote: check `branch`", True)]),
    # a single candidate with score 0
    ([(False, False)], 0, [("odoo 18.0: no official remote: check `branch`", True)]),
    # a single good candidate
    ([(True, False)], 0, []),
])
def test_the_conflict_pick_and_what_it_prints(specs, winner, notes):
    sources = [src(f"/s/{i}", off, fet, order=i) for i, (off, fet) in enumerate(specs)]
    choice = discovery.choose(sources)
    assert choice.source is sources[winner]
    assert choice.others == tuple(s for i, s in enumerate(sources) if i != winner)
    scores = [2 * off + fet for off, fet in specs]
    assert choice.tie == (scores.count(max(scores)) > 1)
    assert choice.notes() == notes


# --- venv lookup and the proposed config ---------------------------------------------------------

import shlex  # noqa: E402


def fake_python(venv, ok=True):
    python = Path(venv) / "bin" / "python"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text(f"#!/bin/sh\nexit {0 if ok else 1}\n")
    python.chmod(0o755)
    return Path(venv)


def odoo_repo(path, version="18.0", remote="https://github.com/odoo/odoo.git", fetch=True):
    release = f"version_info = ({version.split('.')[0]}, 0, 0, FINAL, 0, '')\n"
    repo = make_repo(Path(path), {"odoo/release.py": release})
    return _remote(repo, version, remote, fetch)


def enterprise_repo(path, version="18.0", remote="https://github.com/odoo/enterprise.git", fetch=True):
    return _remote(make_repo(Path(path), {"web_enterprise/__manifest__.py": "{}"}), version, remote, fetch)


def themes_repo(path, version="18.0"):
    return _remote(make_repo(Path(path), {"theme_common/__manifest__.py": "{}"}), version,
                   "https://github.com/odoo/design-themes.git", True)


def _remote(repo, version, url, fetch):
    git(repo, "remote", "add", "origin", url)
    if fetch:
        git(repo, "update-ref", f"refs/remotes/origin/{version}", "HEAD")
    return repo


def test_the_venv_is_looked_up_next_to_odoo_then_in_the_roots_then_odools(tmp_path):
    odoo = tmp_path / "w" / "odoo-18.0"
    odoo.mkdir(parents=True)
    root = tmp_path / "r"
    other = tmp_path / "other"
    fallback = fake_python(tmp_path / "fb")
    find = lambda **kw: discovery.find_venv("18.0", odoo, [root, other], fallback, **kw)  # noqa: E731
    assert find() == fallback
    fake_python(other / "18.0" / ".venv")
    assert find() == other / "18.0" / ".venv"
    fake_python(root / "venv-18.0")
    assert find() == root / "venv-18.0"
    fake_python(odoo.parent / "venv")
    assert find() == odoo.parent / "venv"
    fake_python(odoo.parent / "venv-18.0")
    assert find() == odoo.parent / "venv-18.0"
    fake_python(odoo / ".venv")
    assert find() == odoo / ".venv"
    fake_python(odoo / "venv-18.0")
    assert find() == odoo / "venv-18.0"
    # a venv whose python fails is passed over
    fake_python(odoo / "venv-18.0", ok=False)
    assert find() == odoo / ".venv"
    assert discovery.find_venv("18.0", tmp_path / "x" / "odoo-18.0", [], None) is None


def test_discover_proposes_odoo_and_enterprise_and_leaves_design_themes_out(tmp_path):
    root = tmp_path / "w"
    odoo_repo(root / "odoo-18.0")
    enterprise_repo(root / "enterprise-18.0")
    themes = themes_repo(root / "design-themes-18.0")
    fake_python(root / "venv-18.0")
    plan = discovery.discover([root]).versions["18.0"]
    assert plan.written and set(plan.config_entry()["sources"]) == {"odoo", "enterprise"}
    assert plan.config_entry()["venv"] == root / "venv-18.0"
    assert plan.config_entry()["sources"]["odoo"] == {"path": root / "odoo-18.0", "branch": "origin/18.0"}
    assert (f"design-themes 18.0 found at {themes}: not added (psxrunbot does not mount it)", False) in plan.notes
    assert [t for t, y in plan.notes if y] == []


def test_missing_enterprise_and_venv_say_what_to_run_with_quoted_paths(tmp_path):
    root = tmp_path / "my odoo"
    odoo_repo(root / "odoo-18.0")
    plan = discovery.discover([root]).versions["18.0"]
    assert not plan.written
    texts = [t for t, _ in plan.notes]
    clone = next(t for t in texts if t.startswith("no enterprise: psxrunbot always tests with enterprise"))
    assert shlex.split(clone.split("`")[1])[-1] == str(root / "enterprise-18.0")
    venv = next(t for t in texts if t.startswith("no venv for 18.0"))
    assert f"uv venv --python 3.12 {shlex.quote(str(root / 'venv-18.0'))}" in venv
    assert f"-r {shlex.quote(str(root / 'odoo-18.0' / 'requirements.txt'))}" in venv
    assert venv.endswith(", then run `odoo-ci config init` again")
    assert discovery.venv_commands("16.0", root / "odoo-16.0").startswith("`uv venv --python 3.10 ")
    assert all(y for t, y in plan.notes)


def test_from_odools_uses_its_profiles_instead_of_the_walk(tmp_path):
    root = tmp_path / "w"
    odoo_repo(root / "odoo-18.0")  # in the walk, but not in the profiles
    elsewhere = tmp_path / "e"
    odoo_repo(elsewhere / "odoo-17.0", "17.0")
    enterprise_repo(elsewhere / "enterprise-17.0", "17.0")
    gone = elsewhere / "odoo-16.0"
    venv = fake_python(elsewhere / "venv-17.0")
    odools = tmp_path / "odools.toml"
    odools.write_text(f"""
[[config]]
name = "17.0"
odoo_path = "{elsewhere / 'odoo-17.0'}"
python_path = "{venv / 'bin' / 'python'}"
addons_paths = ["{elsewhere / 'enterprise-17.0'}"]

[[config]]
name = "16.0"
odoo_path = "{gone}"
python_path = "{venv / 'bin' / 'python'}"
addons_paths = []
""")
    result = discovery.discover([root], odools, from_odools=True)
    assert list(result.versions) == ["17.0"]
    assert result.versions["17.0"].written
    assert [(s.path, s.reason) for s in result.skipped] == [(gone, "not a git checkout")]
    # without --from the walk wins; odools only supplies a venv
    walked = discovery.discover([root], odools)
    assert list(walked.versions) == ["18.0"] and walked.versions["18.0"].venv is None


def test_odools_supplies_the_venv_when_the_folders_have_none(tmp_path):
    root = tmp_path / "w"
    odoo_repo(root / "odoo-18.0")
    enterprise_repo(root / "enterprise-18.0")
    venv = fake_python(tmp_path / "elsewhere")
    odools = tmp_path / "odools.toml"
    odools.write_text(f'[[config]]\nname = "18.0"\nodoo_path = "/nowhere"\n'
                      f'python_path = "{venv / "bin" / "python"}"\naddons_paths = []\n')
    assert discovery.discover([root], odools).versions["18.0"].venv == venv


def test_an_unfetched_branch_prints_the_fetch_command(tmp_path):
    root = tmp_path / "w"
    odoo = odoo_repo(root / "odoo-18.0", fetch=False)
    enterprise_repo(root / "enterprise-18.0")
    fake_python(root / "venv-18.0")
    plan = discovery.discover([root]).versions["18.0"]
    assert (f"odoo 18.0: origin/18.0 is not fetched yet: `git -C {odoo} fetch origin 18.0`", True) in plan.notes


def test_a_checkout_with_no_remote_says_how_to_add_one(tmp_path):
    root = tmp_path / "w"
    odoo = make_repo(root / "odoo-18.0", {"odoo/release.py": "version_info = (18, 0, 0, FINAL, 0, '')\n"})
    plan = discovery.discover([root]).versions["18.0"]
    assert (f"odoo 18.0 at {odoo} has no remote: "
            f"`git -C {odoo} remote add origin git@github.com:odoo/odoo.git`", True) in plan.notes
    assert not any("not fetched" in t for t, _ in plan.notes)


def test_enterprise_only_says_no_odoo_and_is_not_written(tmp_path):
    root = tmp_path / "w"
    enterprise_repo(root / "enterprise-18.0")
    plan = discovery.discover([root]).versions["18.0"]
    assert not plan.written and plan.odoo is None
    assert ("no odoo 18.0 checkout found: 18.0 not written", True) in plan.notes


def test_versions_are_sorted_and_conflicts_are_noted_with_kind_and_version(tmp_path):
    root = tmp_path / "w"
    odoo_repo(root / "a" / "odoo-18.0")
    odoo_repo(root / "b" / "odoo-18.0", remote="git@github.com:me/odoo.git")
    odoo_repo(root / "odoo-17.0", "17.0")
    result = discovery.discover([root])
    assert list(result.versions) == ["17.0", "18.0"]
    assert any(t.startswith("odoo 18.0: also found:") for t, _ in result.versions["18.0"].notes)


def test_sibling_path_replaces_the_first_odoo_or_falls_back(tmp_path):
    assert discovery.sibling_path(tmp_path / "odoo-18.0", "venv", "18.0") == tmp_path / "venv-18.0"
    assert discovery.sibling_path(tmp_path / "odoo", "venv", "18.0") == tmp_path / "venv"
    assert discovery.sibling_path(tmp_path / "src", "enterprise", "18.0") == tmp_path / "enterprise-18.0"


def test_fetch_and_remote_add_commands_quote_a_path_with_a_space(tmp_path):
    root = tmp_path / "my odoo"
    odoo = odoo_repo(root / "odoo-18.0", fetch=False)
    ent = make_repo(root / "enterprise-18.0", {"web_enterprise/__manifest__.py": "{}"})
    texts = [t for t, _ in discovery.discover([root]).versions["18.0"].notes]
    fetch = next(t for t in texts if "is not fetched yet" in t)
    assert shlex.split(fetch.split("`")[1]) == ["git", "-C", str(odoo), "fetch", "origin", "18.0"]
    add = next(t for t in texts if "has no remote" in t)
    assert shlex.split(add.split("`")[1])[:4] == ["git", "-C", str(ent), "remote"]


def test_one_venv_picked_for_two_versions_is_noted_on_both(tmp_path):
    root = tmp_path / "w"
    for v in ("17.0", "18.0"):
        odoo_repo(root / f"odoo-{v}", v)
        enterprise_repo(root / f"enterprise-{v}", v)
    venv = fake_python(root / "venv")
    found = discovery.discover([root]).versions
    note = (f"venv {venv} is picked for 17.0, 18.0: give each version its own venv", True)
    assert note in found["17.0"].notes and note in found["18.0"].notes


@pytest.mark.parametrize("folder", ["odoo18", "odoo-18", "odoo_18.0", "odoo-18.0-fork"])
def test_the_venv_the_printed_command_creates_is_found_by_the_next_run(tmp_path, folder):
    root = tmp_path / "w"
    odoo = odoo_repo(root / folder)
    enterprise_repo(root / "enterprise-18.0")
    plan = discovery.discover([root]).versions["18.0"]
    created = discovery.sibling_path(odoo, "venv", "18.0")
    assert shlex.quote(str(created)) in next(t for t, _ in plan.notes if t.startswith("no venv for 18.0"))
    fake_python(created)
    assert discovery.discover([root]).versions["18.0"].venv == created


def test_design_themes_only_gets_its_not_added_line(tmp_path):
    root = tmp_path / "w"
    odoo_repo(root / "odoo-18.0")
    enterprise_repo(root / "enterprise-18.0")
    fake_python(root / "venv-18.0")
    first = themes_repo(root / "a" / "design-themes-18.0")
    themes_repo(root / "b" / "design-themes-18.0")
    make_repo(root / "c" / "design-themes-18.0", {"theme_common/__manifest__.py": "{}"})  # no remote
    notes = discovery.discover([root]).versions["18.0"].notes
    assert [t for t, _ in notes if "design-themes" in t] == [
        f"design-themes 18.0 found at {first}: not added (psxrunbot does not mount it)"]
    assert not any(y for _, y in notes)


def test_an_odoo_folder_named_for_another_version_is_noted_on_the_release_version(tmp_path):
    root = tmp_path / "w"
    odoo = odoo_repo(root / "odoo-18.0", "19.0")  # release.py says 19.0
    result = discovery.discover([root])
    assert list(result.versions) == ["19.0"]
    assert (f"odoo 19.0 at {odoo}: release.py says 19.0 but the folder is named 18.0", True) in \
        result.versions["19.0"].notes
