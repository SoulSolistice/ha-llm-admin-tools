"""Tests for withholding what the Sun integration gives away about the location."""

from collections.abc import Iterator
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.llm_admin_tools.policy.redaction import (
    REDACTED,
    LocatedState,
    Redactor,
)
from custom_components.llm_admin_tools.policy.settings import ExposureSettings
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from .conftest import CallTool, apply_options

_REASON = "Asked for by the user in this test."
_TIMES = ("next_dawn", "next_dusk", "next_midnight", "next_noon", "next_rising")
_SUN_ATTRIBUTES = (*_TIMES, "next_setting", "azimuth", "elevation")
_RISING = "sensor.sun_next_rising"
_FIELDS = {
    _RISING: LocatedState(fields=frozenset({"state", "last_changed"})),
    "sun.sun": LocatedState(fields=frozenset({"last_changed"})),
}


# The sun polls, through a platform of its own that stays when its entry is unloaded.
pytestmark = pytest.mark.parametrize("expected_lingering_timers", [True])


@pytest.fixture
async def sun(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> MockConfigEntry:
    """Have the Sun integration, with the entities it leaves off by default on."""
    entry = MockConfigEntry(domain="sun")
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    for domain, key in (
        ("sensor", "solar_elevation"),
        ("binary_sensor", "solar_rising"),
    ):
        registry.async_get_or_create(
            domain,
            "sun",
            f"{entry.entry_id}-{key}",
            suggested_object_id=f"sun_{key}",
            config_entry=entry,
        )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set("sensor.outside", "4.5")
    return entry


def _states_of(value: Any, entity_id: str) -> Iterator[dict[str, Any]]:
    """Yield each state of an entity, wherever in a result it is."""
    if isinstance(value, dict):
        if value.get("entity_id") == entity_id and "last_changed" in value:
            yield value
        for item in value.values():
            yield from _states_of(item, entity_id)
    elif isinstance(value, list):
        for item in value:
            yield from _states_of(item, entity_id)


@pytest.mark.parametrize(
    "key", ["azimuth", "solar_azimuth", "next_rising", "nextSetting", "next_noon"]
)
def test_where_the_sun_is_counts_as_location(key: str) -> None:
    """Its angles and the times of its events give the coordinates back."""
    assert Redactor().is_sensitive_key(key)
    off = Redactor(settings=ExposureSettings(redact_location=False))
    assert not off.is_sensitive_key(key)


@pytest.mark.parametrize("key", ["rising", "setting", "next_run", "noon"])
def test_other_words_of_the_sun_stay_readable(key: str) -> None:
    """Whether it rises says nothing about where, and the words have other uses."""
    assert not Redactor().is_sensitive_key(key)


def test_fields_of_located_states_are_withheld() -> None:
    """In a state, wherever it is, and where a state is listed under its entity."""
    redactor = Redactor()
    redactor.change_located_states(_FIELDS)
    data = {
        "states": [
            {"entity_id": _RISING, "state": "07:15", "last_changed": "07:15"},
            {"entity_id": "sun.sun", "state": "above_horizon", "last_changed": "x"},
            {"entity_id": "sensor.outside", "state": "4", "last_changed": "y"},
            {"entity_id": ["sun.sun"], "last_changed": "z"},
        ],
        "before": {_RISING: "07:15", "sun.sun": "above_horizon", "sensor.x": "1"},
        "nested": {_RISING: {"state": "kept, as it is not a state"}},
    }
    assert redactor.redact(data) == {
        "states": [
            {"entity_id": _RISING, "state": REDACTED, "last_changed": REDACTED},
            {
                "entity_id": "sun.sun",
                "state": "above_horizon",
                "last_changed": REDACTED,
            },
            {"entity_id": "sensor.outside", "state": "4", "last_changed": "y"},
            {"entity_id": ["sun.sun"], "last_changed": "z"},
        ],
        "before": {_RISING: REDACTED, "sun.sun": "above_horizon", "sensor.x": "1"},
        "nested": {_RISING: {"state": "kept, as it is not a state"}},
    }
    assert redactor.shown_state(_RISING, "07:15") == REDACTED
    assert redactor.shown_state("sun.sun", "above_horizon") == "above_horizon"
    assert redactor.shown_state("sensor.mail", "me@example.com") == REDACTED


def test_located_states_are_kept_while_location_is() -> None:
    """The owner can let the client see the location."""
    redactor = Redactor(settings=ExposureSettings(redact_location=False))
    redactor.change_located_states(_FIELDS)
    state = {"entity_id": _RISING, "state": "07:15", "last_changed": "07:15"}
    assert redactor.redact(state) == state
    assert redactor.shown_state(_RISING, "07:15") == "07:15"


async def test_the_sun_is_shown_up_or_down_and_no_more(
    hass: HomeAssistant, sun: MockConfigEntry, call_tool: CallTool
) -> None:
    """Whether it is up and rising stays, as it says nothing about where."""
    state = hass.states.get("sun.sun")
    assert state is not None
    result = (await call_tool("get_entity", entity_id="sun.sun")).data
    assert result["state"] == state.state
    assert result["attributes"]["rising"] is state.attributes["rising"]
    for name in _SUN_ATTRIBUTES:
        assert state.attributes[name] != REDACTED
        assert result["attributes"][name] == REDACTED
    assert result["last_changed"] == REDACTED
    assert result["last_updated"] == REDACTED


async def test_the_sensors_of_the_sun_are_withheld(
    hass: HomeAssistant, sun: MockConfigEntry, call_tool: CallTool
) -> None:
    """Their values are times and angles; when the one that rises changed is noon."""
    rising = "binary_sensor.sun_solar_rising"
    elevation = "sensor.sun_solar_elevation"
    result = await call_tool("get_entity", entity_ids=[_RISING, elevation, rising])
    entities = {entity["entity_id"]: entity for entity in result.data["entities"]}
    for entity_id in (_RISING, elevation):
        assert entities[entity_id]["state"] == REDACTED
    assert entities[rising]["state"] in {"on", "off"}
    for entity in entities.values():
        assert entity["last_changed"] == REDACTED
        assert entity["last_updated"] == REDACTED
        assert entity["registry"]["platform"] == "sun"

    er.async_get(hass).async_update_entity(_RISING, new_entity_id="sensor.sunrise")
    await hass.async_block_till_done()
    renamed = (await call_tool("get_entity", entity_id="sensor.sunrise")).data
    assert renamed["state"] == REDACTED


async def test_listing_shows_and_finds_only_what_is_shown(
    hass: HomeAssistant, sun: MockConfigEntry, call_tool: CallTool
) -> None:
    """Filtering on the real value would confirm a guess at it."""
    listed = await call_tool(
        "list_entities",
        domain="sensor",
        include_diagnostic=True,
        include_last_changed=True,
    )
    summaries = {item["entity_id"]: item for item in listed.data["items"]}
    assert summaries[_RISING]["state"] == REDACTED
    assert summaries[_RISING]["last_changed"] == REDACTED
    assert summaries["sensor.outside"]["state"] == "4.5"
    assert summaries["sensor.outside"]["last_changed"] != REDACTED

    state = hass.states.get(_RISING)
    assert state is not None
    guessed = await call_tool(
        "list_entities", state=state.state, include_diagnostic=True
    )
    assert guessed.data["items"] == []
    withheld = await call_tool("list_entities", state=REDACTED, include_diagnostic=True)
    assert _RISING in {item["entity_id"] for item in withheld.data["items"]}


@pytest.mark.usefixtures("recorder_mock", "sun")
@pytest.mark.parametrize("entity_id", ["sun.sun", _RISING])
async def test_the_history_of_the_sun_is_withheld(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    entity_id: str,
) -> None:
    """It holds each sunrise and sunset, or each value its sensors had."""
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
    other = await call_tool("get_entity_history", entity_ids=["sensor.outside"])
    assert other.data["entities"]["sensor.outside"]["exists"] is True

    await apply_options(hass, init_integration, excluded_entities=[entity_id])
    hidden = await call_tool("get_entity_history", entity_ids=[entity_id])
    assert hidden.data["entities"][entity_id]["exists"] is False

    await apply_options(hass, init_integration, redact_location=False)
    readable = await call_tool("get_entity_history", entity_ids=[entity_id])
    assert readable.data["entities"][entity_id]["exists"] is True


async def test_all_of_the_sun_is_shown_while_location_is(
    hass: HomeAssistant,
    sun: MockConfigEntry,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
) -> None:
    """The owner can let the client see the location."""
    await apply_options(hass, init_integration, redact_location=False)
    result = await call_tool("get_entity", entity_ids=["sun.sun", _RISING])
    the_sun, sensor = result.data["entities"]
    assert the_sun["attributes"]["next_rising"] != REDACTED
    assert the_sun["last_changed"] != REDACTED
    assert sensor["state"] != REDACTED


async def test_a_service_call_on_the_sun_shows_no_values(
    hass: HomeAssistant,
    sun: MockConfigEntry,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
) -> None:
    """What a call reports before and after lists states under their entities."""
    assert await async_setup_component(hass, "homeassistant", {})
    await apply_options(
        hass,
        init_integration,
        write_subjects=["services"],
        allowed_services=["homeassistant.update_entity"],
    )
    result = await call_tool(
        "call_service",
        domain="homeassistant",
        service="update_entity",
        entity_ids=[_RISING, "sensor.outside"],
        reason=_REASON,
    )
    assert result.data["before"] == {_RISING: REDACTED, "sensor.outside": "4.5"}
    assert result.data["result"]["after"][_RISING] == REDACTED


async def test_a_trace_shows_no_times_of_the_sun(
    hass: HomeAssistant, sun: MockConfigEntry, call_tool: CallTool
) -> None:
    """A trace holds the state that triggered a run, with when it changed."""
    for component in ("websocket_api", "config"):
        assert await async_setup_component(hass, component, {})
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "id": "at_dusk",
                "alias": "at dusk",
                "triggers": [{"trigger": "state", "entity_id": "sun.sun"}],
                "actions": [{"delay": {"seconds": 0}}],
            }
        },
    )
    await hass.async_block_till_done()
    state = hass.states.get("sun.sun")
    assert state is not None
    flipped = "below_horizon" if state.state == "above_horizon" else "above_horizon"
    hass.states.async_set("sun.sun", flipped, state.attributes)
    await hass.async_block_till_done()

    runs = await call_tool("get_automation_trace", entity_id="automation.at_dusk")
    run_id = runs.data["items"][0]["run_id"]
    run = await call_tool(
        "get_automation_trace",
        entity_id="automation.at_dusk",
        run_id=run_id,
        include_variables=True,
    )
    states = list(_states_of(run.data, "sun.sun"))
    assert states
    for shown in states:
        assert shown["state"] in {"above_horizon", "below_horizon"}
        assert shown["attributes"]["next_setting"] == REDACTED
        for field in ("last_changed", "last_updated", "last_reported", "context"):
            assert shown[field] == REDACTED
