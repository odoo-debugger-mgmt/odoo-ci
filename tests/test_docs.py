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
