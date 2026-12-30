"""The preview in Registration Positions shows the real sidebar of each position. Only files are read: no database."""

import re
from html import unescape
from pathlib import Path

import pytest

from services.shared import positions

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
SIDEBARS = {
    "Laboratory Custodian": "lab_custodian/base.html",
    "Supply and Property Officer": "property_manager/base.html",
    "Procurement Officer": "procurement_officer/base.html",
}


def _sidebar(path):
    """[(section, [(icon, page), ...]), ...] as written in the template of the role."""
    source = (TEMPLATES / path).read_text(encoding="utf-8")
    source = re.search(r"{% block sidebar_nav %}(.*?){% endblock %}", source, re.S).group(1)
    own = re.search(r"{% set role_records %}(.*?){% endset %}", source, re.S)
    records = (TEMPLATES / "shared/_records_nav.html").read_text(encoding="utf-8")
    records = records.replace("{{ role_records|default('') }}", own.group(1) if own else "")
    if own:
        source = source.replace(own.group(0), "")
    source = source.replace('{% include "shared/_records_nav.html" %}', records)
    sections = []
    for section, icon, page in re.findall(
            r'<p class="sidebar-section">(.*?)</p>|m\.icon\(\'([\w-]+)\', 18\) }}\s*<span>(.*?)</span>', source):
        if section:
            sections.append((unescape(section), []))
        else:
            sections[-1][1].append((icon, unescape(page)))
    return sections


@pytest.mark.parametrize("name", SIDEBARS)
def test_the_preview_has_the_sidebar_of_the_position(name):
    assert positions.navigation(name) == _sidebar(SIDEBARS[name])
