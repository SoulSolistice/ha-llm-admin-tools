"""Tests for the menu behind Configure: the settings page, the sidebar and renewing."""

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.llm_admin_tools.const import CONF_SHOW_IN_SIDEBAR
from custom_components.llm_admin_tools.panel import PANEL_URL_PATH
from homeassistant.components.frontend import DATA_PANELS, Panel
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult, FlowResultType


def _panel(hass: HomeAssistant) -> Panel:
    panel: Panel = hass.data[DATA_PANELS][PANEL_URL_PATH]
    return panel


async def _choose(hass: HomeAssistant, entry: MockConfigEntry, step: str) -> FlowResult:
    """Open the menu and choose one of its steps."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def test_menu_offers_three_things(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """What clients can do is set on the settings page, not here."""
    result = await hass.config_entries.options.async_init(init_integration.entry_id)
    assert result["menu_options"] == ["panel", "sidebar", "renew"]


async def test_links_to_the_settings_page(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """A menu cannot open a page, so it says where the page is."""
    result = await _choose(hass, init_integration, "panel")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "open_panel"
    assert result["description_placeholders"] == {"url": f"/{PANEL_URL_PATH}/settings"}


async def test_sidebar_applies_at_once_and_keeps(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Hiding the page does not reload the tools, and lasts through a reload."""
    runtime = init_integration.runtime_data
    assert _panel(hass).show_in_sidebar is True
    form = await _choose(hass, init_integration, "sidebar")
    assert form["type"] is FlowResultType.FORM
    assert form["data_schema"]({}) == {CONF_SHOW_IN_SIDEBAR: True}

    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_SHOW_IN_SIDEBAR: False}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert init_integration.options == {CONF_SHOW_IN_SIDEBAR: False}
    assert init_integration.runtime_data is runtime
    assert _panel(hass).show_in_sidebar is False

    assert await hass.config_entries.async_reload(init_integration.entry_id)
    assert _panel(hass).show_in_sidebar is False
    form = await _choose(hass, init_integration, "sidebar")
    assert form["data_schema"]({}) == {CONF_SHOW_IN_SIDEBAR: False}
    await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_SHOW_IN_SIDEBAR: True}
    )
    assert _panel(hass).show_in_sidebar is True


async def test_renew_reloads_the_mcp_server(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mcp_server_entry: MockConfigEntry,
) -> None:
    """Which ends the sessions over SSE, after the owner confirms."""
    sessions = mcp_server_entry.runtime_data
    form = await _choose(hass, init_integration, "renew")
    assert form["type"] is FlowResultType.FORM
    assert mcp_server_entry.runtime_data is sessions

    result = await hass.config_entries.options.async_configure(form["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "renewed"
    assert mcp_server_entry.runtime_data is not sessions


async def test_renew_without_the_mcp_server(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """There is nothing to renew, which the owner is told."""
    form = await _choose(hass, init_integration, "renew")
    result = await hass.config_entries.options.async_configure(form["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_mcp_server"
