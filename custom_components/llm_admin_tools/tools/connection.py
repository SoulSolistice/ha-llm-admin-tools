"""Renewing the connections of MCP clients, which a client can ask for itself."""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, override

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from ..actions.connections import async_renew_connections, mcp_server_count
from ..const import DOMAIN
from .base import READ_ONLY_ANNOTATIONS, BaseTool

# The answer goes out before the session it may travel on ends.
RENEW_DELAY_SECONDS = 2
# A client stuck in a loop would otherwise keep ending the sessions of all clients.
RENEW_COOLDOWN = timedelta(seconds=30)
_LAST_RENEW: HassKey[datetime] = HassKey(f"{DOMAIN}_last_renew")

_RENEWING = (
    "In a moment the MCP server reloads, which ends every session over SSE: such a "
    "client connects again and loads the current tools. A client on Streamable HTTP "
    "keeps no session there and is not affected: if your list of tools is still out "
    "of date, ask the user to reconnect the MCP server in your client."
)
_JUST_RENEWED = (
    "Connections were renewed less than {seconds} seconds ago, so not again yet. If "
    "your list of tools is still out of date, ask the user to reconnect the MCP "
    "server in your client."
)
_NO_SERVER = (
    "The MCP Server integration is not running, so there is no session to end. In an "
    "assistant of Home Assistant, start a new conversation to get the current tools."
)


class RenewConnectionTool(BaseTool):
    """End the sessions of MCP clients, so that they load the current tools."""

    name = "renew_connection"
    title = "Renew connection"
    description = (
        "End the sessions of clients connected to Home Assistant's MCP server over "
        "SSE, so that they connect again and load the current list of tools. Use it "
        "when your list looks out of date: when the tools_fingerprint of "
        "get_capabilities differs from when your client loaded the tools, or a tool "
        "answers that it is out of date. It changes nothing in Home Assistant, "
        "happens a moment after this answers, and at most every "
        f"{RENEW_COOLDOWN.seconds} seconds. A client on Streamable HTTP keeps no "
        "session to end: if your list is still out of date then, ask the user to "
        "reconnect the MCP server in the client."
    )
    parameters = probatio.Schema({})
    # It ends connections, of other clients too, but changes nothing that is read.
    annotations = READ_ONLY_ANNOTATIONS

    @override
    async def async_perform(
        self, hass: HomeAssistant, args: Mapping[str, Any], llm_context: llm.LLMContext
    ) -> Mapping[str, Any]:
        """Reload the MCP server shortly, if it runs, and say what that does."""
        if not mcp_server_count(hass):
            return {"renewing": False, "what_happens": _NO_SERVER}
        now = dt_util.utcnow()
        if (last := hass.data.get(_LAST_RENEW)) and now - last < RENEW_COOLDOWN:
            return {
                "renewing": False,
                "what_happens": _JUST_RENEWED.format(seconds=RENEW_COOLDOWN.seconds),
            }
        hass.data[_LAST_RENEW] = now

        async def _async_renew(_: datetime) -> None:
            await async_renew_connections(hass)

        async_call_later(hass, RENEW_DELAY_SECONDS, _async_renew)
        return {"renewing": True, "what_happens": _RENEWING}
