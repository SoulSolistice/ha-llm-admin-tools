"""Tools that read and change the YAML files the owner lists."""

from collections.abc import Mapping
from typing import Any, override

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm

from ..actions.yaml_files import YamlFileEditor
from ..const import YAML_FILES_SUBJECT
from ..errors import invalid_input, read_failed
from ..policy.limits import (
    MAX_EXTENDED_RESULT_CHARACTERS,
    MAX_YAML_FILE_CHARACTERS,
    MAX_YAML_FILES_LISTED,
)
from ..policy.patching import TEXT_EDITS, apply_text_edits
from ..policy.redaction import REDACTED
from ..policy.withheld import restore_withheld_text
from ..policy.writes import WritePolicy
from ..policy.yaml_files import (
    YamlRole,
    check_yaml_change,
    load_tagged,
    reload_domains_of,
)
from ..policy.yaml_paths import (
    CONFIGURATION_FILE,
    normalize_yaml_path,
    resolve_yaml_path,
)
from .base import ReadOnlyTool
from .params import DATA_NOTICE, TEXT, paginate, paging
from .write_base import WRITE_PARAMS, WritePlan, WriteTool

YAML_SUBJECT = YAML_FILES_SUBJECT
_UNKNOWN_ENTITIES = (
    "These entities do not exist yet, so it does nothing with them until they do: "
    "{entities}. Check for a typo."
)
_NOTHING_LOADED_CHANGES = (
    "Nothing Home Assistant loads changes, only comments or layout, so nothing is "
    "reloaded."
)
_CHECKED_WHEN_MADE = (
    "Home Assistant checks the whole configuration only when the change is made. If "
    "that finds a new problem, the file is put back and the change fails."
)


def _require_unrestricted(policy: WritePolicy) -> None:
    """Raise while anything is hidden or protected.

    A file can set up anything, name anything and remove anything, and what it then
    does is only known once Home Assistant has loaded it.
    """
    if policy.restricted:
        raise invalid_input("yaml_files_restricted")


def _load_before(text: str | None) -> Any:
    """Return what is in a file now; what cannot be read counts as nothing.

    Then all of what is written is new, and checked as such.
    """
    try:
        return load_tagged(text) if text else None
    except HomeAssistantError:
        return None


def _load_after(text: str | None) -> Any:
    """Return what a client writes, which may not hold aliases."""
    return load_tagged(text, aliases=False) if text else None


def _role_text(role: YamlRole | None) -> str | None:
    """Return what a file is loaded as, in words."""
    return role.description if role is not None else None


class ReadYamlFileTool(ReadOnlyTool):
    """List the YAML files a client may edit, or read one."""

    name = "read_yaml_file"
    title = "Read a YAML file"
    description = (
        "Without path, list the YAML files you may edit, with what Home Assistant "
        "loads each as. With path, return the text of one, comments and all, to "
        "change with write_yaml_file. Only files the owner listed can be read. "
        "loaded_as null means configuration.yaml does not load it. Text shown as "
        "**REDACTED** is withheld, and a file holding it cannot be written back. "
        f"{DATA_NOTICE}"
    )
    subjects = (YAML_SUBJECT,)
    # A file escaped as JSON can take more than twice its length.
    max_result_characters = MAX_EXTENDED_RESULT_CHARACTERS
    parameters = probatio.Schema(
        {
            probatio.Optional(
                "path",
                description="The file, relative to the configuration folder, such "
                "as packages/heating.yaml.",
            ): TEXT,
            **paging(MAX_YAML_FILES_LISTED),
        }
    )

    @property
    def _editor(self) -> YamlFileEditor:
        return self._runtime.yaml_files

    @override
    async def async_read(
        self, hass: HomeAssistant, args: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        """Return the files, or one file."""
        policy = self._runtime.writes
        policy.require_subject(YAML_SUBJECT)
        _require_unrestricted(policy)
        _, roles = await self._editor.async_configuration()
        listed = policy.settings.yaml_paths
        if "path" not in args:
            files = await self._editor.async_list(listed)
            return {
                "listed_by_owner": sorted(listed),
                **paginate(
                    [
                        {"path": path, "loaded_as": _role_text(roles.role_of(path))}
                        for path in files
                    ],
                    args,
                ),
            }

        relative = normalize_yaml_path(args["path"])
        full = resolve_yaml_path(hass.config.config_dir, listed, relative)
        text = await self._editor.async_read(full)
        if text is None:
            raise invalid_input("yaml_file_not_found", path=relative)
        if len(text) > MAX_YAML_FILE_CHARACTERS:
            raise read_failed(
                "yaml_file_too_large", limit=str(MAX_YAML_FILE_CHARACTERS)
            )
        return {
            "path": relative,
            "loaded_as": _role_text(roles.role_of(relative)),
            "content": text,
        }


class WriteYamlFileTool(WriteTool):
    """Create, replace or delete a YAML file the owner lists."""

    name = "write_yaml_file"
    title = "Write a YAML file"
    description = (
        "Create, replace, edit or delete a YAML file the owner listed, such as a "
        "package, templates.yaml or a blueprint. content is the whole file as text, "
        "comments and all: read it with read_yaml_file first. edit changes only the "
        "text in edits, each old_text found once in the file as read_yaml_file shows "
        "it, in order; lines that hold **REDACTED** cannot be edited, but stay as they "
        "are. What changes may only set up "
        "what the owner lets you change elsewhere: automations, scripts, scenes, and "
        "as helpers template, group, input_* and similar, each checked like "
        "write_definition checks them. Other domains, and other platforms than "
        "template, group and the like, may stay as they are but not change. A tag "
        "such as !secret or !include may only stay where it is; a blueprint may use "
        "!input. Aliases such as *name are refused, and so are pictures from "
        "outside Home Assistant. Using a blueprint is refused. Home Assistant checks "
        "the whole "
        "configuration before what changed is reloaded, and the file goes back if a "
        "new problem shows. A file must be loaded from configuration.yaml, or be a "
        "blueprint. Refused while anything is hidden or protected."
    )
    subjects = (YAML_SUBJECT,)
    # So that before, the file as it was, is not left out of what a change returns.
    max_result_characters = MAX_EXTENDED_RESULT_CHARACTERS
    parameters = probatio.Schema(
        {
            probatio.Required(
                "path",
                description="The file, relative to the configuration folder.",
            ): TEXT,
            probatio.Required("operation", description="What to do."): probatio.In(
                ("create", "update", "edit", "delete")
            ),
            probatio.Optional(
                "content", description="The whole file, for create and update."
            ): probatio.All(str, probatio.Length(max=MAX_YAML_FILE_CHARACTERS)),
            probatio.Optional("edits", description="For edit."): TEXT_EDITS,
            **WRITE_PARAMS,
        }
    )

    @override
    async def async_keep_withheld(
        self, hass: HomeAssistant, args: Mapping[str, Any], llm_context: llm.LLMContext
    ) -> tuple[Mapping[str, Any], int]:
        """Keep the lines shown withheld as they are in the file now."""
        if args["operation"] != "update" or "content" not in args:
            raise invalid_input("redacted_value", marker=REDACTED)
        _require_unrestricted(self.writes)
        relative = normalize_yaml_path(args["path"])
        full = resolve_yaml_path(
            hass.config.config_dir, self.writes.settings.yaml_paths, relative
        )
        stored = await self._runtime.yaml_files.async_read(full)
        if stored is None:
            raise invalid_input("yaml_file_not_found", path=relative)
        content, kept = await hass.async_add_executor_job(
            restore_withheld_text,
            args["content"],
            stored,
            self._runtime.redactor.scrub_text,
        )
        return {**args, "content": content}, kept

    @override
    async def async_plan(
        self, hass: HomeAssistant, args: Mapping[str, Any], llm_context: llm.LLMContext
    ) -> WritePlan:
        """Check that the file may be changed, and that what changes is allowed."""
        operation: str = args["operation"]
        _require_unrestricted(self.writes)
        editor: YamlFileEditor = self._runtime.yaml_files
        relative = normalize_yaml_path(args["path"])
        full = resolve_yaml_path(
            hass.config.config_dir, self.writes.settings.yaml_paths, relative
        )
        configuration, roles = await editor.async_configuration()
        role = roles.role_of(relative)
        if role is None:
            raise invalid_input("yaml_file_not_loaded", path=relative)

        before_text = await editor.async_read(full)
        if operation == "create" and before_text is not None:
            raise invalid_input("yaml_file_exists", path=relative)
        if operation != "create" and before_text is None:
            raise invalid_input("yaml_file_not_found", path=relative)
        if operation == "delete" and relative == CONFIGURATION_FILE:
            raise invalid_input("yaml_file_kept", path=relative)
        text: str | None = None
        if operation == "edit":
            if "edits" not in args:
                raise invalid_input("yaml_edits_required")
            text = await hass.async_add_executor_job(
                apply_text_edits,
                before_text or "",
                args["edits"],
                self._runtime.redactor.scrub_text,
            )
        elif operation != "delete":
            if "content" not in args:
                raise invalid_input("yaml_content_required")
            text = args["content"]

        # Parsing a long file would hold up Home Assistant.
        before = await hass.async_add_executor_job(_load_before, before_text)
        after = await hass.async_add_executor_job(_load_after, text)
        changed, unknown = check_yaml_change(
            self.writes,
            role,
            before,
            after,
            changed_only=self.writes.settings.yaml_check_changed_only,
        )
        reload_domains = reload_domains_of(role, before, after, changed)

        warnings = []
        if unknown:
            warnings.append(_UNKNOWN_ENTITIES.format(entities=", ".join(unknown)))
        if not changed:
            warnings.append(_NOTHING_LOADED_CHANGES)
        if args["dry_run"]:
            warnings.append(_CHECKED_WHEN_MADE)

        context = llm_context.context

        # The change is only made to the files as they were checked.
        checked = {editor.configuration_path: configuration, full: before_text}

        async def async_apply() -> dict[str, Any]:
            outcome = await editor.async_replace(
                full, text, checked, reload_domains, context
            )
            return {"path": relative, "changed_domains": changed, **outcome}

        async def async_affects() -> dict[str, Any]:
            # A domain that cannot be reloaded only changes with a restart.
            return {"changed_domains": changed, **editor.reload_plan(reload_domains)}

        return WritePlan(
            summary=f"{operation} YAML file {relative}",
            before=before_text,
            after=text,
            apply=async_apply,
            affects=async_affects,
            warnings=tuple(warnings),
        )
