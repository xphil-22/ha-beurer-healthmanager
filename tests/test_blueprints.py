"""Every blueprint is a valid Home Assistant automation blueprint."""
from pathlib import Path

import pytest
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint
from homeassistant.util.yaml import load_yaml

BLUEPRINTS = sorted((Path(__file__).parent.parent / "blueprints" / "automation").rglob("*.yaml"))


@pytest.mark.parametrize("path", BLUEPRINTS, ids=lambda p: p.name)
def test_blueprint_valid(path):
    bp = Blueprint(load_yaml(path), expected_domain="automation", schema=AUTOMATION_BLUEPRINT_SCHEMA)
    assert bp.metadata["source_url"].endswith(path.name)


def test_all_blueprints_found():
    assert len(BLUEPRINTS) == 4


def _strings(node):
    if isinstance(node, dict):
        for v in node.values():
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)
    elif isinstance(node, str):
        yield node


@pytest.mark.parametrize("path", BLUEPRINTS, ids=lambda p: p.name)
async def test_blueprint_templates_compile(hass, path):
    from homeassistant.helpers.template import Template

    data = load_yaml(path)
    data.pop("blueprint")
    templates = [s for s in _strings(data) if "{{" in s or "{%" in s]
    assert templates
    for tpl in templates:
        Template(tpl, hass).ensure_valid()
