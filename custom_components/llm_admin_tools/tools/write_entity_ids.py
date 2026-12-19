"""Give entities the entity IDs Home Assistant would make for them now.

This is what Recreate entity IDs on a device page does: core works out each ID from
the area, the device and the entity's name as they are now. Like that button, it
changes no automation, script, scene or dashboard that uses an old ID, so a dry run
lists those, for the client to change one by one. What names an entity by the ID of
its registry entry, as a device trigger, condition or action does, follows by itself,
and is listed apart so that nobody goes to change it.
"""

from collections.abc import Mapping
from typing import Any, override

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, llm

from ..errors import invalid_input
from ..policy.limits import MAX_RECREATED_DEVICES, MAX_RECREATED_ENTITY_IDS
from ..queries.outside import outside_consumers
from ..queries.references import HOW_FOUND, async_read_sources, find_uses
from .params import TEXT
from .references import readable_sources
from .write_base import WRITE_PARAMS, WritePlan, WriteTool

_NOT_CHANGED = (
    "Nothing that uses an old entity ID is changed, as with the button in Home "
    "Assistant. Change each place in used_by with write_definition, write_dashboard "
    "or write_yaml_file, then check with find_references that nothing names an old "
    "ID. What follows_by_itself lists names an entity by the ID of its registry "
    "entry, as a device trigger, condition or action does: it keeps working, and "
    "find_references still lists it. History and statistics follow by themselves."
)


class RecreateEntityIdsTool(WriteTool):
    """Recreate the entity IDs of a device, or of some entities."""

    name = "recreate_entity_ids"
    title = "Recreate entity IDs"
    description = (
        "Give the entities of a device, of several devices, or the entities named, "
        "the entity ID Home Assistant would make for them now from their area, "
        "device and name, as Recreate entity IDs on a device page does. Entities "
        "whose ID is that already are left alone. With device_ids no two entities "
        "take one ID, which separate calls cannot tell in a dry run. Beyond "
        f"{MAX_RECREATED_ENTITY_IDS} entities, each call takes the next part from "
        "offset, which the result gives as next_offset. Like that button, nothing "
        "that uses an old ID changes: dry_run lists the new IDs, marking those of "
        "disabled entities, and in affects what names the old ones, to fix "
        "afterwards with replace_references, apart from what follows by itself."
    )
    subjects = ("entities",)
    parameters = probatio.Schema(
        {
            probatio.Exclusive(
                "device_id", "which", description="All entities of this device."
            ): TEXT,
            probatio.Exclusive(
                "device_ids", "which", description="All entities of these devices."
            ): probatio.All([TEXT], probatio.Length(min=1, max=MAX_RECREATED_DEVICES)),
            probatio.Exclusive(
                "entity_ids", "which", description="These entities instead."
            ): probatio.All(
                [TEXT], probatio.Length(min=1, max=MAX_RECREATED_ENTITY_IDS)
            ),
            probatio.Optional(
                "offset",
                description="Where the part to change starts, from next_offset.",
                default=0,
            ): probatio.All(int, probatio.Range(min=0)),
            **WRITE_PARAMS,
        }
    )

    def _entries(
        self, hass: HomeAssistant, args: Mapping[str, Any]
    ) -> list[er.RegistryEntry]:
        """Return the registry entries to recreate, each one a client may change."""
        if self.writes.reading_restricted:
            # Core makes an ID unique against every entity, so a new ID ending in _2
            # would tell that something hidden has the one without.
            raise invalid_input("unavailable_while_hidden", what=self.name)
        registry = er.async_get(hass)
        if "device_id" in args or "device_ids" in args:
            entries = []
            for device_id in dict.fromkeys(
                args.get("device_ids") or [args["device_id"]]
            ):
                device = self.writes.require_device(device_id)
                self.writes.require_device_members_writable(device)
                # By the ID of their registry entry, which a new entity ID leaves as
                # it is, so that each part is the same from one call to the next.
                entries += sorted(
                    er.async_entries_for_device(
                        registry, device.id, include_disabled_entities=True
                    ),
                    key=lambda entry: entry.id,
                )
        elif "entity_ids" in args:
            entries = []
            for raw in dict.fromkeys(args["entity_ids"]):
                entity_id = raw.strip().lower()
                self.writes.require_existing_entity(entity_id)
                if (entry := registry.async_get(entity_id)) is None:
                    raise invalid_input("entity_not_registered", entity_id=entity_id)
                entries.append(entry)
        else:
            raise invalid_input("recreate_needs_target")
        return entries

    @override
    async def async_plan(
        self, hass: HomeAssistant, args: Mapping[str, Any], llm_context: llm.LLMContext
    ) -> WritePlan:
        """Work out each new ID the way core does, and what names the old ones."""
        registry = er.async_get(hass)
        entries = self._entries(hass, args)
        renames: dict[str, str] = {}
        by_old_id: dict[str, er.RegistryEntry] = {}
        kept: list[str] = []
        # Each part is worked out with all before and after it, so that each call
        # gives an entity the ID a single call for all of them would give it.
        offset: int = args["offset"]
        part = range(offset, offset + MAX_RECREATED_ENTITY_IDS)
        next_offset = part.stop if part.stop < len(entries) else None
        # As core does for its button: each new ID is taken for those after it.
        reserved: set[str] = set()
        for index, entry in enumerate(entries):
            new_id = registry.async_regenerate_entity_id(
                entry, reserved_entity_ids=reserved
            )
            reserved.add(new_id)
            if new_id == entry.entity_id or index not in part:
                continue
            # An entity may not take an ID the owner protects.
            if new_id in self.writes.settings.protected_entities:
                kept.append(entry.entity_id)
            else:
                renames[entry.entity_id] = new_id
                by_old_id[entry.entity_id] = entry

        commands = [
            self.core_command(
                hass,
                llm_context,
                "config/entity_registry/update",
                {"entity_id": old_id, "new_entity_id": new_id},
            )
            for old_id, new_id in renames.items()
        ]
        user_id = llm_context.context.user_id if llm_context.context else None
        # A disabled entity is renamed too, as the button does, but has no state, so
        # its ID is nowhere else to be seen.
        listed = [
            {
                "entity_id": old_id,
                "new_entity_id": new_id,
                **({"disabled": True} if by_old_id[old_id].disabled_by else {}),
            }
            for old_id, new_id in renames.items()
        ]

        async def async_apply() -> dict[str, Any]:
            # One at a time: a client told this failed can run it again, and what
            # was renamed already then counts as done.
            for run in commands:
                await run()
            return {
                "renamed": listed,
                **({"kept": kept} if kept else {}),
                **({"next_offset": next_offset} if next_offset else {}),
            }

        async def async_affects() -> dict[str, Any]:
            sources = await async_read_sources(
                hass, self.exposure, user_id, **readable_sources(self._runtime)
            )
            used_by = await hass.async_add_executor_job(
                find_uses, sources, {old_id: old_id for old_id in renames}
            )
            follows = await hass.async_add_executor_job(
                find_uses,
                sources,
                {entry.id.lower(): old_id for old_id, entry in by_old_id.items()},
            )
            return {
                "renames": listed,
                **({"kept": kept} if kept else {}),
                **({"next_offset": next_offset} if next_offset else {}),
                "used_by": used_by,
                **({"follows_by_itself": follows} if follows else {}),
                **({"not_checked": sources.not_checked} if sources.not_checked else {}),
                **(
                    {"outside_home_assistant": outside}
                    if (outside := outside_consumers(hass))
                    else {}
                ),
                "how_found": HOW_FOUND,
                "note": _NOT_CHANGED,
            }

        target = args.get("device_id") or (
            f"{len(args['device_ids'])} devices"
            if "device_ids" in args
            else f"{len(entries)} entities"
        )
        return WritePlan(
            summary=f"recreate entity IDs of {target}: {len(renames)} renamed",
            apply=async_apply,
            affects=async_affects,
            warnings=() if renames else ("Every entity has its ID already.",),
        )
