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
    git(repo, "remote", "add", "other", "git@github.com:me/odoo2.git")
    assert discovery.pick_remote(repo, "odoo") == (None, False)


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
    ([(True, True), (False, False)], 0, [("also found: /s/1 (not used)", False)]),
    ([(False, False), (True, False)], 1, [("also found: /s/0 (not used)", False)]),
    # a tie at score 3
    ([(True, True), (True, True)], 0,
     [("several odoo 18.0 checkouts, using /s/0; the others: /s/1; edit the config to choose", True)]),
    # score 0 for all
    ([(False, False), (False, False), (False, False)], 0,
     [("several odoo 18.0 checkouts, using /s/0; the others: /s/1, /s/2; edit the config to choose", True),
      ("no official remote: check `branch`", True)]),
    # a single candidate with score 0
    ([(False, False)], 0, [("no official remote: check `branch`", True)]),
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
