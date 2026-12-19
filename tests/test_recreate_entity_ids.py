"""Tests for giving entities the entity IDs Home Assistant would make now."""

from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.setup import async_setup_component

from .conftest import CallTool, apply_options

_REASON = "Asked for by the user in this test."


@pytest.fixture
async def core(hass: HomeAssistant) -> None:
    """Have the commands of core available."""
    for component in ("websocket_api", "config", "lovelace"):
        assert await async_setup_component(hass, component, {})
    await hass.async_block_till_done()


@pytest.fixture
def device(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    area_registry: ar.AreaRegistry,
) -> dr.DeviceEntry:
    """Return a device in a room, named after what it does."""
    source = MockConfigEntry(domain="test")
    source.add_to_hass(hass)
    area = area_registry.async_create("Kinderzimmer")
    created = device_registry.async_get_or_create(
        config_entry_id=source.entry_id,
        identifiers={("test", "blind")},
        name="TM JamieBlind",
    )
    updated = device_registry.async_update_device(created.id, area_id=area.id)
    assert updated is not None
    return updated


def _entity(
    entity_registry: er.EntityRegistry,
    device: dr.DeviceEntry,
    unique_id: str,
    object_id: str,
    name: str,
) -> er.RegistryEntry:
    """Return an entity whose ID was set by hand, as a renamed one has."""
    entry = entity_registry.async_get_or_create(
        "sensor",
        "test",
        unique_id,
        device_id=device.id,
        has_entity_name=True,
        original_name=name,
        object_id_base=name,
    )
    return entity_registry.async_update_entity(
        entry.entity_id, new_entity_id=f"sensor.{object_id}"
    )


async def _call(call_tool: CallTool, **args: Any) -> Any:
    return (await call_tool("recreate_entity_ids", reason=_REASON, **args)).data


async def _refusal(call_tool: CallTool, **args: Any) -> str | None:
    with pytest.raises(Exception) as err:
        await call_tool("recreate_entity_ids", reason=_REASON, **args)
    return getattr(err.value, "translation_key", None)


@pytest.mark.usefixtures("core")
async def test_recreates_as_core_would_and_lists_what_uses_them(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    device: dr.DeviceEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """IDs become what the button makes; what uses an old one is named."""
    await apply_options(hass, init_integration, write_subjects=["entities"])
    ip = _entity(entity_registry, device, "ip", "old_ip", "IP")
    rssi = _entity(entity_registry, device, "rssi", "old_rssi", "RSSI")
    wanted = {
        entry.entity_id: entity_registry.async_regenerate_entity_id(entry)
        for entry in (ip, rssi)
    }
    # One has its ID already.
    entity_registry.async_update_entity(
        rssi.entity_id, new_entity_id=wanted[rssi.entity_id]
    )
    rssi_id = wanted[rssi.entity_id]
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "id": "uses_ip",
                    "alias": "uses_ip",
                    "triggers": [{"trigger": "state", "entity_id": ip.entity_id}],
                    "actions": [],
                }
            ]
        },
    )
    await hass.async_block_till_done()

    dry = await _call(call_tool, device_id=device.id, dry_run=True)
    renames = [{"entity_id": ip.entity_id, "new_entity_id": wanted[ip.entity_id]}]
    assert dry["affects"]["renames"] == renames
    assert [row["id"] for row in dry["affects"]["used_by"]] == ["automation.uses_ip"]
    assert entity_registry.async_get(ip.entity_id) is not None

    done = await _call(call_tool, device_id=device.id)
    assert done["result"] == {"renamed": renames}
    assert entity_registry.async_get(wanted[ip.entity_id]) is not None
    assert entity_registry.async_get(rssi_id) is not None
    summary = init_integration.runtime_data.journal.recent()[-1]["summary"]
    assert summary == f"recreate entity IDs of {device.id}: 1 renamed"

    # Again, nothing is left to do.
    again = await _call(call_tool, entity_ids=[wanted[ip.entity_id]], dry_run=True)
    assert again["affects"]["renames"] == []
    assert again["warnings"] == ["Every entity has its ID already."]


@pytest.mark.usefixtures("core")
async def test_new_ids_are_unique_among_themselves(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    device: dr.DeviceEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Two entities that would get the same ID do not both take it."""
    await apply_options(hass, init_integration, write_subjects=["entities"])
    one = _entity(entity_registry, device, "a", "first", "Same")
    two = _entity(entity_registry, device, "b", "second", "Same")
    dry = await _call(
        call_tool, entity_ids=[one.entity_id, two.entity_id], dry_run=True
    )
    new_ids = [row["new_entity_id"] for row in dry["affects"]["renames"]]
    assert len(set(new_ids)) == 2
    assert new_ids[1] == f"{new_ids[0]}_2"


@pytest.mark.usefixtures("core")
async def test_protected_id_is_not_taken(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    device: dr.DeviceEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """An entity does not move under an ID the owner protects."""
    entry = _entity(entity_registry, device, "ip", "old_ip", "IP")
    new_id = entity_registry.async_regenerate_entity_id(entry)
    await apply_options(
        hass, init_integration, write_subjects=["entities"], protected_entities=[new_id]
    )
    done = await _call(call_tool, entity_ids=[entry.entity_id])
    assert done["result"] == {"renamed": [], "kept": [entry.entity_id]}
    assert entity_registry.async_get(entry.entity_id) is not None


@pytest.mark.usefixtures("core")
async def test_refusals(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    device: dr.DeviceEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Without a target, unregistered, too many, or with anything hidden."""
    await apply_options(hass, init_integration, write_subjects=["entities"])
    assert await _refusal(call_tool) == "recreate_needs_target"
    hass.states.async_set("sensor.state_only", "1")
    assert await _refusal(call_tool, entity_ids=["sensor.state_only"]) == (
        "entity_not_registered"
    )
    _entity(entity_registry, device, "one", "old_one", "One")

    await apply_options(
        hass,
        init_integration,
        write_subjects=["entities"],
        excluded_entities=["sensor.elsewhere"],
    )
    assert await _refusal(call_tool, device_id=device.id) == (
        "unavailable_while_hidden"
    )


@pytest.mark.usefixtures("core")
async def test_marks_disabled_and_lists_what_follows_by_itself(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    device: dr.DeviceEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """A disabled entity is marked; a use by registry entry ID is listed apart."""
    await apply_options(hass, init_integration, write_subjects=["entities"])
    ip = _entity(entity_registry, device, "ip", "old_ip", "IP")
    rssi = _entity(entity_registry, device, "rssi", "old_rssi", "RSSI")
    entity_registry.async_update_entity(
        rssi.entity_id, disabled_by=er.RegistryEntryDisabler.USER
    )
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "id": "by_registry_id",
                    "alias": "by_registry_id",
                    "triggers": [{"trigger": "state", "entity_id": ip.id}],
                    "actions": [],
                }
            ]
        },
    )
    await hass.async_block_till_done()

    dry = await _call(call_tool, device_id=device.id, dry_run=True)
    affects = dry["affects"]
    flags = {row["entity_id"]: row.get("disabled") for row in affects["renames"]}
    assert flags == {ip.entity_id: None, rssi.entity_id: True}
    assert affects["used_by"] == []
    follows = affects["follows_by_itself"]
    assert [(row["id"], row["uses"]) for row in follows] == [
        ("automation.by_registry_id", [ip.entity_id])
    ]

    done = await _call(call_tool, device_id=device.id)
    assert {
        row["entity_id"]: row.get("disabled") for row in done["result"]["renamed"]
    } == {ip.entity_id: None, rssi.entity_id: True}


@pytest.mark.usefixtures("core")
async def test_many_entities_change_in_parts(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    device: dr.DeviceEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Beyond what one call changes, the next call goes on from next_offset."""
    await apply_options(hass, init_integration, write_subjects=["entities"])
    for index in range(203):
        _entity(entity_registry, device, f"many{index}", f"many_{index}", f"M{index}")
    dry = await _call(call_tool, device_id=device.id, dry_run=True)
    assert len(dry["affects"]["renames"]) == 200
    assert dry["affects"]["next_offset"] == 200

    first = await _call(call_tool, device_id=device.id)
    assert first["result"]["next_offset"] == 200
    rest = await _call(call_tool, device_id=device.id, offset=200)
    assert len(rest["result"]["renamed"]) == 3
    assert "next_offset" not in rest["result"]
    again = await _call(call_tool, device_id=device.id, dry_run=True)
    assert again["affects"]["renames"] == []


@pytest.mark.usefixtures("core")
async def test_devices_together_take_no_id_twice(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    device: dr.DeviceEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Two devices that would make the same ID are told apart in one dry run."""
    device_registry = dr.async_get(hass)
    await apply_options(hass, init_integration, write_subjects=["entities"])
    source = MockConfigEntry(domain="test")
    source.add_to_hass(hass)
    twin = device_registry.async_get_or_create(
        config_entry_id=source.entry_id,
        identifiers={("test", "twin")},
        name="TM JamieBlind",
    )
    twin = device_registry.async_update_device(twin.id, area_id=device.area_id)
    assert twin is not None
    _entity(entity_registry, device, "ip", "old_ip", "IP")
    _entity(entity_registry, twin, "twin_ip", "twin_old_ip", "IP")

    apart = [
        (await _call(call_tool, device_id=item.id, dry_run=True))["affects"]["renames"][
            0
        ]["new_entity_id"]
        for item in (device, twin)
    ]
    assert apart[0] == apart[1]

    together = await _call(
        call_tool, device_ids=[device.id, twin.id, device.id], dry_run=True
    )
    new_ids = [row["new_entity_id"] for row in together["affects"]["renames"]]
    assert len(set(new_ids)) == 2
    assert together["summary"].startswith("recreate entity IDs of 3 devices")
