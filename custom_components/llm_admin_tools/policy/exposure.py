"""Which tools and which of Home Assistant's data the settings let through."""

from collections.abc import Callable

from homeassistant.components.homeassistant.const import DATA_EXPOSED_ENTITIES
from homeassistant.components.homeassistant.exposed_entities import (
    async_should_expose,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity import entity_sources
from homeassistant.loader import IntegrationNotLoaded, async_get_loaded_integration

from .settings import ExposureSettings

# The assistant that the Expose page of Assist configures.
_ASSISTANT = "conversation"
# Home Assistant names a logger after each of these, with their name in its records.
_DOMAINS_WITH_OWN_LOGGER = ("automation", "script")


def _exposed_to_assist(hass: HomeAssistant, entity_id: str) -> bool:
    """Return if an entity is exposed to Assist.

    From 2026.11 this can be read without storing anything. Up to 2026.10 the only way
    to ask stores the default for an entity that has no setting yet, as Assist does.
    """
    exposed_entities = hass.data[DATA_EXPOSED_ENTITIES]
    read = getattr(exposed_entities, "async_get_should_expose", None)
    if read is not None:
        return bool(read(_ASSISTANT, entity_id))
    return async_should_expose(hass, _ASSISTANT, entity_id)


def _parent_device(
    hass: HomeAssistant, device: dr.ChildDeviceEntry
) -> dr.DeviceEntry | None:
    """Return the device a child device is a part of."""
    return dr.async_get(hass).async_get(
        device.parent_device_id, include_child_devices=False
    )


def _entity_device(
    hass: HomeAssistant, entry: er.RegistryEntry
) -> dr.AnyDeviceEntry | None:
    """Return the device of a registry entry, if it still exists."""
    if entry.device_id is None:
        return None
    return dr.async_get(hass).async_get(entry.device_id)


def device_area_id(hass: HomeAssistant, device: dr.AnyDeviceEntry) -> str | None:
    """Return the area of a device; a child device without one is in its parent's."""
    if device.area_id is not None or not isinstance(device, dr.ChildDeviceEntry):
        return device.area_id
    parent = _parent_device(hass, device)
    return parent.area_id if parent is not None else None


def entity_area_id(hass: HomeAssistant, entry: er.RegistryEntry) -> str | None:
    """Return the area of an entity, inherited from its device if it has none."""
    if entry.area_id is not None:
        return entry.area_id
    device = _entity_device(hass, entry)
    return device_area_id(hass, device) if device is not None else None


class ExposurePolicy:
    """Answer whether something may be shown, without saying why it may not.

    What is excluded behaves as if it did not exist, so that a client cannot
    tell a hidden entity from a mistyped one.
    """

    def __init__(self, hass: HomeAssistant, settings: ExposureSettings) -> None:
        """Initialize the policy."""
        self._hass = hass
        self.settings = settings

    def tool_enabled(self, name: str) -> bool:
        """Return if a tool is offered."""
        enabled = self.settings.enabled_tools
        return enabled is None or name in enabled

    def area_allowed(self, area_id: str | None) -> bool:
        """Return if an area may be shown."""
        return area_id not in self.settings.excluded_areas

    def integration_allowed(self, entry_id: str | None) -> bool:
        """Return if a config entry and what it provides may be shown."""
        return entry_id not in self.settings.excluded_integrations

    @callback
    def logger_filter(self) -> Callable[[str], bool]:
        """Return what says if the records of a logger may be shown.

        What is hidden can only be asked in the event loop, and the log is also read
        outside it, so this settles once what the filter then goes by.
        """
        excluded = self.settings.excluded_loggers
        hidden_trees = self._hidden_integration_loggers()
        hidden = {
            f"homeassistant.components.{entity_id}"
            for entity_id in {
                *self._hass.states.async_entity_ids(_DOMAINS_WITH_OWN_LOGGER),
                *(
                    entity_id
                    for entity_id in self.settings.excluded_entities
                    if entity_id.partition(".")[0] in _DOMAINS_WITH_OWN_LOGGER
                ),
            }
            if not self.entity_allowed(entity_id)
        }

        def allowed(name: str) -> bool:
            return (
                name not in hidden
                and not any(
                    name == tree or name.startswith(f"{tree}.") for tree in hidden_trees
                )
                and not any(text in name for text in excluded)
            )

        return allowed

    @callback
    def _hidden_integration_loggers(self) -> tuple[str, ...]:
        """Return the loggers of each integration with a hidden entry.

        A record does not say which entry it is about, so all of the integration's are
        left out, with those of the libraries its manifest names, even if another
        integration uses them as well.
        """
        domains = {
            entry.domain
            for entry in self._hass.config_entries.async_entries()
            if not self.integration_allowed(entry.entry_id)
        }
        loggers: list[str] = []
        for domain in sorted(domains):
            loggers += (
                f"homeassistant.components.{domain}",
                f"custom_components.{domain}",
            )
            try:
                integration = async_get_loaded_integration(self._hass, domain)
            except IntegrationNotLoaded:
                continue
            loggers += integration.loggers or ()
        return tuple(loggers)

    def _labels_allowed(self, labels: set[str]) -> bool:
        return self.settings.excluded_labels.isdisjoint(labels)

    def _device_source_allowed(self, device: dr.AnyDeviceEntry) -> bool:
        """Return if the integration and labels of a device allow showing it.

        What hides a device also hides the parts it is made of.
        """
        if not (
            self.integration_allowed(device.config_entry_id)
            and self._labels_allowed(device.labels)
        ):
            return False
        if not isinstance(device, dr.ChildDeviceEntry):
            return True
        parent = _parent_device(self._hass, device)
        return parent is None or self._device_source_allowed(parent)

    def device_allowed(self, device: dr.AnyDeviceEntry) -> bool:
        """Return if a device may be shown."""
        return self.area_allowed(
            device_area_id(self._hass, device)
        ) and self._device_source_allowed(device)

    def _registry_entry_allowed(self, entry: er.RegistryEntry) -> bool:
        """Return if a registry entry and the device it belongs to allow showing it.

        An entity's own area overrides that of its device, so it is the resolved
        area that counts, not the device's.
        """
        if not (
            self.integration_allowed(entry.config_entry_id)
            and self._labels_allowed(entry.labels)
        ):
            return False
        if not self.area_allowed(entity_area_id(self._hass, entry)):
            return False
        device = _entity_device(self._hass, entry)
        return device is None or self._device_source_allowed(device)

    def _entity_source_allowed(self, entity_id: str) -> bool:
        """Return if the integration that added an entity allows showing it.

        This also covers an entity without a registry entry, which has no other
        link to its config entry. Some, such as sun.sun, have no link at all, and then
        count as part of each entry of the integration that provides them.
        """
        if not self.settings.excluded_integrations:
            return True
        source = entity_sources(self._hass).get(entity_id)
        if source is None:
            return True
        if (entry_id := source.get("config_entry")) is not None:
            return self.integration_allowed(entry_id)
        return all(
            self.integration_allowed(entry.entry_id)
            for entry in self._hass.config_entries.async_entries(source["domain"])
        )

    @callback
    def entity_allowed(self, entity_id: str) -> bool:
        """Return if an entity may be shown.

        The state machine finds an entity whatever the case of its ID, so the case
        must not let it past what hides it either.
        """
        entity_id = entity_id.strip().lower()
        settings = self.settings
        if (
            entity_id in settings.excluded_entities
            or entity_id.partition(".")[0] in settings.excluded_domains
        ):
            return False
        entry = er.async_get(self._hass).async_get(entity_id)
        if entry is not None and not self._registry_entry_allowed(entry):
            return False
        if not self._entity_source_allowed(entity_id):
            return False
        return not settings.assist_exposed_only or _exposed_to_assist(
            self._hass, entity_id
        )
