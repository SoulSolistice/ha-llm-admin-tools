"""The menu behind Configure: the settings page, the sidebar, and renewing connections.

What clients can see and do is set on the settings page, not here.
"""

from typing import Any

import probatio

from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.helpers.selector import BooleanSelector

from .actions.connections import async_renew_connections
from .const import CONF_SHOW_IN_SIDEBAR
from .panel import PANEL_URL_PATH, async_show_panel, show_in_sidebar


class LlmAdminToolsOptionsFlow(OptionsFlow):
    """Lead to the settings page; nothing here changes what clients can do."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the three things that are here."""
        return self.async_show_menu(
            step_id="init", menu_options=["panel", "sidebar", "renew"]
        )

    async def async_step_panel(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Link to the settings page, which a menu cannot open by itself."""
        return self.async_abort(
            reason="open_panel",
            description_placeholders={"url": f"/{PANEL_URL_PATH}/settings"},
        )

    async def async_step_sidebar(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose whether the page is in the sidebar; it applies without a reload."""
        if user_input is not None:
            async_show_panel(self.hass, user_input[CONF_SHOW_IN_SIDEBAR])
            return self.async_create_entry(
                data={**self.config_entry.options, **user_input}
            )
        return self.async_show_form(
            step_id="sidebar",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_SHOW_IN_SIDEBAR,
                        default=show_in_sidebar(self.config_entry.options),
                    ): BooleanSelector()
                }
            ),
        )

    async def async_step_renew(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """End the sessions of MCP clients, once the owner confirms."""
        if user_input is None:
            return self.async_show_form(
                step_id="renew", data_schema=probatio.Schema({})
            )
        if await async_renew_connections(self.hass):
            return self.async_abort(reason="renewed")
        return self.async_abort(reason="no_mcp_server")
