"""Tests for the settings page in the sidebar and its commands."""

from http import HTTPStatus
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import (
    ClientSessionGenerator,
    MockHAClientWebSocket,
    WebSocketGenerator,
)

from custom_components.llm_admin_tools.const import (
    CONF_ENABLED_TOOLS,
    CONF_EXCLUDED_DOMAINS,
    CONF_REDACT_NETWORK,
    CONF_SCRUB_ESPHOME_SECRETS,
    DOMAIN,
)
from custom_components.llm_admin_tools.panel import (
    PANEL_ELEMENT,
    PANEL_FILE,
    PANEL_FILE_URL,
    PANEL_URL_PATH,
)
from custom_components.llm_admin_tools.policy.yaml_paths import DEFAULT_YAML_PATHS
from custom_components.llm_admin_tools.settings_steps import ALL_TOOL_NAMES
from homeassistant.auth.models import User
from homeassistant.components.frontend import DATA_PANELS, Panel
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar, label_registry as lr
from homeassistant.loader import async_get_integration
from homeassistant.setup import async_setup_component

from .conftest import CallTool, apply_options

_SETTINGS = f"{DOMAIN}/settings"
_SAVE = f"{DOMAIN}/settings/save"
_AUDIT_LOG = f"{DOMAIN}/audit_log"
_RENEW = f"{DOMAIN}/renew"
_REASON = "Asked for by the user in this test."
_LOAD_SECRETS = "custom_components.llm_admin_tools.async_load_secret_files"


def _panel(hass: HomeAssistant) -> Panel | None:
    return hass.data.get(DATA_PANELS, {}).get(PANEL_URL_PATH)


def _field(settings: dict[str, Any], step_id: str, name: str) -> dict[str, Any]:
    step = next(step for step in settings["steps"] if step["id"] == step_id)
    return next(field for field in step["fields"] if field["name"] == name)


async def _send(client: MockHAClientWebSocket, **message: Any) -> dict[str, Any]:
    await client.send_json_auto_id(message)
    response: dict[str, Any] = await client.receive_json()
    return response


@pytest.fixture
async def ws(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
) -> MockHAClientWebSocket:
    """Return a connection of an administrator, with the integration set up."""
    return await hass_ws_client(hass)


@pytest.mark.usefixtures("init_integration")
async def test_page_is_in_the_sidebar_for_administrators(hass: HomeAssistant) -> None:
    """Configure on the integration's card leads to it, from the menu there."""
    panel = _panel(hass)
    assert panel is not None
    assert panel.require_admin is True
    assert panel.show_in_sidebar is True
    assert panel.sidebar_title == "LLM Admin Tools"
    assert panel.config is not None
    custom = panel.config["_panel_custom"]
    assert custom["name"] == PANEL_ELEMENT
    assert custom["module_url"].startswith(f"{PANEL_FILE_URL}?v=")


async def test_page_stays_through_a_reload_and_goes_with_the_entry(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Saving reloads the entry, which must not take the page from under the owner."""
    panel = _panel(hass)
    assert await hass.config_entries.async_reload(init_integration.entry_id)
    assert _panel(hass) is panel

    await hass.config_entries.async_set_disabled_by(
        init_integration.entry_id, ConfigEntryDisabler.USER
    )
    assert _panel(hass) is None
    await hass.config_entries.async_set_disabled_by(init_integration.entry_id, None)
    await hass.async_block_till_done()
    assert _panel(hass) is not None

    await hass.config_entries.async_remove(init_integration.entry_id)
    assert _panel(hass) is None


@pytest.mark.usefixtures("mock_secret_values")
async def test_page_is_served(
    hass: HomeAssistant, hass_client: ClientSessionGenerator
) -> None:
    """The page is one file, at an address that changes with it."""
    assert await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    panel = _panel(hass)
    assert panel is not None
    assert panel.config is not None

    client = await hass_client()
    response = await client.get(panel.config["_panel_custom"]["module_url"])
    assert response.status == HTTPStatus.OK
    assert await response.read() == PANEL_FILE.read_bytes()


async def test_settings_can_be_changed_when_setting_up_fails(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    """What keeps the entry from loading can be changed on the page, which starts it."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    with patch(_LOAD_SECRETS, side_effect=HomeAssistantError):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert _panel(hass) is not None

    client = await hass_ws_client(hass)
    settings = (await _send(client, type=_SETTINGS))["result"]
    assert settings["state"] == "setup_retry"
    audit_log = (await _send(client, type=_AUDIT_LOG))["result"]
    assert audit_log == {"loaded": False, "entries": []}

    with patch(_LOAD_SECRETS, return_value=[]):
        saved = await _send(
            client,
            type=_SAVE,
            step="redaction",
            values={CONF_SCRUB_ESPHOME_SECRETS: False},
        )
    assert saved["result"]["errors"] == {}
    assert saved["result"]["state"] == "loaded"
    assert entry.options[CONF_SCRUB_ESPHOME_SECRETS] is False


async def test_settings_are_the_steps_of_the_menu(
    hass: HomeAssistant, ws: MockHAClientWebSocket
) -> None:
    """Each step comes with its fields as a form gets them, their values and texts."""
    ar.async_get(hass).async_create("Wintergarten")
    lr.async_get(hass).async_create("Kids")
    response = await _send(ws, type=_SETTINGS, language="en")
    assert response["success"]
    settings = response["result"]

    assert [step["id"] for step in settings["steps"]] == [
        "tools",
        "other_tools",
        "scope",
        "redaction",
        "writes",
    ]
    assert settings["state"] == "loaded"
    assert settings["version"] == str(
        (await async_get_integration(hass, DOMAIN)).version
    )
    assert _field(settings, "tools", CONF_ENABLED_TOOLS)["value"] == ALL_TOOL_NAMES
    assert _field(settings, "redaction", "redact_location")["value"] is True
    assert _field(settings, "redaction", CONF_REDACT_NETWORK)["value"] is False
    assert _field(settings, "writes", "write_yaml_paths")["value"] == list(
        DEFAULT_YAML_PATHS
    )
    assert "area" in _field(settings, "scope", "excluded_areas")["selector"]
    texts = settings["texts"]
    assert texts["options.step.scope.data.excluded_areas"] == "Hidden areas"
    assert texts["selector.tool.options.list_areas"] == "List areas"
    assert {"value": "wintergarten", "label": "Wintergarten"} in settings["areas"]
    assert [label["label"] for label in settings["labels"]] == ["Kids"]
    assert settings["mcp_servers"] == 0


@pytest.mark.parametrize(
    "command",
    [
        {"type": _SETTINGS},
        {"type": _SAVE, "step": "tools", "values": {}},
        {"type": _AUDIT_LOG},
        {"type": _RENEW},
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_only_administrators(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
    command: dict[str, Any],
) -> None:
    """Other users can neither read nor change what clients may do."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    response = await _send(client, **command)
    assert not response["success"]
    assert response["error"]["code"] == "unauthorized"


async def test_a_change_is_saved_and_applied(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    ws: MockHAClientWebSocket,
    call_tool: CallTool,
) -> None:
    """Saving reloads the entry, which applies the change, as the menu does."""
    hass.states.async_set("light.a", "on")
    response = await _send(
        ws, type=_SAVE, step="scope", values={CONF_EXCLUDED_DOMAINS: ["light"]}
    )
    result = response["result"]
    assert result["errors"] == {}
    assert _field(result, "scope", CONF_EXCLUDED_DOMAINS)["value"] == ["light"]
    assert init_integration.options[CONF_EXCLUDED_DOMAINS] == ["light"]
    assert (await call_tool("list_entities")).data["total_count"] == 0


async def test_input_is_checked_as_in_the_menu(
    hass: HomeAssistant, init_integration: MockConfigEntry, ws: MockHAClientWebSocket
) -> None:
    """A step refuses what its form would, and saves only its own fields."""
    await apply_options(
        hass,
        init_integration,
        **{CONF_ENABLED_TOOLS: ["list_areas"], CONF_REDACT_NETWORK: True},
    )
    refused = await _send(ws, type=_SAVE, step="tools", values={CONF_ENABLED_TOOLS: []})
    assert refused["result"] == {
        "errors": {CONF_ENABLED_TOOLS: "no_tools_selected"},
        "placeholders": {},
    }
    unknown = await _send(
        ws, type=_SAVE, step="tools", values={CONF_ENABLED_TOOLS: ["no_such_tool"]}
    )
    assert unknown["result"]["errors"] == {CONF_ENABLED_TOOLS: "invalid_value"}
    elsewhere = await _send(
        ws,
        type=_SAVE,
        step="tools",
        values={CONF_ENABLED_TOOLS: ["list_areas"], CONF_REDACT_NETWORK: False},
    )
    assert elsewhere["result"]["errors"] == {CONF_REDACT_NETWORK: "invalid_value"}
    assert init_integration.options == {
        CONF_ENABLED_TOOLS: ["list_areas"],
        CONF_REDACT_NETWORK: True,
    }

    # All tools are saved as none chosen, so that a tool added later is on.
    saved = await _send(
        ws, type=_SAVE, step="tools", values={CONF_ENABLED_TOOLS: ALL_TOOL_NAMES}
    )
    assert saved["result"]["errors"] == {}
    assert init_integration.options == {CONF_REDACT_NETWORK: True}


async def test_saving_what_is_saved_does_not_reload(
    init_integration: MockConfigEntry, ws: MockHAClientWebSocket
) -> None:
    """Clients are only told to fetch their tools again when something changed."""
    runtime = init_integration.runtime_data
    saved = await _send(
        ws, type=_SAVE, step="tools", values={CONF_ENABLED_TOOLS: ALL_TOOL_NAMES}
    )
    assert saved["result"]["errors"] == {}
    assert init_integration.runtime_data is runtime


async def test_audit_log_links_calls_and_their_changes(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    call_tool: CallTool,
    hass_admin_user: User,
) -> None:
    """Every call, newest first, with what it changed and who made it."""
    # It adds views, which the web server takes only before a client connects.
    assert await async_setup_component(hass, "config", {})
    ws = await hass_ws_client(hass)
    await apply_options(hass, init_integration, write_subjects=["labels"])
    runtime = init_integration.runtime_data
    # Recorded before calls and changes were linked, by a user since removed.
    runtime.journal.record("write_helper", "old change", "gone", True, "back then")
    await call_tool("list_areas")
    await call_tool(
        "write_registry_item",
        kind="label",
        operation="create",
        fields={"name": "Kids"},
        reason=_REASON,
    )
    with pytest.raises(HomeAssistantError):
        await call_tool("get_entity", entity_id="sensor.missing")

    entries = (await _send(ws, type=_AUDIT_LOG))["result"]["entries"]
    assert [entry["tool"] for entry in entries] == [
        "get_entity",
        "write_registry_item",
        "list_areas",
        "write_helper",
    ]
    failed, created, listed, old = entries
    assert failed["success"] is False
    assert failed["changes"] == []
    assert created["reason"] == _REASON
    assert created["user"] == hass_admin_user.name
    assert created["changes"] == [{"summary": "create label: name", "success": True}]
    assert listed["changes"] == []
    assert listed["reason"] is None
    assert old == {
        "timestamp": old["timestamp"],
        "tool": "write_helper",
        "success": True,
        "reason": "back then",
        "user": None,
        "changes": [{"summary": "old change", "success": True}],
    }


async def test_renew_reloads_the_mcp_server(
    hass: HomeAssistant,
    mcp_server_entry: MockConfigEntry,
    ws: MockHAClientWebSocket,
) -> None:
    """The owner can end the sessions of clients over SSE from the page."""
    sessions = mcp_server_entry.runtime_data
    assert (await _send(ws, type=_SETTINGS))["result"]["mcp_servers"] == 1
    assert (await _send(ws, type=_RENEW))["result"] == {"renewed": 1}
    assert mcp_server_entry.runtime_data is not sessions


async def test_renew_without_the_mcp_server(ws: MockHAClientWebSocket) -> None:
    """Nothing is reloaded, and the page says so."""
    assert (await _send(ws, type=_RENEW))["result"] == {"renewed": 0}


async def test_commands_answer_without_an_entry(
    hass: HomeAssistant, init_integration: MockConfigEntry, ws: MockHAClientWebSocket
) -> None:
    """The commands stay until a restart, after the integration is removed."""
    await hass.config_entries.async_remove(init_integration.entry_id)
    for command in (
        {"type": _SETTINGS},
        {"type": _SAVE, "step": "tools", "values": {}},
        {"type": _AUDIT_LOG},
    ):
        response = await _send(ws, **command)
        assert response["error"]["code"] == "not_found"
