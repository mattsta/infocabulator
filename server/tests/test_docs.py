"""Guard the project-management docs against accidental truncation."""

import re
from pathlib import Path

DOCS = Path(__file__).resolve().parents[2] / "docs"


def test_roadmap_keeps_every_milestone_section_and_status_row():
    text = (DOCS / "roadmap.md").read_text()
    for n in range(10):
        assert re.search(rf"^## M{n} — ", text, re.M), f"M{n} section missing"
        assert re.search(rf"^\|\s*M{n}\s*\|", text, re.M), f"M{n} status row missing"
    assert "## Unscheduled" in text


def test_every_adr_is_indexed():
    index = (DOCS / "decisions" / "README.md").read_text()
    for adr in sorted((DOCS / "decisions").glob("0*.md")):
        assert adr.name in index, f"{adr.name} not in decisions/README.md"


def test_every_milestone_plan_is_linked_from_the_roadmap():
    roadmap = (DOCS / "roadmap.md").read_text()
    for plan in sorted((DOCS / "plans").glob("M*.md")):
        assert f"plans/{plan.name}" in roadmap, f"{plan.name} not linked from roadmap.md"
