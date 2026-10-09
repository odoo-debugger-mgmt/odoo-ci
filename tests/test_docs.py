import re
from pathlib import Path

import typer

from odoo_ci import cli

ROOT = Path(__file__).parent.parent
COMMANDS = set(typer.main.get_command(cli.app).commands)


def mentioned_commands(path: Path) -> set[str]:
    # commands appear at the start of a code line or right after a backtick
    return set(re.findall(r"(?:^|`)odoo-ci ([a-z][a-z-]+)", path.read_text(), re.M))


def test_skill_readme_and_contract_only_mention_real_commands():
    for doc in ("skill/odoo-ci/SKILL.md", "README.md", "docs/cli-json.md"):
        unknown = mentioned_commands(ROOT / doc) - COMMANDS
        assert not unknown, f"{doc} mentions unknown commands: {unknown}"


def test_skill_has_frontmatter():
    text = (ROOT / "skill/odoo-ci/SKILL.md").read_text()
    assert text.startswith("---\nname: odoo-ci\ndescription: ")


def test_contract_and_skill_cover_phase3():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    for text in ('"selection"', '"labels"', "odoo-ci explain", "odoo-ci baseline status", "unlabelled"):
        assert text in contract
    skill = (ROOT / "skill" / "odoo-ci" / "SKILL.md").read_text()
    assert "--label new" in skill and "odoo-ci explain" in skill


def test_skill_loop_treats_unlabelled_failures_as_yours():
    skill = (ROOT / "skill" / "odoo-ci" / "SKILL.md").read_text()
    loop = skill.split("## The loop")[1].split("## Reading results")[0]
    assert "unlabelled" in loop


def test_contract_says_labels_lists_only_nonzero_counts():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    assert '"unlabelled": 0' not in contract
    assert "only the labels that have failures" in contract


def test_contract_documents_additive_changes():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    assert '"additive"' in contract and "checks every model" in contract


def test_contract_documents_the_queue():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    assert '"queue"' in contract and '"ahead"' in contract


def test_contract_documents_doctor():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    assert "odoo-ci doctor" in contract and '"checks"' in contract
