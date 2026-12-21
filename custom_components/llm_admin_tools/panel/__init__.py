"""The settings page, for administrators only.

It works whether or not the entry is loaded, so settings that keep it from loading can
be changed there. The owner chooses whether it shows in the sidebar; Configure on the
integration's card always leads to it.
"""

from collections.abc import Mapping
import hashlib
from pathlib import Path
from typing import Any

from homeassistant.components import frontend
from homeassistant.components.http.server import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.util.hass_dict import HassKey

from ..const import CONF_SHOW_IN_SIDEBAR, DOMAIN, LLM_API_NAME
from .commands import async_register_commands

PANEL_URL_PATH = "llm-admin-tools"
PANEL_ELEMENT = "llm-admin-tools-panel"
PANEL_ICON = "mdi:shield-key-outline"
PANEL_FILE = Path(__file__).parent / f"{PANEL_ELEMENT}.js"
PANEL_FILE_URL = f"/{DOMAIN}/{PANEL_ELEMENT}.js"
DEFAULT_SHOW_IN_SIDEBAR = True
_MODULE_URL: HassKey[str] = HassKey(f"{DOMAIN}_panel_module_url")


def show_in_sidebar(options: Mapping[str, Any]) -> bool:
    """Return whether the owner wants the page in the sidebar."""
    return bool(options.get(CONF_SHOW_IN_SIDEBAR, DEFAULT_SHOW_IN_SIDEBAR))


async def async_setup_panel(hass: HomeAssistant) -> None:
    """Serve the page and its commands; once, when the integration is set up."""
    async_register_commands(hass)
    content = await hass.async_add_executor_job(PANEL_FILE.read_bytes)
    # The address changes with the file, so a browser never keeps an old page.
    hass.data[_MODULE_URL] = (
        f"{PANEL_FILE_URL}?v={hashlib.sha256(content).hexdigest()[:12]}"
    )
    # Without the web server there is no page to serve, such as in some tests.
    if "http" in hass.config.components:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(PANEL_FILE_URL, str(PANEL_FILE), cache_headers=True)]
        )


@callback
def async_show_panel(hass: HomeAssistant, in_sidebar: bool) -> None:
    """Add the page, or change whether it shows in the sidebar.

    It stays while the entry reloads, as it does on each change of the settings: the
    page would otherwise go away under the owner who made the change.
    """
    panel = hass.data.get(frontend.DATA_PANELS, {}).get(PANEL_URL_PATH)
    if panel is not None and panel.show_in_sidebar == in_sidebar:
        return
    # What the custom panel integration registers, which cannot leave the sidebar.
    frontend.async_register_built_in_panel(
        hass,
        component_name="custom",
        sidebar_title=LLM_API_NAME,
        sidebar_icon=PANEL_ICON,
        frontend_url_path=PANEL_URL_PATH,
        config={
            "_panel_custom": {
                "name": PANEL_ELEMENT,
                "module_url": hass.data[_MODULE_URL],
                "embed_iframe": False,
                "trust_external": False,
            }
        },
        require_admin=True,
        update=panel is not None,
        show_in_sidebar=in_sidebar,
    )


@callback
def async_hide_panel(hass: HomeAssistant) -> None:
    """Take the page away, for when the entry is disabled or removed."""
    frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
