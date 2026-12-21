"""Tests for the tool with which a client asks for its connection to be renewed."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.llm_admin_tools.tools.connection import (
    RENEW_COOLDOWN,
    RENEW_DELAY_SECONDS,
)
from homeassistant.core import HomeAssistant

from .conftest import CallTool


async def test_nothing_to_renew_without_the_mcp_server(call_tool: CallTool) -> None:
    """The client is told how else to get the current tools."""
    result = (await call_tool("renew_connection")).data
    assert result["renewing"] is False
    assert "new conversation" in result["what_happens"]


async def test_renews_after_answering_and_not_too_often(
    hass: HomeAssistant,
    call_tool: CallTool,
    mcp_server_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The answer goes out first; a client in a loop cannot keep renewing."""
    sessions = mcp_server_entry.runtime_data
    result = (await call_tool("renew_connection")).data
    assert result["renewing"] is True
    assert "Streamable HTTP" in result["what_happens"]
    assert mcp_server_entry.runtime_data is sessions

    freezer.tick(timedelta(seconds=RENEW_DELAY_SECONDS + 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    renewed = mcp_server_entry.runtime_data
    assert renewed is not sessions

    again = (await call_tool("renew_connection")).data
    assert again["renewing"] is False
    assert "seconds ago" in again["what_happens"]

    freezer.tick(RENEW_COOLDOWN)
    assert (await call_tool("renew_connection")).data["renewing"] is True
    freezer.tick(timedelta(seconds=RENEW_DELAY_SECONDS + 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert mcp_server_entry.runtime_data is not renewed
