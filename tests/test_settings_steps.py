"""Tests for the steps of the settings, as the settings page saves them."""

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import MockHAClientWebSocket

from custom_components.llm_admin_tools.const import (
    CONF_ALLOWED_SERVICES,
    CONF_ASSIST_EXPOSED_ONLY,
    CONF_ENABLED_TOOLS,
    CONF_EXCLUDED_DOMAINS,
    CONF_EXCLUDED_INTEGRATIONS,
    CONF_EXTRA_REDACTED_TEXT,
    CONF_PROTECTED_ENTITIES,
    CONF_REDACT_LOCATION,
    CONF_REDACT_NETWORK,
    CONF_WRITE_ALLOW_DELETE,
    CONF_WRITE_SUBJECTS,
)
from custom_components.llm_admin_tools.settings_steps import ALL_TOOL_NAMES
from homeassistant.core import HomeAssistant

from .conftest import (
    CallTool,
    apply_options,
    read_settings,
    save_settings,
    select_options,
    settings_field,
)


async def test_tools_saved_and_applied(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    settings_page: MockHAClientWebSocket,
    call_tool: CallTool,
) -> None:
    """Saving reloads the entry, which applies the choice."""
    result = await save_settings(
        hass, settings_page, "tools", {CONF_ENABLED_TOOLS: ["list_areas"]}
    )
    assert result["errors"] == {}
    assert init_integration.options == {CONF_ENABLED_TOOLS: ["list_areas"]}
    await call_tool("list_areas")
    with pytest.raises(Exception, match="not found"):
        await call_tool("list_entities")


async def test_removed_tool_does_not_block_saving(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    settings_page: MockHAClientWebSocket,
) -> None:
    """A saved tool that an update removed is no longer shown as on."""
    await apply_options(
        hass, init_integration, **{CONF_ENABLED_TOOLS: ["removed", "list_areas"]}
    )
    settings = await read_settings(settings_page)
    assert settings_field(settings, "tools", CONF_ENABLED_TOOLS)["value"] == [
        "list_areas"
    ]
    assert select_options(settings, "tools", CONF_ENABLED_TOOLS) == ALL_TOOL_NAMES


async def test_scope_offers_domains_and_takes_others(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    settings_page: MockHAClientWebSocket,
) -> None:
    """A domain with entities is offered; one without can be hidden before it has."""
    hass.states.async_set("light.a", "on")
    settings = await read_settings(settings_page)
    assert "light" in select_options(settings, "scope", CONF_EXCLUDED_DOMAINS)
    await save_settings(
        hass, settings_page, "scope", {CONF_EXCLUDED_DOMAINS: ["camera"]}
    )
    assert init_integration.options[CONF_EXCLUDED_DOMAINS] == ["camera"]


async def test_a_left_out_field_is_cleared(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    settings_page: MockHAClientWebSocket,
) -> None:
    """A step is saved whole, so what it leaves out is emptied, not kept."""
    await apply_options(hass, init_integration, **{CONF_EXCLUDED_DOMAINS: ["light"]})
    await save_settings(hass, settings_page, "scope", {})
    assert init_integration.options[CONF_EXCLUDED_DOMAINS] == []


async def test_steps_keep_each_others_settings(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    settings_page: MockHAClientWebSocket,
) -> None:
    """Saving one step leaves what the other steps saved."""
    await save_settings(
        hass, settings_page, "tools", {CONF_ENABLED_TOOLS: ["list_areas"]}
    )
    await save_settings(hass, settings_page, "scope", {CONF_ASSIST_EXPOSED_ONLY: True})
    await save_settings(hass, settings_page, "redaction", {CONF_REDACT_NETWORK: True})
    assert init_integration.options[CONF_ENABLED_TOOLS] == ["list_areas"]
    assert init_integration.options[CONF_ASSIST_EXPOSED_ONLY] is True
    assert init_integration.options[CONF_REDACT_NETWORK] is True


async def test_integrations_named_and_kept_when_gone(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    settings_page: MockHAClientWebSocket,
) -> None:
    """Entries are named by title and domain; a deleted one stays a valid choice."""
    other = MockConfigEntry(domain="other", title="Other thing")
    other.add_to_hass(hass)
    await apply_options(
        hass, init_integration, **{CONF_EXCLUDED_INTEGRATIONS: ["removed"]}
    )
    options = select_options(
        await read_settings(settings_page), "scope", CONF_EXCLUDED_INTEGRATIONS
    )
    assert {"value": other.entry_id, "label": "Other thing (other)"} in options
    assert {"value": "removed", "label": "removed"} in options
    result = await save_settings(
        hass, settings_page, "scope", {CONF_EXCLUDED_INTEGRATIONS: ["removed"]}
    )
    assert result["errors"] == {}


async def test_redaction_saved_and_applied(
    hass: HomeAssistant, settings_page: MockHAClientWebSocket, call_tool: CallTool
) -> None:
    """Categories can be turned off and text added."""
    hass.states.async_set(
        "sensor.a", "1", {"latitude": 52.5, "note": "my-private-text"}
    )
    before = await call_tool("get_entity", entity_id="sensor.a")
    assert before.data["attributes"]["latitude"] == "**REDACTED**"
    assert before.data["attributes"]["note"] == "my-private-text"

    await save_settings(
        hass,
        settings_page,
        "redaction",
        {
            CONF_REDACT_LOCATION: False,
            CONF_EXTRA_REDACTED_TEXT: ["my-private-text"],
        },
    )
    after = await call_tool("get_entity", entity_id="sensor.a")
    assert after.data["attributes"]["latitude"] == 52.5
    assert after.data["attributes"]["note"] == "**REDACTED**"


async def test_redaction_refuses_text_that_would_remove_everything(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    settings_page: MockHAClientWebSocket,
) -> None:
    """Blank lines are dropped, and what is too short is pointed out."""
    refused = await save_settings(
        hass, settings_page, "redaction", {CONF_EXTRA_REDACTED_TEXT: ["x"]}
    )
    assert refused["errors"] == {CONF_EXTRA_REDACTED_TEXT: "withheld_text_too_short"}
    saved = await save_settings(
        hass, settings_page, "redaction", {CONF_EXTRA_REDACTED_TEXT: ["", " ", "ok"]}
    )
    assert saved["errors"] == {}
    assert init_integration.options[CONF_EXTRA_REDACTED_TEXT] == ["ok"]


async def test_changes_start_off_and_can_be_allowed(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    settings_page: MockHAClientWebSocket,
) -> None:
    """Saved settings take effect, without touching those of the other steps."""
    await save_settings(hass, settings_page, "scope", {CONF_ASSIST_EXPOSED_ONLY: True})
    assert init_integration.runtime_data.writes.settings.subjects == frozenset()
    settings = await read_settings(settings_page)
    assert select_options(settings, "writes", CONF_ALLOWED_SERVICES)[0] == "*"

    await save_settings(
        hass,
        settings_page,
        "writes",
        {
            CONF_WRITE_SUBJECTS: ["services"],
            CONF_WRITE_ALLOW_DELETE: True,
            CONF_ALLOWED_SERVICES: ["*", "homeassistant.restart"],
            CONF_PROTECTED_ENTITIES: ["light.kept"],
        },
    )
    assert init_integration.options[CONF_ASSIST_EXPOSED_ONLY] is True
    settings = init_integration.runtime_data.writes.settings
    assert settings.subjects == {"services"}
    assert settings.allow_delete is True
    assert settings.allowed_services == {"*", "homeassistant.restart"}
    assert settings.protected_entities == {"light.kept"}


@pytest.mark.parametrize(
    "entry",
    [
        "homeassistant",
        "hassio",
        "shell_command",
        "shell_command.run",
        "homeassistant.stop",
        "hassio.addon_stdin",
        "llm_admin_tools",
        " Python_Script ",
    ],
)
async def test_what_can_never_be_allowed_is_refused_when_saving(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    settings_page: MockHAClientWebSocket,
    entry: str,
) -> None:
    """The owner hears about it right away, instead of it silently not working."""
    result = await save_settings(
        hass, settings_page, "writes", {CONF_ALLOWED_SERVICES: [entry]}
    )
    assert result["errors"] == {CONF_ALLOWED_SERVICES: "service_not_possible"}
    assert CONF_ALLOWED_SERVICES not in init_integration.options
