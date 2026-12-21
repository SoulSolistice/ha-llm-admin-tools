"""Fixtures for the LLM Admin Tools tests."""

from collections.abc import Awaitable, Callable, Generator
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_component,
)
from pytest_homeassistant_custom_component.typing import (
    MockHAClientWebSocket,
    WebSocketGenerator,
)

from custom_components.llm_admin_tools.const import DOMAIN
from custom_components.llm_admin_tools.policy.secret_values import SecretFile
from homeassistant.auth.models import User
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import llm
from homeassistant.setup import async_setup_component

SECRET_VALUE = "hunter2-the-secret"
# From 2026.11, Home Assistant refuses an API that requires an admin before it runs.
CORE_CHECKS_ADMIN = hasattr(llm, "async_get_authorized_api_instance")
HA_2026_11 = (MAJOR_VERSION, MINOR_VERSION) >= (2026, 11)
# What the setup of a config entry returns when it worked. From 2026.11 that is None,
# and True fails for an integration that is not custom; up to 2026.10 None fails.
SETUP_SUCCEEDED = None if HA_2026_11 else True

type CallTool = Callable[..., Awaitable[llm.ToolResult]]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    recorder_db_url: str,
    enable_custom_integrations: None,
) -> None:
    """Let Home Assistant load the integration from custom_components.

    The recorder fixtures must resolve before ``hass``, which the second one uses.
    """


@pytest.fixture(autouse=True)
def fail_on_deprecated_usage(caplog: pytest.LogCaptureFixture) -> Generator[None]:
    """Fail a test in which Home Assistant reports this integration's API use.

    For a custom integration these reports are only log lines, so nothing else
    would catch them. Home Assistant reports each one once per process.
    """
    yield
    reports = [
        record.getMessage()
        for record in caplog.get_records("call")
        if f"custom integration '{DOMAIN}'" in record.getMessage()
    ]
    assert not reports


@pytest.fixture
def mock_secret_values() -> Generator[None]:
    """Provide secret values without a secrets.yaml."""
    with patch(
        "custom_components.llm_admin_tools.async_load_secret_files",
        return_value=[SecretFile("secrets.yaml", True, frozenset({SECRET_VALUE}))],
    ):
        yield


@pytest.fixture
async def init_integration(
    hass: HomeAssistant, mock_secret_values: None
) -> MockConfigEntry:
    """Set up the integration."""
    entry = MockConfigEntry(domain=DOMAIN, title="LLM Admin Tools")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id), (
        entry.state,
        entry.reason,
    )
    await hass.async_block_till_done()
    return entry


async def apply_options(
    hass: HomeAssistant, entry: MockConfigEntry, **options: Any
) -> None:
    """Change the settings of a loaded entry, as saving the settings menu does."""
    hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def async_setup_logbook(hass: HomeAssistant) -> None:
    """Have the logbook, without the frontend that only shows it."""
    mock_component(hass, "frontend")
    assert await async_setup_component(hass, "logbook", {})
    await hass.async_block_till_done()


def make_llm_context(user_id: str | None) -> llm.LLMContext:
    """Return the context of an LLM request by a user."""
    return llm.LLMContext(
        platform="test",
        context=Context(user_id=user_id),
        language="en",
        assistant="conversation",
        device_id=None,
    )


@pytest.fixture
def admin_context(hass_admin_user: User) -> llm.LLMContext:
    """Return the context of a request by an administrator."""
    return make_llm_context(hass_admin_user.id)


@pytest.fixture
def call_tool(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    admin_context: llm.LLMContext,
) -> CallTool:
    """Return a function that calls a tool as an administrator."""

    async def _call(name: str, /, **args: Any) -> llm.ToolResult:
        instance = await llm.async_get_api(hass, DOMAIN, admin_context)
        return await instance.async_call_tool(
            llm.ToolInput(tool_name=name, tool_args=args)
        )

    return _call


@pytest.fixture
async def settings_page(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
) -> MockHAClientWebSocket:
    """Return the connection of an administrator, as the settings page has."""
    return await hass_ws_client(hass)


async def send_command(client: MockHAClientWebSocket, **message: Any) -> dict[str, Any]:
    """Send one command of the settings page and return the answer."""
    await client.send_json_auto_id(message)
    response: dict[str, Any] = await client.receive_json()
    return response


async def read_settings(client: MockHAClientWebSocket) -> dict[str, Any]:
    """Return the settings as the settings page gets them."""
    response = await send_command(client, type=f"{DOMAIN}/settings")
    assert response["success"], response
    result: dict[str, Any] = response["result"]
    return result


async def save_settings(
    hass: HomeAssistant, client: MockHAClientWebSocket, step: str, values: Any
) -> dict[str, Any]:
    """Save one step as the settings page does, and wait for the reload."""
    response = await send_command(
        client, type=f"{DOMAIN}/settings/save", step=step, values=values
    )
    assert response["success"], response
    await hass.async_block_till_done()
    result: dict[str, Any] = response["result"]
    return result


def settings_field(settings: dict[str, Any], step_id: str, name: str) -> dict[str, Any]:
    """Return one field of the settings, as the settings page gets it."""
    step = next(step for step in settings["steps"] if step["id"] == step_id)
    field: dict[str, Any] = next(
        field for field in step["fields"] if field["name"] == name
    )
    return field


def select_options(settings: dict[str, Any], step_id: str, name: str) -> list[Any]:
    """Return the choices a select field of the settings offers."""
    options: list[Any] = settings_field(settings, step_id, name)["selector"]["select"][
        "options"
    ]
    return options


@pytest.fixture
async def mcp_server_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Set up Home Assistant's MCP server, serving every LLM API to admins.

    It adds views, so it must come before a client of the web server in a test.
    """
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "llm", {})
    entry = MockConfigEntry(
        domain="mcp_server",
        data={
            "all_llm_apis": True,
            "llm_hass_api": [],
            "require_admin": True,
            "read_only": False,
        },
        minor_version=99,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id), (
        entry.state,
        entry.reason,
    )
    await hass.async_block_till_done()
    return entry
