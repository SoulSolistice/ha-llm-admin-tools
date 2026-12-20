"""Tests for withholding what located states give away where text quotes them."""

from dataclasses import dataclass
from typing import Any, override

import probatio
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.llm_admin_tools.const import (
    CONF_PASSTHROUGH_APIS,
    CONF_PASSTHROUGH_PROMPTS,
    DOMAIN,
)
from custom_components.llm_admin_tools.policy.location_states import (
    located_states,
    located_texts,
)
from custom_components.llm_admin_tools.policy.redaction import (
    REDACTED,
    LocatedState,
    Redactor,
)
from custom_components.llm_admin_tools.policy.settings import ExposureSettings
from custom_components.llm_admin_tools.tools.base import READ_ONLY_ANNOTATIONS
from homeassistant.components.homeassistant.exposed_entities import (
    async_expose_entity,
)
from homeassistant.core import HomeAssistant, split_entity_id
from homeassistant.helpers import entity_registry as er, llm
from homeassistant.setup import async_setup_component

from .conftest import CallTool, apply_options

_WEBHOOK = "5a1e0c3d9f"
# Long enough that YAML wraps it onto a second line, as Assist writes it.
_ADDRESS = (
    "1 Main Street, Springfield, North Haverbrook County, Freedonia Republic, 1234 AB"
)
_GEOCODED = "sensor.phone_geocoded_location"
_RISING = "sensor.sun_next_rising"
_ELEVATION = "sensor.sun_solar_elevation"
_OUTSIDE = "sensor.outside"
# As the Sun integration's sensor holds a time: in UTC, to the second.
_RISING_AT = "2026-12-21T07:15:23+00:00"
# As Assist writes it: in the home's time zone, which is US/Pacific in these tests.
_RISING_LOCAL = "2026-12-20T23:15:23-08:00"
_ELEVATION_AT = "12.34"
# As Assist writes it: at the precision the owner has it shown in.
_ELEVATION_SHOWN = "12.3"
_STATES: dict[str, tuple[str, dict[str, Any]]] = {
    _GEOCODED: (
        _ADDRESS,
        {
            "Areas Of Interest": "N/A",
            "Locality": "Springfield",
            "Location": [52.3702, 4.8952],
            "Postal Code": "1234 AB",
            "Sub Thoroughfare": "1",
            "Thoroughfare": "Main Street",
            "friendly_name": "Phone Geocoded location",
            "icon": "mdi:map",
        },
    ),
    _RISING: (_RISING_AT, {"device_class": "timestamp"}),
    _ELEVATION: (_ELEVATION_AT, {"unit_of_measurement": "°"}),
    _OUTSIDE: ("4.5", {"unit_of_measurement": "°C"}),
}
# Who made each entity: its integration and its unique ID.
_MADE_BY = {
    _GEOCODED: ("mobile_app", f"{_WEBHOOK}_geocoded_location"),
    _RISING: ("sun", "sun-next_rising"),
    _ELEVATION: ("sun", "sun-solar_elevation"),
}


@pytest.fixture
async def located(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """Have a phone's address and the sun's sensors, all exposed to Assist."""
    for component in ("homeassistant", "intent", "llm"):
        assert await async_setup_component(hass, component, {})
    registry = er.async_get(hass)
    config_entries: dict[str, MockConfigEntry] = {}
    for entity_id, (integration, unique_id) in _MADE_BY.items():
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
        )
    registry.async_update_entity_options(_ELEVATION, "sensor", {"display_precision": 1})
    for entity_id, (state, attributes) in _STATES.items():
        hass.states.async_set(entity_id, state, attributes)
        async_expose_entity(hass, "conversation", entity_id, True)
    await hass.async_block_till_done()


async def _live_context(
    hass: HomeAssistant, entry: MockConfigEntry, call_tool: CallTool, **options: Any
) -> str:
    """Return what Assist's GetLiveContext writes, with its lines joined again."""
    await apply_options(
        hass, entry, **{CONF_PASSTHROUGH_APIS: [llm.LLM_API_ASSIST]}, **options
    )
    result = await call_tool("homeassistant__GetLiveContext")
    assert not result.error
    text = result.data["result"]
    assert isinstance(text, str)
    return " ".join(text.split())


@pytest.mark.usefixtures("located")
async def test_live_context_shows_no_address_and_no_time_of_the_sun(
    hass: HomeAssistant, init_integration: MockConfigEntry, call_tool: CallTool
) -> None:
    """Assist writes states into its text, with no entity ID next to them."""
    text = await _live_context(hass, init_integration, call_tool)
    for withheld in (
        _ADDRESS,
        # Only part of the address, and on the line YAML wraps it onto.
        "Haverbrook",
        "Main Street",
        _RISING_AT,
        _RISING_LOCAL,
        _ELEVATION_AT,
        _ELEVATION_SHOWN,
    ):
        assert withheld not in text
    assert text.count(REDACTED) == 3
    assert text.count("domain: sensor") == 4
    assert "state: '4.5'" in text


@pytest.mark.usefixtures("located")
async def test_live_context_shows_them_while_location_is(
    hass: HomeAssistant, init_integration: MockConfigEntry, call_tool: CallTool
) -> None:
    """The owner can let the client see the location."""
    text = await _live_context(hass, init_integration, call_tool, redact_location=False)
    assert _ADDRESS in text
    # Not as the states hold them, which is why those forms are withheld too.
    assert _RISING_LOCAL in text
    assert _RISING_AT not in text
    assert f"state: '{_ELEVATION_SHOWN}'" in text
    assert REDACTED not in text


@dataclass(kw_only=True)
class _QuotingAPI(llm.API):
    """An API of another integration whose instructions and tool quote states."""

    @override
    async def async_get_api_instance(
        self, llm_context: llm.LLMContext
    ) -> llm.APIInstance:
        """Return a tool that writes the address of the phone into its text."""
        return llm.APIInstance(
            api=self,
            api_prompt=f"The phone is at {_ADDRESS}, the sun rises at {_RISING_AT}.",
            llm_context=llm_context,
            tools=[_QuotingTool()],
        )


class _QuotingTool(llm.Tool):
    """A tool that writes the state of the phone's address into text."""

    name = "where_is_the_phone"
    description = "Says where the phone is."
    parameters = probatio.Schema({})
    annotations = READ_ONLY_ANNOTATIONS

    @override
    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> llm.ToolResult:
        """Say where the phone is."""
        state = hass.states.get(_GEOCODED)
        assert state is not None
        return llm.ToolResult(data={"text": f"The phone is at {state.state}."})


@pytest.mark.usefixtures("located")
async def test_instructions_and_text_of_another_api_show_no_address(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    admin_context: llm.LLMContext,
    call_tool: CallTool,
) -> None:
    """Any text that quotes a located state, as it is."""
    unregister = llm.async_register_api(hass, _QuotingAPI(hass=hass, id="q", name="Q"))
    try:
        await apply_options(
            hass,
            init_integration,
            **{CONF_PASSTHROUGH_APIS: ["q"], CONF_PASSTHROUGH_PROMPTS: True},
        )
        instance = await llm.async_get_api(hass, DOMAIN, admin_context)
        assert f"The phone is at {REDACTED}, the sun rises at {REDACTED}." in (
            instance.api_prompt
        )
        result = await call_tool("where_is_the_phone")
        assert result.data == {"text": f"The phone is at {REDACTED}."}
    finally:
        unregister()


def test_located_texts_are_withheld_where_they_stand_whole() -> None:
    """Not as part of a longer word or number, so other text stays readable."""
    redactor = Redactor()
    live = redactor.hold()
    live.add_located({"1 Main Street, Springfield", "Main Street", "12.34", " "})
    for text, scrubbed in (
        ("At 1 Main Street, Springfield.", f"At {REDACTED}."),
        ("state: 1 Main\n    Street, Springfield", f"state: {REDACTED}"),
        ("On Main Street, then Main Streetcar", f"On {REDACTED}, then Main Streetcar"),
        ("elevation: '12.34'", f"elevation: '{REDACTED}'"),
        ("[12.34, 4]", f"[{REDACTED}, 4]"),
        (
            "112.34 12.345 1.12.34 10:12.34 12.34.5",
            "112.34 12.345 1.12.34 10:12.34 12.34.5",
        ),
        ("main street", "main street"),
    ):
        assert redactor.scrub_text(text) == scrubbed
    assert redactor.shown_state("sensor.outside", "12.34") == REDACTED
    live.release()
    assert redactor.scrub_text("At Main Street") == "At Main Street"


def test_located_texts_are_held_by_each_call() -> None:
    """One call that ends cannot take away what one still being redacted needs."""
    redactor = Redactor()
    first = redactor.hold()
    second = redactor.hold()
    first.add_located({"Main Street"})
    second.add_located({"Main Street", "Springfield"})
    second.add_located({"Springfield"})
    first.release()
    assert redactor.scrub_text("Main Street, Springfield") == f"{REDACTED}, {REDACTED}"
    second.release()
    assert redactor.scrub_text("Main Street, Springfield") == "Main Street, Springfield"


def test_located_texts_are_kept_while_location_is() -> None:
    """The owner can let the client see the location."""
    redactor = Redactor(settings=ExposureSettings(redact_location=False))
    live = redactor.hold()
    live.add_located({"Main Street"})
    assert redactor.scrub_text("On Main Street") == "On Main Street"
    live.release()


async def test_located_texts_are_the_values_withheld_by_entity(
    hass: HomeAssistant,
) -> None:
    """The states and attributes withheld, as they are and as Assist writes them."""
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor", "sun", "sun-solar_elevation", suggested_object_id="sun_elevation"
    )
    registry.async_update_entity_options(
        "sensor.sun_elevation", "sensor", {"display_precision": 1}
    )
    states: dict[str, tuple[str, dict[str, Any]]] = {
        "sensor.address": (" 1 Main Street ", dict(_STATES[_GEOCODED][1])),
        "sensor.rising": (_RISING_AT, {"device_class": "timestamp"}),
        "sensor.setting": ("unknown", {"device_class": "timestamp"}),
        "sensor.sun_elevation": (_ELEVATION_AT, {}),
        "sensor.short": ("1", {}),
        "sensor.commute": (
            "23",
            {"origin": "52.3702,4.8952", "route": 4, "destination": "N/A"},
        ),
    }
    for entity_id, (state, attributes) in states.items():
        hass.states.async_set(entity_id, state, attributes)
    address = LocatedState(fields=frozenset({"state"}), every_attribute=True)
    located = {
        "sensor.address": address,
        "sensor.rising": LocatedState(fields=frozenset({"state", "last_changed"})),
        "sensor.setting": LocatedState(fields=frozenset({"state"})),
        "sensor.sun_elevation": LocatedState(fields=frozenset({"state"})),
        "sensor.short": LocatedState(fields=frozenset({"state"})),
        "sensor.commute": LocatedState(
            attributes=frozenset({"origin", "route", "destination"})
        ),
        "sensor.gone": address,
    }
    assert located_texts(hass, located) == {
        "1 Main Street",
        "Springfield",
        "1234 AB",
        "Main Street",
        _RISING_AT,
        _RISING_LOCAL,
        _ELEVATION_AT,
        _ELEVATION_SHOWN,
        "52.3702,4.8952",
    }


async def test_short_parts_of_an_address_are_left_out_of_text(
    hass: HomeAssistant,
) -> None:
    """A house number or a country code would cut into dates and numbers everywhere.

    Where a result names the entity, they are withheld all the same.
    """
    attributes = {
        "ISO Country Code": " DE ",
        "Postal Code": "1234",
        "Sub Locality": "Old Town",
        "Sub Thoroughfare": "12",
    }
    hass.states.async_set("sensor.address", "12 Main Street", attributes)
    address = LocatedState(fields=frozenset({"state"}), every_attribute=True)
    located = {"sensor.address": address}
    texts = located_texts(hass, located)
    assert texts == {"12 Main Street", "1234", "Old Town"}
    redactor = Redactor()
    redactor.change_located_states(located)
    live = redactor.hold()
    live.add_located(texts)
    assert redactor.scrub_text("On 2026-12-21: 12 W, DE") == "On 2026-12-21: 12 W, DE"
    assert redactor.scrub_text("In Old Town, 1234") == f"In {REDACTED}, {REDACTED}"
    assert redactor.redact(
        {"entity_id": "sensor.address", "state": "12", "attributes": attributes}
    ) == {
        "entity_id": "sensor.address",
        "state": REDACTED,
        "attributes": dict.fromkeys(attributes, REDACTED),
    }
    live.release()


def test_an_entity_id_listed_under_a_located_one_is_no_state() -> None:
    """As where an old ID is mapped to a new one, while its state stays withheld."""
    redactor = Redactor()
    redactor.change_located_states({_RISING: LocatedState(fields=frozenset({"state"}))})
    renamed = {_RISING: "sensor.home_sun_next_rising"}
    assert redactor.redact({"replacements": renamed}) == {"replacements": renamed}
    assert redactor.redact({"states": {_RISING: _RISING_AT}}) == {
        "states": {_RISING: REDACTED}
    }


@pytest.mark.usefixtures("located")
async def test_located_entities_give_their_texts(hass: HomeAssistant) -> None:
    """Those ``located_states`` finds, by the integration that made them."""
    texts = located_texts(hass, located_states(hass))
    assert {_ADDRESS, _RISING_LOCAL, _ELEVATION_SHOWN} <= texts
    assert "4.5" not in texts
