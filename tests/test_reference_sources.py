"""Tests for what find_references looks in beyond definitions and dashboards."""

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.llm_admin_tools.const import CONF_WRITE_YAML_PATHS
from custom_components.llm_admin_tools.policy.yaml_paths import DEFAULT_YAML_PATHS
from custom_components.llm_admin_tools.queries import references
from homeassistant.components.energy.data import async_get_manager
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from .conftest import CallTool, apply_options

_REASON = "Asked for by the user in this test."
_CONFIGURATION = """\
homeassistant:
  packages: !include_dir_named packages
template: !include templates.yaml
"""
_PACKAGE = """\
template:
  - sensor:
      - name: Uses one
        state: "{{ states('sensor.one') }}"
        availability: "{{ states.sensor.gone.state is defined }}"
group: !include groups.yaml
"""


@pytest.fixture(autouse=True)
def use_temp_config(hass: HomeAssistant, tmp_path: Path) -> Path:
    """Keep the files out of the tree the tests run in."""
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text(_CONFIGURATION, encoding="utf-8")
    (tmp_path / "templates.yaml").write_text("", encoding="utf-8")
    (tmp_path / "packages").mkdir()
    (tmp_path / "packages" / "uses.yaml").write_text(_PACKAGE, encoding="utf-8")
    return tmp_path


@pytest.fixture
async def core(hass: HomeAssistant) -> None:
    """Have the commands of core, and an entity that things name."""
    for component in ("websocket_api", "config", "lovelace", "person"):
        assert await async_setup_component(hass, component, {})
    hass.states.async_set("sensor.one", "1")
    hass.states.async_set("device_tracker.phone", "home")
    await hass.async_block_till_done()


def _places(data: dict[str, Any]) -> list[tuple[str, str]]:
    return [(row["kind"], row["id"]) for row in data["items"]]


@pytest.mark.usefixtures("core")
async def test_finds_helpers_set_up_in_the_ui(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    entity_registry: er.EntityRegistry,
) -> None:
    """A group made in the UI names its members in its settings."""
    group = MockConfigEntry(
        domain="group",
        options={"group_type": "sensor", "name": "Both", "entities": ["sensor.one"]},
    )
    group.add_to_hass(hass)
    hidden = MockConfigEntry(
        domain="group",
        options={"group_type": "sensor", "name": "Hidden", "entities": ["sensor.one"]},
    )
    hidden.add_to_hass(hass)
    entity_registry.async_get_or_create(
        "sensor",
        "group",
        "hidden",
        suggested_object_id="hidden_group",
        config_entry=hidden,
    )
    # Not a helper, so its settings are not looked in.
    MockConfigEntry(domain="sun", data={"entity": "sensor.one"}).add_to_hass(hass)

    data = (await call_tool("find_references", target="sensor.one")).data
    assert ("helper", group.entry_id) in _places(data)
    assert ("helper", hidden.entry_id) in _places(data)

    await apply_options(
        hass, init_integration, excluded_entities=["sensor.hidden_group"]
    )
    data = (await call_tool("find_references", target="sensor.one")).data
    assert _places(data) == [("helper", group.entry_id)]


@pytest.mark.usefixtures("core")
async def test_finds_people_by_their_trackers(
    hass: HomeAssistant, init_integration: MockConfigEntry, call_tool: CallTool
) -> None:
    """A person names the trackers that say where it is."""
    await apply_options(hass, init_integration, write_subjects=["persons"])
    await call_tool(
        "write_helper",
        kind="person",
        operation="create",
        fields={"name": "Jamie", "device_trackers": ["device_tracker.phone"]},
        reason=_REASON,
    )
    data = (await call_tool("find_references", target="device_tracker.phone")).data
    assert _places(data) == [("person", "person.jamie")]

    await apply_options(
        hass,
        init_integration,
        write_subjects=["persons"],
        excluded_entities=["person.jamie"],
    )
    data = (await call_tool("find_references", target="device_tracker.phone")).data
    assert data["items"] == []

    async def refuse(*args: Any) -> Any:
        raise HomeAssistantError("refused")

    with patch.object(references, "async_read_helpers", refuse):
        data = (await call_tool("find_references", target="device_tracker.phone")).data
    assert data["not_checked"] == ["people"]


@pytest.mark.usefixtures("core", "init_integration")
async def test_finds_the_energy_dashboard(
    hass: HomeAssistant, call_tool: CallTool
) -> None:
    """The settings of the Energy dashboard name what it adds up."""
    data = (await call_tool("find_references", target="sensor.one")).data
    assert data["items"] == []

    hass.config.components.add("energy")
    data = (await call_tool("find_references", target="sensor.one")).data
    assert data["items"] == []

    manager = await async_get_manager(hass)
    await manager.async_update(
        {"device_consumption": [{"stat_consumption": "sensor.one"}]}
    )
    data = (await call_tool("find_references", target="sensor.one")).data
    assert _places(data) == [("energy", "preferences")]


@pytest.mark.usefixtures("core")
async def test_finds_yaml_files_only_while_they_may_be_read(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    use_temp_config: Path,
) -> None:
    """A package is looked in once the owner lets clients edit YAML files."""
    data = (await call_tool("find_references", target="sensor.one")).data
    assert data["items"] == []

    await apply_options(
        hass,
        init_integration,
        write_subjects=["yaml_files"],
        **{CONF_WRITE_YAML_PATHS: list(DEFAULT_YAML_PATHS)},
    )
    data = (await call_tool("find_references", target="sensor.one")).data
    assert _places(data) == [("yaml_file", "packages/uses.yaml")]
    assert "not_checked" not in data

    missing = (await call_tool("find_references")).data
    assert [(row["id"], row["missing"]) for row in missing["items"]] == [
        ("packages/uses.yaml", ["sensor.gone"])
    ]

    (use_temp_config / "packages" / "broken.yaml").write_text("a: [", encoding="utf-8")
    (use_temp_config / "packages" / "empty.yaml").write_text("", encoding="utf-8")
    data = (await call_tool("find_references", target="sensor.one")).data
    assert _places(data) == [("yaml_file", "packages/uses.yaml")]
    assert data["not_checked"] == ["YAML files"]

    await apply_options(
        hass,
        init_integration,
        write_subjects=["yaml_files"],
        protected_entities=["sensor.one"],
        **{CONF_WRITE_YAML_PATHS: list(DEFAULT_YAML_PATHS)},
    )
    data = (await call_tool("find_references", target="sensor.one")).data
    assert data["items"] == []
