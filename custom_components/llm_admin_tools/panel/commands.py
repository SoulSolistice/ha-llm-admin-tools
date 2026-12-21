"""The commands of the settings page; only administrators can run them.

A change is checked by its step in settings_steps.py, and saving reloads the entry,
which applies it.
"""

import asyncio
from typing import Any, cast

import probatio

from homeassistant.components.websocket_api import async_register_command
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.const import ERR_NOT_FOUND
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import (
    area_registry as ar,
    config_validation as cv,
    label_registry as lr,
    translation,
)
from homeassistant.loader import async_get_integration
from homeassistant.util.hass_dict import HassKey

from ..actions.connections import async_renew_connections, mcp_server_count
from ..const import DOMAIN
from ..models import LlmAdminToolsConfigEntry, RuntimeData
from ..settings_steps import STEPS, STEPS_BY_ID

_TRANSLATION_PREFIX = f"component.{DOMAIN}."
# The texts of each step are those of options.step.<step>, as for a form of options.
_TRANSLATION_CATEGORIES = ("options", "selector")
# One save at a time, so two pages open at once cannot undo each other's change.
_SAVE_LOCK: HassKey[asyncio.Lock] = HassKey(f"{DOMAIN}_settings_save")


@callback
def async_register_commands(hass: HomeAssistant) -> None:
    """Register the commands of the settings page."""
    async_register_command(hass, ws_settings)
    async_register_command(hass, ws_save_settings)
    async_register_command(hass, ws_audit_log)
    async_register_command(hass, ws_renew)


def _entry(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> LlmAdminToolsConfigEntry | None:
    """Return the entry, which is the only one; answer if there is none."""
    if entries := hass.config_entries.async_entries(DOMAIN):
        entry: LlmAdminToolsConfigEntry = entries[0]
        return entry
    connection.send_error(msg["id"], ERR_NOT_FOUND, "LLM Admin Tools is not set up")
    return None


async def _async_settings(
    hass: HomeAssistant, entry: LlmAdminToolsConfigEntry
) -> dict[str, Any]:
    """Return each step with its fields as a form gets them, and what they hold now."""
    steps = []
    for step_class in STEPS:
        step = step_class(hass, entry.options)
        shown = step.suggested()
        fields = cast(
            list[dict[str, Any]],
            probatio.to_field_list(
                probatio.Schema(await step.async_schema()),
                custom_serializer=cv.custom_serializer,
            ),
        )
        steps.append(
            {
                "id": step.step_id,
                "fields": [
                    {**field, "value": shown.get(field["name"], field.get("default"))}
                    for field in fields
                ],
            }
        )
    return {
        "entry_id": entry.entry_id,
        "state": entry.state.value,
        "steps": steps,
        "areas": [
            {"value": area.id, "label": area.name}
            for area in ar.async_get(hass).async_list_areas()
        ],
        "labels": [
            {"value": label.label_id, "label": label.name}
            for label in lr.async_get(hass).async_list_labels()
        ],
        "mcp_servers": mcp_server_count(hass),
    }


@require_admin
@websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/settings",
        probatio.Optional("language"): str,
    }
)
@async_response
async def ws_settings(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send the settings, with the texts to show them by."""
    if (entry := _entry(hass, connection, msg)) is None:
        return
    language = msg.get("language") or hass.config.language
    texts: dict[str, str] = {}
    for category in _TRANSLATION_CATEGORIES:
        texts |= await translation.async_get_translations(
            hass, language, category, [DOMAIN]
        )
    connection.send_result(
        msg["id"],
        {
            **await _async_settings(hass, entry),
            "version": str((await async_get_integration(hass, DOMAIN)).version),
            "texts": {
                key.removeprefix(_TRANSLATION_PREFIX): text
                for key, text in texts.items()
            },
        },
    )


@require_admin
@websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/settings/save",
        probatio.Required("step"): probatio.In(list(STEPS_BY_ID)),
        probatio.Required("values"): dict,
    }
)
@async_response
async def ws_save_settings(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Save the fields of one step, or say what is wrong with them.

    The values are all those of the step, as its form would send them.
    """
    if (entry := _entry(hass, connection, msg)) is None:
        return
    async with hass.data.setdefault(_SAVE_LOCK, asyncio.Lock()):
        step = STEPS_BY_ID[msg["step"]](hass, entry.options)
        try:
            user_input = probatio.Schema(await step.async_schema())(msg["values"])
        except probatio.MultipleInvalid as err:
            connection.send_result(
                msg["id"],
                {
                    "errors": {
                        str(error.path[0]) if error.path else "base": "invalid_value"
                        for error in err.errors
                    },
                    "placeholders": {},
                },
            )
            return
        result = await step.async_check(user_input)
        if result.options is None:
            connection.send_result(
                msg["id"],
                {"errors": result.errors, "placeholders": result.placeholders},
            )
            return
        if hass.config_entries.async_update_entry(entry, options=result.options):
            await hass.config_entries.async_reload(entry.entry_id)
    connection.send_result(
        msg["id"],
        {"errors": {}, "placeholders": {}, **await _async_settings(hass, entry)},
    )


def _entry_of(record: dict[str, Any], changes: list[dict[str, Any]]) -> dict[str, Any]:
    """Return a call, or a change on its own, as the audit log shows it."""
    return {
        "timestamp": record["timestamp"],
        "tool": record["tool"],
        "success": record["success"],
        "reason": record.get("reason"),
        "user_id": record.get("user_id"),
        "changes": [
            {"summary": change["summary"], "success": change["success"]}
            for change in changes
        ],
    }


async def _async_audit_log(
    hass: HomeAssistant, runtime: RuntimeData
) -> list[dict[str, Any]]:
    """Return every call recorded, with the changes it made and who made it.

    A change stands on its own when its call is no longer recorded, or was recorded
    before calls and changes were linked.
    """
    changes: dict[str | None, list[dict[str, Any]]] = {}
    for change in runtime.journal.records():
        changes.setdefault(change.get("call_id"), []).append(change)
    entries = [
        _entry_of(call, changes.pop(call["call_id"], []) if call["call_id"] else [])
        for call in runtime.audit.records()
    ]
    entries.extend(
        _entry_of(change, [change]) for alone in changes.values() for change in alone
    )
    names: dict[str, str | None] = {}
    for entry in entries:
        if (user_id := entry.pop("user_id")) and user_id not in names:
            user = await hass.auth.async_get_user(user_id)
            names[user_id] = user.name if user else None
        entry["user"] = names.get(user_id) if user_id else None
    return sorted(entries, key=lambda entry: entry["timestamp"], reverse=True)


@require_admin
@websocket_command({probatio.Required("type"): f"{DOMAIN}/audit_log"})
@async_response
async def ws_audit_log(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send every call clients made, with what it changed, newest first.

    It holds text from clients, which the page only ever shows as text.
    """
    if (entry := _entry(hass, connection, msg)) is None:
        return
    if entry.state is not ConfigEntryState.LOADED:
        connection.send_result(msg["id"], {"loaded": False, "entries": []})
        return
    connection.send_result(
        msg["id"],
        {"loaded": True, "entries": await _async_audit_log(hass, entry.runtime_data)},
    )


@require_admin
@websocket_command({probatio.Required("type"): f"{DOMAIN}/renew"})
@async_response
async def ws_renew(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """End the sessions of MCP clients; say how many MCP servers were reloaded."""
    connection.send_result(msg["id"], {"renewed": await async_renew_connections(hass)})
