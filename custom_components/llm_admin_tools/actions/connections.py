"""Ending the sessions of MCP clients, so that they connect again.

Home Assistant's MCP server keeps a session only for a client on SSE, and sends no
notice when the tools change. Reloading its entry ends those sessions: such a client
connects again and lists the tools anew. A client on Streamable HTTP keeps no session
there, so nothing ends for it, and it lists the tools again once it reconnects itself.
"""

from homeassistant.core import HomeAssistant

from ..const import MCP_SERVER_DOMAIN


def mcp_server_count(hass: HomeAssistant) -> int:
    """Return how many entries of the MCP server are serving now."""
    return len(hass.config_entries.async_loaded_entries(MCP_SERVER_DOMAIN))


async def async_renew_connections(hass: HomeAssistant) -> int:
    """Reload each entry of the MCP server that serves; return how many there were."""
    entries = hass.config_entries.async_loaded_entries(MCP_SERVER_DOMAIN)
    for entry in entries:
        await hass.config_entries.async_reload(entry.entry_id)
    return len(entries)
