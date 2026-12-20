"""Tests for withholding the places of travel times and the address of a phone."""

from collections.abc import Iterator
import json
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.llm_admin_tools.policy.redaction import (
    REDACTED,
    LocatedState,
    Redactor,
)
from custom_components.llm_admin_tools.policy.settings import ExposureSettings
from homeassistant.core import HomeAssistant, split_entity_id
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from .conftest import CallTool, apply_options

_REASON = "Asked for by the user in this test."
_WEBHOOK = "5a1e0c3d9f"
_ADDRESS = "1 Main Street, Springfield"
_HOME = "52.3702,4.8952"
_WORK = "2 Office Lane, Shelbyville"

_GEOCODED = "sensor.phone_geocoded_location"
_BATTERY = "sensor.phone_battery_level"
_WAZE = "sensor.commute_waze"
_GOOGLE = "sensor.commute_google"
_HERE_ORIGIN = "sensor.commute_here_origin"
_HERE_DURATION = "sensor.commute_here_duration"

_NAMED = {"friendly_name": "Phone Geocoded location", "icon": "mdi:map"}
# As the app for iPhones names them; the one for Android writes postal_code and so on.
_ADDRESS_PARTS = {
    "Administrative Area": "North",
    "Country": "Freedonia",
    "Location": [52.3702, 4.8952],
    "Locality": "Springfield",
    "Postal Code": "1234 AB",
    "Sub Thoroughfare": "1",
    "Thoroughfare": "Main Street",
    "Zones": ["Home"],
}
_STATES: dict[str, tuple[str, dict[str, Any]]] = {
    _GEOCODED: (_ADDRESS, {**_ADDRESS_PARTS, **_NAMED}),
    _BATTERY: ("80", {"is_charging": False, "unit_of_measurement": "%"}),
    _WAZE: (
        "23",
        {
            "duration": 23,
            "distance": 30.1,
            "route": "A4 - Main Street",
            "origin": _HOME,
            "destination": _WORK,
            "unit_of_measurement": "min",
        },
    ),
    _GOOGLE: (
        "1500",
        {
            "mode": "driving",
            "duration": "25 mins",
            "distance": "30 km",
            "origin": _ADDRESS,
            "destination": _WORK,
        },
    ),
    _HERE_ORIGIN: ("Main Street", {"latitude": "52.3702", "longitude": "4.8952"}),
    _HERE_DURATION: ("23", {"unit_of_measurement": "min"}),
}
# Who made each entity: its integration, its unique ID and its translation key.
_MADE_BY: dict[str, tuple[str, str, str | None]] = {
    _GEOCODED: ("mobile_app", f"{_WEBHOOK}_geocoded_location", None),
    _BATTERY: ("mobile_app", f"{_WEBHOOK}_battery_level", None),
    _WAZE: ("waze_travel_time", "waze-commute", "waze_travel_time"),
    _GOOGLE: ("google_travel_time", "google-commute", None),
    _HERE_ORIGIN: ("here_travel_time", "here-commute_origin_name", "origin"),
    _HERE_DURATION: ("here_travel_time", "here-commute_duration", "duration"),
}


@pytest.fixture
async def places(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """Have a phone with its geocoded location and three travel times."""
    registry = er.async_get(hass)
    config_entries: dict[str, MockConfigEntry] = {}
    for entity_id, (integration, unique_id, translation_key) in _MADE_BY.items():
        if integration not in config_entries:
            config_entries[integration] = MockConfigEntry(domain=integration)
            config_entries[integration].add_to_hass(hass)
        domain, object_id = split_entity_id(entity_id)
        registry.async_get_or_create(
            domain,
            integration,
            unique_id,
            suggested_object_id=object_id,
            config_entry=config_entries[integration],
            translation_key=translation_key,
        )
        state, attributes = _STATES[entity_id]
        hass.states.async_set(entity_id, state, attributes)
    await hass.async_block_till_done()


def _states_of(value: Any, entity_id: str) -> Iterator[dict[str, Any]]:
    """Yield each state of an entity, wherever in a result it is."""
    if isinstance(value, dict):
        if value.get("entity_id") == entity_id and "attributes" in value:
            yield value
        for item in value.values():
            yield from _states_of(item, entity_id)
    elif isinstance(value, list):
        for item in value:
            yield from _states_of(item, entity_id)


def _by_entity(result: Any) -> dict[str, dict[str, Any]]:
    return {entity["entity_id"]: entity for entity in result.data["entities"]}


def test_attributes_of_located_states_are_withheld() -> None:
    """By name, or all of them but those that name the entity, and only in a state."""
    redactor = Redactor()
    redactor.change_located_states(
        {
            _WAZE: LocatedState(attributes=frozenset({"origin"})),
            _GEOCODED: LocatedState(fields=frozenset({"state"}), every_attribute=True),
        }
    )
    data = {
        "states": [
            {
                "entity_id": _WAZE,
                "state": "23",
                "attributes": {
                    "origin": _HOME,
                    "duration": 23,
                    "latitude": 52.3,
                    "nested": {"origin": "kept, as it is no attribute of a state"},
                },
            },
            {
                "entity_id": _GEOCODED,
                "state": _ADDRESS,
                "attributes": {"postal_code": "1234 AB", **_NAMED},
            },
            {"entity_id": _GEOCODED, "attributes": "not attributes, so only scrubbed"},
            {"entity_id": "sensor.other", "attributes": {"origin": "kept"}},
        ],
        "attributes": {"origin": "kept, as it is in no state"},
        "before": {_GEOCODED: _ADDRESS},
    }
    assert redactor.redact(data) == {
        "states": [
            {
                "entity_id": _WAZE,
                "state": "23",
                "attributes": {
                    "origin": REDACTED,
                    "duration": 23,
                    "latitude": REDACTED,
                    "nested": {"origin": "kept, as it is no attribute of a state"},
                },
            },
            {
                "entity_id": _GEOCODED,
                "state": REDACTED,
                "attributes": {"postal_code": REDACTED, **_NAMED},
            },
            {"entity_id": _GEOCODED, "attributes": "not attributes, so only scrubbed"},
            {"entity_id": "sensor.other", "attributes": {"origin": "kept"}},
        ],
        "attributes": {"origin": "kept, as it is in no state"},
        "before": {_GEOCODED: REDACTED},
    }
    assert redactor.shown_state(_GEOCODED, _ADDRESS) == REDACTED
    assert redactor.shown_state(_WAZE, "23") == "23"


def test_attributes_of_located_states_are_kept_while_location_is() -> None:
    """The owner can let the client see the location."""
    redactor = Redactor(settings=ExposureSettings(redact_location=False))
    redactor.change_located_states(
        {_GEOCODED: LocatedState(fields=frozenset({"state"}), every_attribute=True)}
    )
    state = {
        "entity_id": _GEOCODED,
        "state": _ADDRESS,
        "attributes": {"Postal Code": "1234 AB"},
    }
    assert redactor.redact(state) == state


@pytest.mark.usefixtures("places")
async def test_travel_times_show_no_places(
    hass: HomeAssistant, call_tool: CallTool
) -> None:
    """How long and how far stay; where from, where to and which way do not."""
    result = await call_tool(
        "get_entity", entity_ids=[_WAZE, _GOOGLE, _HERE_ORIGIN, _HERE_DURATION]
    )
    entities = _by_entity(result)
    waze = entities[_WAZE]
    assert waze["state"] == "23"
    assert waze["last_changed"] != REDACTED
    assert waze["attributes"] == {
        **_STATES[_WAZE][1],
        "route": REDACTED,
        "origin": REDACTED,
        "destination": REDACTED,
    }
    google = entities[_GOOGLE]
    assert google["state"] == "1500"
    assert google["attributes"] == {
        **_STATES[_GOOGLE][1],
        "origin": REDACTED,
        "destination": REDACTED,
    }
    here_origin = entities[_HERE_ORIGIN]
    assert here_origin["state"] == REDACTED
    assert here_origin["attributes"] == {"latitude": REDACTED, "longitude": REDACTED}
    assert entities[_HERE_DURATION]["state"] == "23"
    shown = json.dumps(result.data, default=str)
    for place in (_ADDRESS, _HOME, _WORK, "Main Street"):
        assert place not in shown


@pytest.mark.usefixtures("places")
async def test_a_geocoded_location_shows_no_address(
    hass: HomeAssistant, call_tool: CallTool
) -> None:
    """Neither the address nor any part of it; the phone's other sensors stay."""
    result = await call_tool("get_entity", entity_ids=[_GEOCODED, _BATTERY])
    entities = _by_entity(result)
    geocoded = entities[_GEOCODED]
    assert geocoded["state"] == REDACTED
    assert geocoded["attributes"] == {
        **dict.fromkeys(_ADDRESS_PARTS, REDACTED),
        **_NAMED,
    }
    assert geocoded["last_changed"] != REDACTED
    assert geocoded["registry"]["platform"] == "mobile_app"
    assert entities[_BATTERY]["state"] == "80"
    assert entities[_BATTERY]["attributes"]["is_charging"] is False

    er.async_get(hass).async_update_entity(_GEOCODED, new_entity_id="sensor.where")
    await hass.async_block_till_done()
    hass.states.async_set("sensor.where", _ADDRESS, _STATES[_GEOCODED][1])
    renamed = (await call_tool("get_entity", entity_id="sensor.where")).data
    assert renamed["state"] == REDACTED
    assert renamed["attributes"]["Locality"] == REDACTED


@pytest.mark.usefixtures("places")
async def test_listing_shows_and_finds_no_address(
    hass: HomeAssistant, call_tool: CallTool
) -> None:
    """Filtering on the real address would confirm a guess at it."""
    listed = await call_tool("list_entities", domain="sensor")
    summaries = {item["entity_id"]: item for item in listed.data["items"]}
    assert summaries[_GEOCODED]["state"] == REDACTED
    assert summaries[_HERE_ORIGIN]["state"] == REDACTED
    assert summaries[_WAZE]["state"] == "23"
    guessed = await call_tool("list_entities", state=_ADDRESS)
    assert guessed.data["items"] == []


@pytest.mark.usefixtures("recorder_mock", "places")
@pytest.mark.parametrize("entity_id", [_GEOCODED, _HERE_ORIGIN])
async def test_the_history_of_an_address_is_withheld(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    entity_id: str,
) -> None:
    """It holds each address the phone was at, or each place a route started."""
    for name, args in (
        ("get_entity_history", {"entity_ids": [entity_id]}),
        (
            "get_extended_history",
            {
                "entity_id": entity_id,
                "start": "2026-01-01T00:00:00+00:00",
                "reason": _REASON,
            },
        ),
    ):
        with pytest.raises(Exception) as err:
            await call_tool(name, **args)
        key = getattr(err.value, "translation_key", None)
        assert key == "history_withheld_location"
    # A history holds no attributes, so that of a travel time gives no place away.
    travel = await call_tool("get_entity_history", entity_ids=[_WAZE])
    assert travel.data["entities"][_WAZE]["exists"] is True

    await apply_options(hass, init_integration, excluded_entities=[entity_id])
    hidden = await call_tool("get_entity_history", entity_ids=[entity_id])
    assert hidden.data["entities"][entity_id]["exists"] is False

    await apply_options(hass, init_integration, redact_location=False)
    readable = await call_tool("get_entity_history", entity_ids=[entity_id])
    assert readable.data["entities"][entity_id]["exists"] is True


@pytest.mark.usefixtures("places")
async def test_all_places_are_shown_while_location_is(
    hass: HomeAssistant, init_integration: MockConfigEntry, call_tool: CallTool
) -> None:
    """The owner can let the client see the location."""
    await apply_options(hass, init_integration, redact_location=False)
    result = await call_tool("get_entity", entity_ids=[_GEOCODED, _WAZE, _HERE_ORIGIN])
    entities = _by_entity(result)
    assert entities[_GEOCODED]["state"] == _ADDRESS
    assert entities[_GEOCODED]["attributes"]["Postal Code"] == "1234 AB"
    assert entities[_WAZE]["attributes"]["origin"] == _HOME
    assert entities[_HERE_ORIGIN]["state"] == "Main Street"


@pytest.mark.usefixtures("places")
async def test_a_trace_shows_no_address(
    hass: HomeAssistant, call_tool: CallTool
) -> None:
    """A trace holds the state that triggered a run, with its attributes."""
    for component in ("websocket_api", "config"):
        assert await async_setup_component(hass, component, {})
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "id": "on_the_move",
                "alias": "on the move",
                "triggers": [{"trigger": "state", "entity_id": _GEOCODED}],
                "actions": [{"delay": {"seconds": 0}}],
            }
        },
    )
    await hass.async_block_till_done()
    hass.states.async_set(
        _GEOCODED, _WORK, {**_ADDRESS_PARTS, "Locality": "Shelbyville", **_NAMED}
    )
    await hass.async_block_till_done()

    runs = await call_tool("get_automation_trace", entity_id="automation.on_the_move")
    run_id = runs.data["items"][0]["run_id"]
    run = await call_tool(
        "get_automation_trace",
        entity_id="automation.on_the_move",
        run_id=run_id,
        include_variables=True,
    )
    states = list(_states_of(run.data, _GEOCODED))
    assert states
    for shown in states:
        assert shown["state"] == REDACTED
        assert shown["attributes"]["Locality"] == REDACTED
        assert shown["attributes"]["friendly_name"] == _NAMED["friendly_name"]
    text = json.dumps(run.data, default=str)
    for place in (_ADDRESS, _WORK, "Springfield", "Shelbyville"):
        assert place not in text
