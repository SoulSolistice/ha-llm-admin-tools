"""Tests for the settings of panels, such as the favorites of the Overview page."""

from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.llm_admin_tools.queries import references
from homeassistant.components.frontend.storage import (
    async_setup_frontend_storage,
    async_system_store,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.setup import async_setup_component

from .conftest import CallTool, apply_options

_REASON = "Asked for by the user in this test."
_FAVORITES = {"favorite_entities": ["sensor.one", "sensor.gone"]}


@pytest.fixture
async def panels(hass: HomeAssistant) -> None:
    """Have the commands of core, and the Overview page with two favorites."""
    for component in ("websocket_api", "config", "lovelace"):
        assert await async_setup_component(hass, component, {})
    await async_setup_frontend_storage(hass)
    await (await async_system_store(hass)).async_set_item("home", _FAVORITES)
    hass.states.async_set("sensor.one", "1")
    await hass.async_block_till_done()


async def _stored(hass: HomeAssistant, key: str) -> Any:
    return (await async_system_store(hass)).data.get(key)


@pytest.mark.usefixtures("panels", "init_integration")
async def test_finds_favorites_and_those_that_are_gone(call_tool: CallTool) -> None:
    """A favorite names an entity as a dashboard does."""
    used = (await call_tool("find_references", target="sensor.one")).data
    assert [(row["kind"], row["id"]) for row in used["items"]] == [("panel", "home")]
    assert "not_checked" not in used

    missing = (await call_tool("find_references")).data
    assert [(row["kind"], row["id"], row["missing"]) for row in missing["items"]] == [
        ("panel", "home", ["sensor.gone"])
    ]


@pytest.mark.usefixtures("panels", "init_integration")
async def test_a_panel_that_cannot_be_read_is_not_checked(call_tool: CallTool) -> None:
    """What could not be read is said, instead of reading as unused."""
    real = references.async_run_command

    async def refuse(hass: HomeAssistant, user_id: Any, command: str, *rest: Any):
        if command == references.PANEL_SETTINGS_COMMAND:
            raise HomeAssistantError("refused")
        return await real(hass, user_id, command, *rest)

    with patch.object(references, "async_run_command", refuse):
        data = (await call_tool("find_references", target="sensor.one")).data
    assert data["items"] == []
    assert data["not_checked"] == ["dashboards"]


@pytest.mark.usefixtures("panels")
async def test_reads_and_writes_the_settings_of_a_panel(
    hass: HomeAssistant, init_integration: MockConfigEntry, call_tool: CallTool
) -> None:
    """A panel is read and written by its key, as a dashboard by its path."""
    read = (await call_tool("get_dashboard", url_path="home")).data
    assert read == {"url_path": "home", "config": _FAVORITES}
    listed = await call_tool("list_dashboards")
    assert listed.data["items"] == []

    await apply_options(hass, init_integration, write_subjects=["dashboards"])
    fixed = {"favorite_entities": ["sensor.one", "sensor.new"]}
    dry = await call_tool(
        "write_dashboard",
        operation="save_config",
        url_path="home",
        config=fixed,
        reason=_REASON,
        dry_run=True,
    )
    assert dry.data["before"] == _FAVORITES
    assert await _stored(hass, "home") == _FAVORITES

    await call_tool(
        "write_dashboard",
        operation="save_config",
        url_path="home",
        config=fixed,
        reason=_REASON,
    )
    assert await _stored(hass, "home") == fixed

    with pytest.raises(HomeAssistantError) as err:
        await call_tool(
            "write_dashboard", operation="save_config", url_path="home", reason=_REASON
        )
    assert err.value.translation_key == "dashboard_config_required"

    with pytest.raises(HomeAssistantError) as err:
        await call_tool(
            "write_dashboard",
            operation="save_config",
            url_path="home",
            config={"shortcuts": [{"url": "https://example.com"}]},
            reason=_REASON,
        )
    assert err.value.translation_key == "dashboard_link_refused"

    with pytest.raises(HomeAssistantError) as err:
        await call_tool(
            "write_dashboard",
            operation="delete_config",
            url_path="home",
            reason=_REASON,
        )
    assert err.value.translation_key == "delete_not_allowed"

    await apply_options(
        hass, init_integration, write_subjects=["dashboards"], write_allow_delete=True
    )
    await call_tool(
        "write_dashboard", operation="delete_config", url_path="home", reason=_REASON
    )
    assert await _stored(hass, "home") is None


@pytest.mark.usefixtures("panels")
async def test_recreating_ids_lists_the_favorites_that_name_them(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    entity_registry: er.EntityRegistry,
) -> None:
    """A favorite does not follow a new ID, so it is among what to fix."""
    await apply_options(hass, init_integration, write_subjects=["entities"])
    # The favorite is to be this entity, which has no state of its own here.
    hass.states.async_remove("sensor.one")
    source = MockConfigEntry(domain="test")
    source.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    device = device_registry.async_get_or_create(
        config_entry_id=source.entry_id, identifiers={("test", "fan")}, name="Fan"
    )
    area = ar.async_get(hass).async_create("Wintergarten")
    device_registry.async_update_device(device.id, area_id=area.id)
    entry = entity_registry.async_get_or_create(
        "sensor",
        "test",
        "one",
        device_id=device.id,
        has_entity_name=True,
        original_name="Speed",
        object_id_base="Speed",
    )
    entity_registry.async_update_entity(entry.entity_id, new_entity_id="sensor.one")

    dry = (
        await call_tool(
            "recreate_entity_ids", device_id=device.id, reason=_REASON, dry_run=True
        )
    ).data
    assert [(row["kind"], row["id"]) for row in dry["affects"]["used_by"]] == [
        ("panel", "home")
    ]
