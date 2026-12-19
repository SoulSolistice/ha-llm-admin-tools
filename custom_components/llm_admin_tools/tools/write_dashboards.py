"""Tool that changes dashboards."""

from collections.abc import Mapping
from typing import Any, override

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm

from ..const import DEFAULT_DASHBOARD, PANEL_SETTINGS
from ..core_commands import async_run_command
from ..errors import invalid_input
from ..policy.definition_guard import check_dashboard
from ..policy.patching import CONFIG_PATCH, apply_patch
from ..policy.redaction import REDACTED
from ..policy.withheld import restore_withheld
from ..queries.references import PANEL_SETTINGS_COMMAND
from .params import TEXT
from .write_base import WRITE_PARAMS, WritePlan, WriteTool, change_summary

_CONFIG_OPERATIONS = {
    "save_config": "lovelace/config/save",
    "patch_config": "lovelace/config/save",
    "delete_config": "lovelace/config/delete",
}
_DASHBOARD_OPERATIONS = {
    "create": "lovelace/dashboards/create",
    "update": "lovelace/dashboards/update",
    "delete": "lovelace/dashboards/delete",
}


class WriteDashboardTool(WriteTool):
    """Change dashboards and what is on them."""

    name = "write_dashboard"
    title = "Write a dashboard"
    description = (
        "save_config replaces all that is on a dashboard, patch_config changes only "
        "the values at the paths in changes, delete_config empties it. "
        "create, update and delete act on the dashboard itself: for create, fields are "
        "url_path, title, and optionally icon, show_in_sidebar and require_admin. "
        "Dashboard resources cannot be changed, and neither can YAML dashboards. A "
        "dashboard cannot link to anything outside Home Assistant, buttons can only "
        "call what call_service can, and it cannot hold templates unless "
        "get_capabilities says writes.templates_allowed, or anything of a type that "
        "starts with custom: unless it says writes.custom_cards_allowed. "
        f"save_config and delete_config also take {', '.join(PANEL_SETTINGS)} as "
        "url_path, for the settings of that panel, as get_dashboard returns them: "
        "home holds the favorites of the Overview page."
    )
    subjects = ("dashboards",)
    parameters = probatio.Schema(
        {
            probatio.Required("operation", description="What to do."): probatio.In(
                (*_CONFIG_OPERATIONS, *_DASHBOARD_OPERATIONS)
            ),
            probatio.Optional(
                "url_path",
                description=(
                    "For save_config and delete_config, from list_dashboards. "
                    f"{DEFAULT_DASHBOARD} stands for the default dashboard, "
                    f"{', '.join(PANEL_SETTINGS)} for the settings of that panel."
                ),
            ): TEXT,
            probatio.Optional(
                "dashboard_id",
                description="The id from list_dashboards, for update and delete.",
            ): TEXT,
            probatio.Optional("config", description="For save_config."): dict,
            probatio.Optional("changes", description="For patch_config."): CONFIG_PATCH,
            probatio.Optional("fields", description="For create and update."): dict,
            **WRITE_PARAMS,
        }
    )

    async def _async_current_config(
        self, hass: HomeAssistant, user_id: str | None, url_path: str | None
    ) -> Any:
        """Return what is on a dashboard, if anything has been saved yet."""
        try:
            return await async_run_command(
                hass, user_id, "lovelace/config", {"url_path": url_path}
            )
        except HomeAssistantError:
            return None

    def _patched(
        self, current: Any, changes: list[dict[str, Any]] | None
    ) -> dict[str, Any]:
        """Return what is saved with the changes made, for patch_config."""
        if changes is None:
            raise invalid_input("patch_changes_required")
        if not isinstance(current, dict):
            raise invalid_input("patch_nothing_saved")
        patched: dict[str, Any] = apply_patch(current, changes, self._runtime.redactor)
        return patched

    async def _async_dashboards(
        self, hass: HomeAssistant, user_id: str | None
    ) -> list[dict[str, Any]]:
        """Return the dashboards that can be changed; the default is not among them."""
        dashboards: list[dict[str, Any]] = await async_run_command(
            hass, user_id, "lovelace/dashboards/list"
        )
        return dashboards

    async def _async_plan_panel(
        self,
        hass: HomeAssistant,
        llm_context: llm.LLMContext,
        key: str,
        args: Mapping[str, Any],
    ) -> WritePlan:
        """Replace, patch or clear the settings of a panel, which the frontend keeps."""
        operation: str = args["operation"]
        config: dict[str, Any] | None = args.get("config")
        changes: list[dict[str, Any]] | None = args.get("changes")
        user_id = llm_context.context.user_id if llm_context.context else None
        current = await async_run_command(
            hass, user_id, PANEL_SETTINGS_COMMAND, {"key": key}
        )
        if operation == "patch_config":
            config = self._patched(current["value"], changes)
        if operation != "delete_config":
            if config is None:
                raise invalid_input("dashboard_config_required")
            check_dashboard(self.writes, config)
        return WritePlan(
            summary=f"{operation} of the settings of panel {key}",
            before=current["value"],
            after=config,
            apply=self.core_command(
                hass,
                llm_context,
                "frontend/set_system_data",
                {"key": key, "value": config},
            ),
        )

    @override
    async def async_keep_withheld(
        self, hass: HomeAssistant, args: Mapping[str, Any], llm_context: llm.LLMContext
    ) -> tuple[Mapping[str, Any], int]:
        """Keep withheld values where the saved dashboard or panel has them."""
        if args["operation"] != "save_config" or "config" not in args:
            raise invalid_input("redacted_value", marker=REDACTED)
        user_id = llm_context.context.user_id if llm_context.context else None
        stated_path: str = args.get("url_path", DEFAULT_DASHBOARD)
        if stated_path in PANEL_SETTINGS:
            current = (
                await async_run_command(
                    hass, user_id, PANEL_SETTINGS_COMMAND, {"key": stated_path}
                )
            )["value"]
        else:
            current = await self._async_current_config(
                hass,
                user_id,
                None if stated_path == DEFAULT_DASHBOARD else stated_path,
            )
        config, kept = restore_withheld(args["config"], current, self._runtime.redactor)
        return {**args, "config": config}, kept

    @override
    async def async_plan(
        self, hass: HomeAssistant, args: Mapping[str, Any], llm_context: llm.LLMContext
    ) -> WritePlan:
        """Check that the request says what it needs to, about what exists."""
        operation: str = args["operation"]
        user_id = llm_context.context.user_id if llm_context.context else None
        if operation in _CONFIG_OPERATIONS:
            # Leaving this out would replace the default one, so that has to be stated.
            if "url_path" not in args:
                raise invalid_input("dashboard_path_required", marker=DEFAULT_DASHBOARD)
            stated_path: str = args["url_path"]
            if stated_path in PANEL_SETTINGS:
                return await self._async_plan_panel(
                    hass, llm_context, stated_path, args
                )
            url_path = None if stated_path == DEFAULT_DASHBOARD else stated_path
            fields: dict[str, Any] = {"url_path": url_path}
            before = await self._async_current_config(hass, user_id, url_path)
            config = args.get("config")
            if operation == "patch_config":
                config = self._patched(before, args.get("changes"))
            if operation != "delete_config":
                if config is None:
                    raise invalid_input("dashboard_config_required")
                check_dashboard(self.writes, config)
                fields["config"] = config
            apply = self.core_command(
                hass, llm_context, _CONFIG_OPERATIONS[operation], fields
            )
            if url_path is not None and not any(
                dashboard["url_path"] == url_path
                for dashboard in await self._async_dashboards(hass, user_id)
            ):
                raise invalid_input("dashboard_not_found", dashboard=url_path)
            return WritePlan(
                summary=f"{operation} of dashboard {url_path or DEFAULT_DASHBOARD}",
                before=before,
                after=config,
                apply=apply,
            )
        fields = dict(args.get("fields", {}))
        summary = change_summary(f"{operation} dashboard", fields)
        before = None
        if operation != "create":
            if "dashboard_id" not in args:
                raise invalid_input("registry_item_id_required")
            dashboard_id: str = args["dashboard_id"]
            summary = change_summary(f"{operation} dashboard {dashboard_id}", fields)
            fields["dashboard_id"] = dashboard_id
            before = next(
                (
                    dashboard
                    for dashboard in await self._async_dashboards(hass, user_id)
                    if dashboard["id"] == dashboard_id
                ),
                None,
            )
            if before is None:
                raise invalid_input("dashboard_not_found", dashboard=dashboard_id)
        return WritePlan(
            summary=summary,
            before=before,
            apply=self.core_command(
                hass, llm_context, _DASHBOARD_OPERATIONS[operation], fields
            ),
        )
