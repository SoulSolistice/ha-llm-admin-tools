"""Tool that points whatever names old entity IDs at new ones, in one go.

Each place is changed through the tool that changes such a thing, with all of that
tool's checks, so this can do nothing those tools would refuse. A place the client may
not change is listed, with why, and left as it is.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import re
from typing import Any, override

import probatio

from homeassistant.core import HomeAssistant, valid_entity_id
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, llm
from homeassistant.helpers.template import is_template_string

from ..const import YAML_FILES_SUBJECT
from ..errors import invalid_input
from ..policy.limits import (
    MAX_EXTENDED_RESULT_CHARACTERS,
    MAX_REPLACED_PLACES,
    MAX_REPLACEMENTS,
)
from ..policy.yaml_paths import resolve_yaml_path
from ..queries.mentions import texts_in
from ..queries.outside import outside_consumers
from ..queries.references import async_read_sources, find_uses
from .references import readable_sources
from .write_base import WRITE_PARAMS, WritePlan, WriteTool
from .write_computed_helpers import async_finish_flow
from .write_dashboards import WriteDashboardTool
from .write_definitions import WriteDefinitionTool
from .write_helpers import WriteHelperTool
from .yaml_files import WriteYamlFileTool

_DEFINITION_KINDS = ("automation", "script", "scene")
_NOT_EDITABLE = (
    "It is not one the UI can edit. If a YAML file you may edit defines it, that file "
    "is among the places."
)
_ONLY_IN_SETUP = (
    "It names the entity only in what it was set up with, which only setting it up "
    "again changes."
)
_NO_TIME_LEFT = "Not changed: the limit of changes per minute was reached. Call again."
_HOW = (
    "Each place is changed as the tool for it would change it, with the same checks. "
    "A place names an old ID by its whole ID, also in a template or a comment of a "
    "YAML file. Run it again for what remains, until find_references finds no old ID."
)


@dataclass(slots=True, frozen=True)
class _Place:
    """One place that names an old ID, and how it would change."""

    kind: str
    place_id: str
    uses: list[str]
    plan: WritePlan | None = None
    before: Any = None
    after: Any = None
    refused: str | None = None

    def report(self, describe: Callable[[Any, Any], dict[str, Any]]) -> dict[str, Any]:
        """Return what would happen to this place, described as a client may see it."""
        row: dict[str, Any] = {
            "kind": self.kind,
            "id": self.place_id,
            "uses": self.uses,
        }
        if self.refused is not None:
            return {**row, "not_changed": self.refused}
        return {**row, **describe(self.before, self.after)}


class _Replacer:
    """Replace whole entity IDs, in text and in each key and value of a config."""

    def __init__(self, replacements: Mapping[str, str]) -> None:
        """Initialize with the old IDs and the new ones."""
        self._replacements = replacements
        # Longest first, so that sensor.one_more is not taken for sensor.one.
        olds = sorted(replacements, key=len, reverse=True)
        self._pattern = re.compile(
            r"(?<!\w)(" + "|".join(map(re.escape, olds)) + r")(?!\w)"
        )

    def text(self, text: str) -> str:
        """Return text with each old ID replaced."""
        return self._pattern.sub(lambda match: self._replacements[match[1]], text)

    def config(self, value: Any) -> Any:
        """Return a configuration with each old ID replaced, in keys too."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, Mapping):
            return {self.config(key): self.config(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.config(item) for item in value]
        return value


class ReplaceReferencesTool(WriteTool):
    """Replace old entity IDs with new ones wherever they are named."""

    name = "replace_references"
    title = "Replace entity IDs where they are used"
    description = (
        "After entity IDs changed, as recreate_entity_ids changes them, point what "
        "names the old IDs at the new ones: automations, scripts and scenes the UI can "
        "edit, dashboards, panel settings, the Energy dashboard, helpers set up in the "
        "UI, people, and the YAML files you may edit. replacements maps each old ID to "
        "its new one, of the same domain; the new one must exist. Each place changes "
        "as write_definition, write_dashboard, write_helper or write_yaml_file would "
        "change it, with their checks, and a place you may not change is listed with "
        "why. dry_run shows what changes in each place."
    )
    subjects = (
        "automations",
        "scripts",
        "scenes",
        "dashboards",
        "helpers",
        "persons",
        YAML_FILES_SUBJECT,
    )
    max_result_characters = MAX_EXTENDED_RESULT_CHARACTERS
    parameters = probatio.Schema(
        {
            probatio.Required(
                "replacements",
                description="Each old entity ID, with the entity ID it is now.",
                # A mapping of text to text, so that clients are told it is an object.
            ): probatio.All({str: str}, probatio.Length(min=1, max=MAX_REPLACEMENTS)),
            **WRITE_PARAMS,
        }
    )

    @override
    def subject_of(self, args: Mapping[str, Any]) -> str:
        """Return a subject the owner enabled; each place checks its own."""
        return next(
            (
                subject
                for subject in self.subjects
                if self.writes.subject_enabled(subject)
            ),
            self.subjects[0],
        )

    def _replacements(self, stated: Mapping[str, str]) -> dict[str, str]:
        """Return the replacements, each one checked."""
        replacements = {}
        for raw_old, raw_new in stated.items():
            old = raw_old.strip().lower()
            new = raw_new.strip().lower()
            if (
                not valid_entity_id(old)
                or not valid_entity_id(new)
                or old == new
                or old.partition(".")[0] != new.partition(".")[0]
            ):
                raise invalid_input("replacement_invalid", old=old, new=new)
            if self.writes.entity_exists(old):
                self.writes.require_visible_entity(old)
            if not self.writes.entity_exists(new):
                raise invalid_input("entity_not_found", entity_id=new)
            self.writes.require_visible_entity(new)
            replacements[old] = new
        return replacements

    async def _async_sub_plan(
        self,
        hass: HomeAssistant,
        tool: WriteTool,
        args: dict[str, Any],
        llm_context: llm.LLMContext,
    ) -> WritePlan:
        """Return how another tool would make a change, with all its checks."""
        tool.writes.require_subject(tool.subject_of(args))
        return await tool.async_plan(hass, args, llm_context)

    async def _async_definition(
        self,
        hass: HomeAssistant,
        place: _Place,
        replacer: _Replacer,
        common: dict[str, Any],
        llm_context: llm.LLMContext,
    ) -> _Place:
        """Plan the change of an automation, script or scene the UI can edit."""
        entry = er.async_get(hass).async_get(place.place_id)
        editor = self._runtime.definitions
        stored = (
            await editor.async_get(place.kind, entry.unique_id)
            if entry is not None
            else None
        )
        if entry is None or stored is None:
            return _Place(place.kind, place.place_id, place.uses, refused=_NOT_EDITABLE)
        after = replacer.config(stored)
        plan = await self._async_sub_plan(
            hass,
            WriteDefinitionTool(self._runtime),
            {
                **common,
                "kind": place.kind,
                "operation": "update",
                "id": entry.unique_id,
                "config": after,
            },
            llm_context,
        )
        return _Place(place.kind, place.place_id, place.uses, plan, stored, after)

    async def _async_dashboard(
        self,
        hass: HomeAssistant,
        place: _Place,
        *,
        before: Any,
        replacer: _Replacer,
        common: dict[str, Any],
        llm_context: llm.LLMContext,
    ) -> _Place:
        """Plan the change of a dashboard, or of the settings of a panel."""
        after = replacer.config(before)
        plan = await self._async_sub_plan(
            hass,
            WriteDashboardTool(self._runtime),
            {
                **common,
                "operation": "save_config",
                "url_path": place.place_id,
                "config": after,
            },
            llm_context,
        )
        return _Place(place.kind, place.place_id, place.uses, plan, before, after)

    def _energy(
        self,
        hass: HomeAssistant,
        place: _Place,
        before: Any,
        replacer: _Replacer,
        llm_context: llm.LLMContext,
    ) -> _Place:
        """Plan the change of the settings of the Energy dashboard."""
        self.writes.require_subject("dashboards")
        after = replacer.config(dict(before))
        plan = WritePlan(
            summary="update the Energy dashboard",
            before=before,
            apply=self.core_command(hass, llm_context, "energy/save_prefs", after),
        )
        return _Place(place.kind, place.place_id, place.uses, plan, before, after)

    def _helper(
        self, hass: HomeAssistant, place: _Place, replacer: _Replacer
    ) -> _Place:
        """Plan the change of a helper set up in the UI, through its own form."""
        self.writes.require_subject("helpers")
        entry = self.writes.require_config_entry(place.place_id)
        self.writes.require_config_entry_members_writable(entry.entry_id)
        before = dict(entry.options)
        after = replacer.config(before)
        if after == before:
            return _Place(
                place.kind, place.place_id, place.uses, refused=_ONLY_IN_SETUP
            )
        if any(map(is_template_string, texts_in(after))):
            self.writes.require_templates()

        async def async_update() -> None:
            manager = hass.config_entries.options
            result = await manager.async_init(entry.entry_id)
            await async_finish_flow(manager, result, after)

        plan = WritePlan(
            summary=f"update {entry.domain} entry {entry.entry_id}",
            before=before,
            apply=async_update,
        )
        return _Place(place.kind, place.place_id, place.uses, plan, before, after)

    async def _async_person(
        self,
        hass: HomeAssistant,
        place: _Place,
        *,
        before: Any,
        replacer: _Replacer,
        common: dict[str, Any],
        llm_context: llm.LLMContext,
    ) -> _Place:
        """Plan the change of the trackers of a person."""
        # Those the client cannot see stay as they are, as write_helper keeps them,
        # and are left out of what it is shown.
        visible = [
            tracker
            for tracker in before["device_trackers"]
            if self.exposure.entity_allowed(tracker)
        ]
        trackers = [replacer.text(tracker) for tracker in visible]
        plan = await self._async_sub_plan(
            hass,
            WriteHelperTool(self._runtime),
            {
                **common,
                "kind": "person",
                "operation": "update",
                "item_id": before["id"],
                "fields": {"device_trackers": trackers},
            },
            llm_context,
        )
        return _Place(
            place.kind,
            place.place_id,
            place.uses,
            plan,
            {**before, "device_trackers": visible},
            {**before, "device_trackers": trackers},
        )

    async def _async_yaml_file(
        self,
        hass: HomeAssistant,
        place: _Place,
        replacer: _Replacer,
        common: dict[str, Any],
        llm_context: llm.LLMContext,
    ) -> _Place:
        """Plan the change of a YAML file, comments and all."""
        full = resolve_yaml_path(
            hass.config.config_dir, self.writes.settings.yaml_paths, place.place_id
        )
        before = await self._runtime.yaml_files.async_read(full) or ""
        after = replacer.text(before)
        plan = await self._async_sub_plan(
            hass,
            WriteYamlFileTool(self._runtime),
            {
                **common,
                "path": place.place_id,
                "operation": "update",
                "content": after,
            },
            llm_context,
        )
        return _Place(place.kind, place.place_id, place.uses, plan, before, after)

    async def _async_plan_place(
        self,
        hass: HomeAssistant,
        place: _Place,
        *,
        config: Any,
        replacer: _Replacer,
        common: dict[str, Any],
        llm_context: llm.LLMContext,
    ) -> _Place:
        """Plan the change of one place, or say why it cannot change."""
        try:
            if place.kind in _DEFINITION_KINDS:
                return await self._async_definition(
                    hass, place, replacer, common, llm_context
                )
            if place.kind in ("dashboard", "panel"):
                return await self._async_dashboard(
                    hass,
                    place,
                    before=config,
                    replacer=replacer,
                    common=common,
                    llm_context=llm_context,
                )
            if place.kind == "energy":
                return self._energy(hass, place, config, replacer, llm_context)
            if place.kind == "helper":
                return self._helper(hass, place, replacer)
            if place.kind == "person":
                return await self._async_person(
                    hass,
                    place,
                    before=config,
                    replacer=replacer,
                    common=common,
                    llm_context=llm_context,
                )
            return await self._async_yaml_file(
                hass, place, replacer, common, llm_context
            )
        except HomeAssistantError as err:
            return _Place(place.kind, place.place_id, place.uses, refused=str(err))

    @override
    async def async_plan(
        self, hass: HomeAssistant, args: Mapping[str, Any], llm_context: llm.LLMContext
    ) -> WritePlan:
        """Find each place that names an old ID, and plan its change."""
        replacements = self._replacements(args["replacements"])
        replacer = _Replacer(replacements)
        user_id = llm_context.context.user_id if llm_context.context else None
        sources = await async_read_sources(
            hass, self.exposure, user_id, **readable_sources(self._runtime)
        )
        rows = await hass.async_add_executor_job(
            find_uses, sources, {old: old for old in replacements}
        )
        configs = {(kind, place_id): config for kind, place_id, config in sources.items}
        common = {"reason": args["reason"], "dry_run": args["dry_run"]}
        places = [
            await self._async_plan_place(
                hass,
                _Place(row["kind"], row["id"], row["uses"]),
                config=configs[row["kind"], row["id"]],
                replacer=replacer,
                common=common,
                llm_context=llm_context,
            )
            for row in rows[:MAX_REPLACED_PLACES]
        ]
        planned = [(place, place.plan) for place in places if place.plan is not None]
        remaining = len(rows) - len(places)

        async def async_affects() -> dict[str, Any]:
            return {
                "places": [place.report(self.describe_changes) for place in places],
                **({"places_left_for_later": remaining} if remaining else {}),
                **({"not_checked": sources.not_checked} if sources.not_checked else {}),
                **(
                    {"outside_home_assistant": outside}
                    if (outside := outside_consumers(hass))
                    else {}
                ),
                "how": _HOW,
            }

        async def async_apply() -> dict[str, Any]:
            return await self._async_apply(planned)

        return WritePlan(
            summary=(
                f"replace {len(replacements)} entity IDs in {len(planned)} places"
            ),
            apply=async_apply,
            affects=async_affects,
            warnings=() if planned else ("Nothing that may be changed names them.",),
        )

    async def _async_apply(
        self, planned: list[tuple[_Place, WritePlan]]
    ) -> dict[str, Any]:
        """Change each place in turn, going on past one that fails."""
        changed: list[dict[str, str]] = []
        failed: list[dict[str, str]] = []
        for index, (place, plan) in enumerate(planned):
            row = {"kind": place.kind, "id": place.place_id}
            try:
                # This call counted as one change; each further place counts too.
                if index:
                    self._runtime.journal.require_capacity()
            except HomeAssistantError:
                failed += [
                    {"kind": later.kind, "id": later.place_id, "error": _NO_TIME_LEFT}
                    for later, _ in planned[index:]
                ]
                break
            try:
                await plan.apply()
            except HomeAssistantError as err:
                failed.append({**row, "error": str(err)})
            else:
                changed.append(row)
        return {"changed": changed, **({"failed": failed} if failed else {})}
