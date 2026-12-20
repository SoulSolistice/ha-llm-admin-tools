"""Name what is set up here and may name entity IDs where nothing here can look."""

from typing import Any

from homeassistant.core import HomeAssistant

# What each keeps outside of what the tools read, by the ID of an entity.
_INTEGRATIONS = {
    "alexa": (
        "Alexa, through Home Assistant Cloud or YAML, knows each entity by its ID: a "
        "new ID shows up there as a new device, and routines and groups in the Alexa "
        "app lose the old one. In YAML, its entity_config and filter name them too."
    ),
    "apache_kafka": "Apache Kafka sends states under their entity IDs.",
    "azure_data_explorer": "Azure Data Explorer stores states by entity ID.",
    "azure_event_hub": "Azure Event Hub sends states under their entity IDs.",
    "datadog": "Datadog stores metrics by entity ID.",
    "emulated_hue": "Emulated Hue names the entities it offers in its settings.",
    "emulated_kasa": "Emulated Kasa names the entities it offers in its settings.",
    "esphome": (
        "ESPHome devices can read Home Assistant entities by ID, as the homeassistant "
        "sensor platform does, in their own configuration."
    ),
    "google_assistant": (
        "Google Assistant, through Home Assistant Cloud or YAML, knows each entity by "
        "its ID: a new ID shows up there as a new device, without the room and "
        "routines of the old one. In YAML, its entity_config names them too."
    ),
    "google_pubsub": "Google Pub/Sub sends states under their entity IDs.",
    "graphite": "Graphite stores metrics by entity ID.",
    "homekit": (
        "HomeKit bridges name the entities they include or exclude, and HomeKit "
        "itself keeps its own names and rooms for each."
    ),
    "influxdb": (
        "InfluxDB stores states by entity ID: a new ID starts a new series, and "
        "Grafana or other dashboards on it still ask for the old one."
    ),
    "logentries": "Logentries stores states by entity ID.",
    "mqtt_eventstream": "MQTT Eventstream sends events with entity IDs in them.",
    "mqtt_statestream": "MQTT Statestream publishes states on topics named by ID.",
    "prometheus": "Prometheus labels metrics with the entity ID.",
    "splunk": "Splunk stores states by entity ID.",
}
# Add-ons that act on entities by ID, matched by the end of their slug.
_ADD_ONS = {
    "appdaemon": "AppDaemon apps name entities by ID in their own code.",
    "nodered": "Node-RED flows name entities by ID in their nodes.",
}


def _add_ons(hass: HomeAssistant) -> list[dict[str, str]]:
    """Return the add-ons that may name entities, if this has a Supervisor."""
    if "hassio" not in hass.config.components:
        return []
    from homeassistant.components.hassio import get_addons_info  # noqa: PLC0415

    found = []
    for slug in get_addons_info(hass) or {}:
        for name, why in _ADD_ONS.items():
            if slug == name or slug.endswith(f"_{name}"):
                found.append({"name": slug, "why": why})
    return found


def outside_consumers(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Return what is set up here and may still name an old entity ID.

    None of it can be checked or changed by these tools, so a client can only tell
    the user where to look.
    """
    return [
        *(
            {"name": domain, "why": why}
            for domain, why in _INTEGRATIONS.items()
            if domain in hass.config.components
        ),
        *_add_ons(hass),
    ]
