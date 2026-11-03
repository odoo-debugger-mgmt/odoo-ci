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
    for doc in ("skill/odoo-ci/SKILL.md", "README.md", "docs/cli-json.md", "docs/guide.md"):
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
    assert "`<version> image packages`" in contract and "`requirements`" in contract


GUIDE_SECTIONS = ("## What it does", "## First run", "## Install and set up", "## The daily loop", "## Reading results",
                  "## Baselines", "## Per-repo settings", "## Troubleshooting", "## For AI agents",
                  "## Command reference")


def test_guide_has_its_sections_and_the_readme_points_to_it():
    guide = (ROOT / "docs" / "guide.md").read_text()
    assert [s for s in GUIDE_SECTIONS if s not in guide] == []
    for command in ("odoo-ci doctor", "odoo-ci config init", "odoo-ci watch", "odoo-ci explain"):
        assert command in guide
    readme = (ROOT / "README.md").read_text()
    assert "docs/guide.md" in readme and len(readme.splitlines()) <= 45


def test_guide_troubleshooting_covers_every_doctor_check():
    troubleshooting = (ROOT / "docs" / "guide.md").read_text().split("## Troubleshooting")[1].split("\n## ")[0]
    for name in ("config", "postgres", "venv", "image packages", "remote", "chrome", "data", "daemon", "repo", "base branch",
                 "submodules", "dependencies", "requirements"):
        assert f"**{name}**" in troubleshooting, name


def test_contract_and_skill_cover_warnings():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    for text in ('"log_warnings"', "`warn`", "`occurrences`"):
        assert text in contract
    skill = (ROOT / "skill" / "odoo-ci" / "SKILL.md").read_text()
    assert "log_warnings" in skill and "--status warn" in skill


def test_contract_and_guide_cover_what_runbot_will_not_see():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    for text in ('"uncommitted_files"', '"upstream"', '"committed"'):
        assert text in contract
    for doc in ("docs/guide.md", "skill/odoo-ci/SKILL.md"):
        assert "--committed" in (ROOT / doc).read_text(), doc


def test_contract_and_skill_document_the_changed_label():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    assert "`changed`" in contract and '"base_message"' in contract
    skill = (ROOT / "skill" / "odoo-ci" / "SKILL.md").read_text()
    assert "--label changed" in skill and "base_message" in skill


def test_contract_documents_slower_tests():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    assert '"slower"' in contract and '"base_queries"' in contract


def test_contract_documents_the_fetch_job():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    for text in ('"fetch"', '"interrupted"', '"timed out"', "--no-wait", "`results`"):
        assert text in contract


def test_contract_documents_config_init_json():
    contract = (ROOT / "docs" / "cli-json.md").read_text()
    section = contract.split("odoo-ci config init --json")[1]
    for text in ('"written"', '"skipped"', '"action"', '"design_themes"'):
        assert text in section


def test_guide_describes_config_init_discovery():
    guide = (ROOT / "docs" / "guide.md").read_text()
    for text in ("by content", "design-themes", "--from", "--root", "doctor"):
        assert text in guide


def test_guide_first_run_walks_the_three_commands_in_order():
    guide = (ROOT / "docs" / "guide.md").read_text()
    section = guide.split("## First run")[1].split("\n## ")[0]
    positions = [section.index(c) for c in ("odoo-ci config init", "odoo-ci doctor --repo", "odoo-ci run")]
    assert positions == sorted(positions) and "next:" in section
    assert "First run" in (ROOT / "README.md").read_text()
