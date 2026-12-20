"""The states that give away where the home is, which no key name does.

The Sun integration works out the sun's angles and the times of sunrise, sunset, noon
and the like from the home's coordinates, and these give the coordinates back
closely: solar noon gives the longitude, the length of the day the latitude. Its
sensors hold those values as their states, and the sun rises and sets at the time
its state changes. The names of the sun's own attributes are withheld in
``redaction.py``, wherever they appear.

A travel-time sensor names the places it measures the time between, often the home
by its coordinates or address, under names as common as origin and destination. The
companion app's geocoded location sensor holds the address where a phone is as its
state, and the parts of that address as attributes, named differently on each app.
"""

from collections.abc import Iterator, Mapping
import re

from homeassistant.components.sensor import SensorDeviceClass, async_rounded_state
from homeassistant.const import ATTR_DEVICE_CLASS, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State, callback, split_entity_id
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from ..errors import invalid_input
from .exposure import ExposurePolicy
from .limits import MIN_WITHHELD_TEXT_LENGTH
from .redaction import STATE_FIELD, LocatedState

SUN_DOMAIN = "sun"
# When a state changed or was written. A context ID holds the time it was made.
_LAST_CHANGED = "last_changed"
_TIMES = frozenset({"context", _LAST_CHANGED, "last_reported", "last_updated"})
# Whether the sun is up, or rising, says nothing about where; when that changed does.
_STATE_KEPT_DOMAINS = frozenset({SUN_DOMAIN, "binary_sensor"})
_SUN_KEPT = LocatedState(fields=_TIMES)
_SUN_SENSOR = LocatedState(fields=_TIMES | {STATE_FIELD})

# The places a route runs between, and the roads it takes from one to the other.
TRAVEL_TIME_DOMAINS = ("google_travel_time", "here_travel_time", "waze_travel_time")
_ROUTE = LocatedState(attributes=frozenset({"destination", "origin", "route"}))
# HERE gives each place a sensor of its own, named after it as its state.
_ROUTE_ENDS = frozenset({"destination", "origin"})
_ROUTE_END = LocatedState(fields=frozenset({STATE_FIELD}))

MOBILE_APP_DOMAIN = "mobile_app"
# The app's own ID for the sensor, after that of the phone, as in <webhook ID>_<ID>.
_GEOCODED_LOCATION = "_geocoded_location"
_ADDRESS = LocatedState(fields=frozenset({STATE_FIELD}), every_attribute=True)

# What a history shows of each state it holds.
_IN_HISTORY = frozenset({STATE_FIELD, _LAST_CHANGED})
# What an entity, or the app for iPhones for a part of an address, gives for no value.
_NO_VALUE = frozenset({STATE_UNAVAILABLE, STATE_UNKNOWN, "n/a"})
# A part of an address that says little on its own, such as a house number or the code
# of a country, and that stands whole in much other text: the month of a date, a number
# in a file, a word in capitals.
_COMMON_PART = re.compile(r"\d{1,3}|[A-Za-z]{2}")


def _entries_of(hass: HomeAssistant, domain: str) -> list[er.RegistryEntry]:
    """Return the entities an integration made, renamed or not."""
    registry = er.async_get(hass)
    return [
        entry
        for config_entry in hass.config_entries.async_entries(domain)
        for entry in er.async_entries_for_config_entry(registry, config_entry.entry_id)
    ]


@callback
def sun_entity_ids(hass: HomeAssistant) -> frozenset[str]:
    """Return the sun and the entities the Sun integration made, renamed or not."""
    made = (entry.entity_id for entry in _entries_of(hass, SUN_DOMAIN))
    return frozenset((*hass.states.async_entity_ids(SUN_DOMAIN), *made))


def _travel_time(entry: er.RegistryEntry) -> LocatedState:
    """Return what of a travel-time sensor gives away the places it measures."""
    if entry.translation_key in _ROUTE_ENDS:
        return _ROUTE_END
    return _ROUTE


@callback
def located_states(hass: HomeAssistant) -> dict[str, LocatedState]:
    """Return what of the state of each entity gives away the location.

    For the sun's entities that is when the state changed, and for a sensor its value
    too. For a travel-time sensor, the places and the route; for HERE's sensor of a
    place, its name. For a phone's geocoded location, the address and its parts.
    """
    located = {
        entity_id: (
            _SUN_KEPT
            if split_entity_id(entity_id)[0] in _STATE_KEPT_DOMAINS
            else _SUN_SENSOR
        )
        for entity_id in sun_entity_ids(hass)
    }
    for domain in TRAVEL_TIME_DOMAINS:
        for entry in _entries_of(hass, domain):
            located[entry.entity_id] = _travel_time(entry)
    for entry in _entries_of(hass, MOBILE_APP_DOMAIN):
        if entry.unique_id.endswith(_GEOCODED_LOCATION):
            located[entry.entity_id] = _ADDRESS
    return located


def _written_states(hass: HomeAssistant, state: State) -> Iterator[str]:
    """Yield the state of an entity as it is, and as Assist writes it into text.

    Assist rounds a number to the precision the owner set it to be shown in, and gives
    a time in the home's time zone, as the Sun integration's sensors hold times.
    """
    yield state.state
    yield async_rounded_state(hass, state.entity_id, state)
    if state.attributes.get(ATTR_DEVICE_CLASS) == SensorDeviceClass.TIMESTAMP and (
        moment := dt_util.parse_datetime(state.state)
    ):
        yield dt_util.as_local(moment).isoformat()


def _withholdable(text: str) -> bool:
    """Return if a text gives a value, long enough to withhold wherever it stands.

    What is shorter than text the owner can have withheld would be removed from
    everything, leaving nothing readable.
    """
    return len(text) >= MIN_WITHHELD_TEXT_LENGTH and text.lower() not in _NO_VALUE


@callback
def located_texts(
    hass: HomeAssistant, located: Mapping[str, LocatedState]
) -> frozenset[str]:
    """Return what located states give away right now, to withhold where text has it.

    A tool passed on can write states into its text, as Assist's GetLiveContext does,
    where no entity ID stands next to them. These are the states withheld of the
    entities ``located_states`` gives, and the attributes withheld that are text. Of
    those, a part of an address that says little on its own, such as a house number,
    is left to the results that name its entity: in text it would cut into dates and
    numbers everywhere.
    """
    texts: set[str] = set()
    for entity_id, what in located.items():
        if (state := hass.states.get(entity_id)) is None:
            continue
        if STATE_FIELD in what.fields:
            texts.update(_written_states(hass, state))
        texts.update(
            value
            for name, value in state.attributes.items()
            if isinstance(value, str)
            and what.withholds_attribute(name)
            and not _COMMON_PART.fullmatch(value.strip())
        )
    return frozenset(text for text in map(str.strip, texts) if _withholdable(text))


@callback
def require_history_without_location(
    hass: HomeAssistant, policy: ExposurePolicy, entity_id: str
) -> None:
    """Raise if the history of an entity gives away the location, while it is withheld.

    That of the sun holds each sunrise and sunset, that of its sensors each value they
    had, and that of a geocoded location each address the phone was at. A history
    holds no attributes, so that of a travel time stays. A hidden entity is left to get
    the same answer as one that does not exist.
    """
    if not policy.settings.redact_location or not policy.entity_allowed(entity_id):
        return
    located = located_states(hass).get(entity_id)
    if located is not None and located.fields & _IN_HISTORY:
        raise invalid_input("history_withheld_location", entity_id=entity_id)
