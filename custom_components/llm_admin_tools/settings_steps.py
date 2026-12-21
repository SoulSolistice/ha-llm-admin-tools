"""The kinds of settings: the fields of each, what they offer, and how input is checked.

The settings page shows each step as a form would, and saves a change only as its step
here allows.
"""

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, override

import probatio

from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.selector import (
    AreaSelector,
    AreaSelectorConfig,
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    LabelSelector,
    LabelSelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)
from homeassistant.loader import Integration, async_get_integrations

from .const import (
    CONF_ALLOWED_SERVICES,
    CONF_ASSIST_EXPOSED_ONLY,
    CONF_ENABLED_TOOLS,
    CONF_EXCLUDED_AREAS,
    CONF_EXCLUDED_DOMAINS,
    CONF_EXCLUDED_ENTITIES,
    CONF_EXCLUDED_INTEGRATIONS,
    CONF_EXCLUDED_LABELS,
    CONF_EXCLUDED_LOGGERS,
    CONF_EXTRA_REDACTED_KEYS,
    CONF_EXTRA_REDACTED_TEXT,
    CONF_PASSTHROUGH_APIS,
    CONF_PASSTHROUGH_PROMPTS,
    CONF_PASSTHROUGH_READ_ONLY,
    CONF_PASSTHROUGH_TOOLS,
    CONF_PROTECTED_AREAS,
    CONF_PROTECTED_DOMAINS,
    CONF_PROTECTED_ENTITIES,
    CONF_PROTECTED_INTEGRATIONS,
    CONF_PROTECTED_LABELS,
    CONF_REDACT_LOCATION,
    CONF_REDACT_NETWORK,
    CONF_REDACT_PERSONAL,
    CONF_SCRUB_ESPHOME_SECRETS,
    CONF_WRITE_ALLOW_CUSTOM_CARDS,
    CONF_WRITE_ALLOW_DELETE,
    CONF_WRITE_ALLOW_TEMPLATES,
    CONF_WRITE_KEEP_WITHHELD,
    CONF_WRITE_SUBJECTS,
    CONF_WRITE_YAML_CHANGED_ONLY,
    CONF_WRITE_YAML_PATHS,
)
from .policy.limits import MIN_WITHHELD_TEXT_LENGTH
from .policy.settings import (
    DEFAULT_PASSTHROUGH_READ_ONLY,
    DEFAULT_REDACT_LOCATION,
    DEFAULT_REDACT_NETWORK,
    DEFAULT_REDACT_PERSONAL,
    DEFAULT_SCRUB_ESPHOME_SECRETS,
    PassthroughSettings,
    passthrough_choice,
)
from .policy.writes import (
    ALL_SERVICES,
    NEVER_DOMAINS,
    WRITE_SUBJECTS,
    service_entry_possible,
)
from .policy.yaml_paths import DEFAULT_YAML_PATHS, yaml_path_entry_possible
from .tools import TOOL_CLASSES
from .tools.passthrough import async_offered_elsewhere

ALL_TOOL_NAMES = [tool_class.name for tool_class in TOOL_CLASSES]
_TEXT_LIST = TextSelector(TextSelectorConfig(multiple=True))


def _list_field(key: str) -> probatio.Optional:
    """Return a field that becomes empty when the user clears it.

    Without the default a cleared field would be absent from the input, and the
    value saved before would stay in force.
    """
    return probatio.Optional(key, default=[])


@dataclass(slots=True, frozen=True, kw_only=True)
class StepResult:
    """What became of the input to a step."""

    # The options to save, or None when the input cannot be saved.
    options: dict[str, Any] | None
    # The input as it was checked, to show again.
    values: dict[str, Any]
    errors: dict[str, str] = field(default_factory=dict)
    placeholders: dict[str, str] = field(default_factory=dict)


class SettingsStep(ABC):
    """One kind of decision: its fields, and how what is entered there is checked."""

    step_id: ClassVar[str]
    # What the texts of the step need while nothing is wrong.
    placeholders: ClassVar[Mapping[str, str]] = {}

    def __init__(self, hass: HomeAssistant, options: Mapping[str, Any]) -> None:
        """Start from the options saved now."""
        self.hass = hass
        self.options = options

    @abstractmethod
    async def async_schema(self) -> dict[Any, Any]:
        """Return the fields, with the choices they offer now."""

    def suggested(self) -> Mapping[str, Any]:
        """Return what the fields show until something is entered."""
        return self.options

    async def async_check(self, user_input: dict[str, Any]) -> StepResult:
        """Return the options to save, or why the input cannot be saved.

        The input has passed the schema already.
        """
        return self._saved(user_input)

    def _saved(self, user_input: dict[str, Any]) -> StepResult:
        """Save this step's settings, keeping those of the other steps."""
        return StepResult(options={**self.options, **user_input}, values=user_input)

    def _refused(
        self,
        user_input: dict[str, Any],
        errors: dict[str, str],
        placeholders: Mapping[str, str] | None = None,
    ) -> StepResult:
        """Return the input with what is wrong with it."""
        return StepResult(
            options=None,
            values=user_input,
            errors=errors,
            placeholders={**self.placeholders, **(placeholders or {})},
        )

    def _domain_options(self) -> list[str]:
        """Return the domains that have entities; others can be typed in."""
        return sorted({state.domain for state in self.hass.states.async_all()})

    def _integration_options(self, key: str) -> list[SelectOptionDict]:
        """Return the config entries, and any saved one that no longer exists.

        A saved value missing from the options would make the form refuse to save.
        """
        entries = self.hass.config_entries.async_entries()
        known = {entry.entry_id for entry in entries}
        saved = self.options.get(key, [])
        return [
            *(
                SelectOptionDict(
                    value=entry.entry_id, label=f"{entry.title} ({entry.domain})"
                )
                for entry in entries
            ),
            *(
                SelectOptionDict(value=entry_id, label=entry_id)
                for entry_id in saved
                if entry_id not in known
            ),
        ]


class ToolsStep(SettingsStep):
    """Which tools are offered."""

    step_id = "tools"

    @override
    async def async_schema(self) -> dict[Any, Any]:
        return {
            _list_field(CONF_ENABLED_TOOLS): SelectSelector(
                SelectSelectorConfig(
                    options=ALL_TOOL_NAMES,
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                    translation_key="tool",
                )
            )
        }

    @override
    def suggested(self) -> Mapping[str, Any]:
        # A tool removed by an update would make the form refuse to save.
        return {
            CONF_ENABLED_TOOLS: [
                name
                for name in self.options.get(CONF_ENABLED_TOOLS, ALL_TOOL_NAMES)
                if name in ALL_TOOL_NAMES
            ]
        }

    @override
    async def async_check(self, user_input: dict[str, Any]) -> StepResult:
        if not user_input[CONF_ENABLED_TOOLS]:
            return self._refused(user_input, {CONF_ENABLED_TOOLS: "no_tools_selected"})
        if set(ALL_TOOL_NAMES) <= set(user_input[CONF_ENABLED_TOOLS]):
            # Saved as a list, a tool that a later version adds would start off.
            return StepResult(
                options={
                    key: value
                    for key, value in self.options.items()
                    if key != CONF_ENABLED_TOOLS
                },
                values=user_input,
            )
        return self._saved(user_input)


class OtherToolsStep(SettingsStep):
    """Which tools of other LLM APIs are passed on; none until chosen."""

    step_id = "other_tools"
    placeholders: ClassVar[Mapping[str, str]] = {"passes_nothing": ""}

    def __init__(self, hass: HomeAssistant, options: Mapping[str, Any]) -> None:
        """Start from the options saved now; what is offered is looked up once."""
        super().__init__(hass, options)
        self._offered: list[tuple[llm.API, list[llm.Tool]]] | None = None
        self._names: dict[str, str] = {}

    async def _async_offered(self) -> list[tuple[llm.API, list[llm.Tool]]]:
        """Return the tools other APIs offer now, and the names of integrations."""
        if self._offered is None:
            self._offered = await async_offered_elsewhere(self.hass)
            self._names = await _integration_names(self.hass, self._offered)
        return self._offered

    @override
    async def async_schema(self) -> dict[Any, Any]:
        offered = await self._async_offered()
        apis = []
        for api, api_tools in offered:
            apis.append(SelectOptionDict(value=api.id, label=f"{api.name} ({api.id})"))
            # Home Assistant's own APIs hold the tools of many integrations.
            domains = _domains(api_tools)
            if len(domains) > 1:
                apis.extend(
                    SelectOptionDict(
                        value=(choice := passthrough_choice(api.id, domain)),
                        label=f"{api.name}, only {self._names[domain]} ({choice})",
                    )
                    for domain in domains
                )
        tools = [
            SelectOptionDict(
                value=passthrough_choice(api.id, tool.name),
                label=f"{api.name}: {tool.name}"
                + ("" if tool.annotations.read_only else " (can change things)"),
            )
            for api, api_tools in offered
            for tool in api_tools
        ]
        return {
            _list_field(CONF_PASSTHROUGH_APIS): SelectSelector(
                SelectSelectorConfig(
                    options=_with_saved(
                        apis, self.options.get(CONF_PASSTHROUGH_APIS, [])
                    ),
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                )
            ),
            _list_field(CONF_PASSTHROUGH_TOOLS): SelectSelector(
                SelectSelectorConfig(
                    options=_with_saved(
                        tools, self.options.get(CONF_PASSTHROUGH_TOOLS, [])
                    ),
                    multiple=True,
                    mode=SelectSelectorMode.DROPDOWN,
                    sort=True,
                )
            ),
            probatio.Optional(
                CONF_PASSTHROUGH_READ_ONLY, default=DEFAULT_PASSTHROUGH_READ_ONLY
            ): BooleanSelector(),
            probatio.Optional(
                CONF_PASSTHROUGH_PROMPTS, default=False
            ): BooleanSelector(),
        }

    @override
    async def async_check(self, user_input: dict[str, Any]) -> StepResult:
        offered = await self._async_offered()
        chosen = PassthroughSettings.from_options(user_input)
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if chosen.read_only and any(
            passthrough_choice(api.id, tool.name) in chosen.tools
            and not tool.annotations.read_only
            for api, tools in offered
            for tool in tools
        ):
            errors[CONF_PASSTHROUGH_TOOLS] = "passthrough_not_read_only"
        if nothing := _passing_nothing(offered, chosen, self._names):
            errors[CONF_PASSTHROUGH_APIS] = "passthrough_passes_nothing"
            placeholders["passes_nothing"] = ", ".join(nothing)
        if errors:
            return self._refused(user_input, errors, placeholders)
        return self._saved(user_input)


class ScopeStep(SettingsStep):
    """Which entities, devices, integrations and logs are visible."""

    step_id = "scope"

    @override
    async def async_schema(self) -> dict[Any, Any]:
        return {
            probatio.Optional(
                CONF_ASSIST_EXPOSED_ONLY, default=False
            ): BooleanSelector(),
            _list_field(CONF_EXCLUDED_DOMAINS): SelectSelector(
                SelectSelectorConfig(
                    options=self._domain_options(),
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            _list_field(CONF_EXCLUDED_ENTITIES): EntitySelector(
                EntitySelectorConfig(multiple=True)
            ),
            _list_field(CONF_EXCLUDED_AREAS): AreaSelector(
                AreaSelectorConfig(multiple=True)
            ),
            _list_field(CONF_EXCLUDED_LABELS): LabelSelector(
                LabelSelectorConfig(multiple=True)
            ),
            _list_field(CONF_EXCLUDED_INTEGRATIONS): SelectSelector(
                SelectSelectorConfig(
                    options=self._integration_options(CONF_EXCLUDED_INTEGRATIONS),
                    multiple=True,
                    mode=SelectSelectorMode.DROPDOWN,
                    sort=True,
                )
            ),
            _list_field(CONF_EXCLUDED_LOGGERS): _TEXT_LIST,
        }


class RedactionStep(SettingsStep):
    """Which values are withheld, in addition to credentials."""

    step_id = "redaction"

    @override
    async def async_schema(self) -> dict[Any, Any]:
        return {
            probatio.Optional(
                CONF_REDACT_LOCATION, default=DEFAULT_REDACT_LOCATION
            ): BooleanSelector(),
            probatio.Optional(
                CONF_REDACT_PERSONAL, default=DEFAULT_REDACT_PERSONAL
            ): BooleanSelector(),
            probatio.Optional(
                CONF_REDACT_NETWORK, default=DEFAULT_REDACT_NETWORK
            ): BooleanSelector(),
            probatio.Optional(
                CONF_SCRUB_ESPHOME_SECRETS, default=DEFAULT_SCRUB_ESPHOME_SECRETS
            ): BooleanSelector(),
            _list_field(CONF_EXTRA_REDACTED_KEYS): _TEXT_LIST,
            _list_field(CONF_EXTRA_REDACTED_TEXT): _TEXT_LIST,
        }

    @override
    async def async_check(self, user_input: dict[str, Any]) -> StepResult:
        user_input = {
            **user_input,
            CONF_EXTRA_REDACTED_TEXT: [
                text
                for text in user_input.get(CONF_EXTRA_REDACTED_TEXT, [])
                if text.strip()
            ],
        }
        if all(
            len(text) >= MIN_WITHHELD_TEXT_LENGTH
            for text in user_input[CONF_EXTRA_REDACTED_TEXT]
        ):
            return self._saved(user_input)
        return self._refused(
            user_input, {CONF_EXTRA_REDACTED_TEXT: "withheld_text_too_short"}
        )


class WritesStep(SettingsStep):
    """What clients can change; nothing can be until the owner chooses."""

    step_id = "writes"

    @override
    async def async_schema(self) -> dict[Any, Any]:
        return {
            _list_field(CONF_WRITE_SUBJECTS): SelectSelector(
                SelectSelectorConfig(
                    options=list(WRITE_SUBJECTS),
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                    translation_key="write_subject",
                )
            ),
            probatio.Optional(
                CONF_WRITE_ALLOW_DELETE, default=False
            ): BooleanSelector(),
            probatio.Optional(
                CONF_WRITE_ALLOW_TEMPLATES, default=False
            ): BooleanSelector(),
            probatio.Optional(
                CONF_WRITE_ALLOW_CUSTOM_CARDS, default=False
            ): BooleanSelector(),
            probatio.Optional(
                CONF_WRITE_KEEP_WITHHELD, default=False
            ): BooleanSelector(),
            probatio.Optional(
                CONF_WRITE_YAML_CHANGED_ONLY, default=False
            ): BooleanSelector(),
            _list_field(CONF_ALLOWED_SERVICES): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        ALL_SERVICES,
                        *sorted(
                            set(self.hass.services.async_services()) - NEVER_DOMAINS
                        ),
                    ],
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            _list_field(CONF_WRITE_YAML_PATHS): _TEXT_LIST,
            _list_field(CONF_PROTECTED_DOMAINS): SelectSelector(
                SelectSelectorConfig(
                    options=self._domain_options(),
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            _list_field(CONF_PROTECTED_ENTITIES): EntitySelector(
                EntitySelectorConfig(multiple=True)
            ),
            _list_field(CONF_PROTECTED_AREAS): AreaSelector(
                AreaSelectorConfig(multiple=True)
            ),
            _list_field(CONF_PROTECTED_LABELS): LabelSelector(
                LabelSelectorConfig(multiple=True)
            ),
            _list_field(CONF_PROTECTED_INTEGRATIONS): SelectSelector(
                SelectSelectorConfig(
                    options=self._integration_options(CONF_PROTECTED_INTEGRATIONS),
                    multiple=True,
                    mode=SelectSelectorMode.DROPDOWN,
                    sort=True,
                )
            ),
        }

    @override
    def suggested(self) -> Mapping[str, Any]:
        # Until the owner saves this step, the usual files are suggested. A default in
        # the schema instead would come back each time the owner cleared the field.
        return {CONF_WRITE_YAML_PATHS: list(DEFAULT_YAML_PATHS), **self.options}

    @override
    async def async_check(self, user_input: dict[str, Any]) -> StepResult:
        user_input = {
            **user_input,
            CONF_WRITE_YAML_PATHS: [
                entry.strip()
                for entry in user_input.get(CONF_WRITE_YAML_PATHS, [])
                if entry.strip()
            ],
        }
        errors: dict[str, str] = {}
        if not all(
            service_entry_possible(entry.strip().lower())
            for entry in user_input[CONF_ALLOWED_SERVICES]
        ):
            errors[CONF_ALLOWED_SERVICES] = "service_not_possible"
        if not all(map(yaml_path_entry_possible, user_input[CONF_WRITE_YAML_PATHS])):
            errors[CONF_WRITE_YAML_PATHS] = "yaml_path_not_possible"
        if errors:
            return self._refused(user_input, errors)
        return self._saved(user_input)


# In the order the menu offers them.
STEPS: tuple[type[SettingsStep], ...] = (
    ToolsStep,
    OtherToolsStep,
    ScopeStep,
    RedactionStep,
    WritesStep,
)
STEPS_BY_ID = {step.step_id: step for step in STEPS}


def _domains(tools: Iterable[llm.Tool]) -> list[str]:
    """Return the integrations that provide these tools, as far as they say."""
    return sorted({tool.integration for tool in tools if tool.integration})


async def _integration_names(
    hass: HomeAssistant, offered: list[tuple[llm.API, list[llm.Tool]]]
) -> dict[str, str]:
    """Return the name of each integration that provides a tool offered."""
    domains = {domain for _, tools in offered for domain in _domains(tools)}
    found = await async_get_integrations(hass, domains)
    return {
        domain: item.name if isinstance(item, Integration) else domain
        for domain, item in found.items()
    }


def _passing_nothing(
    offered: list[tuple[llm.API, list[llm.Tool]]],
    chosen: PassthroughSettings,
    names: Mapping[str, str],
) -> list[str]:
    """Return what is chosen whole but has no tool that may be passed on now.

    Only tools that read may be, and many declare nothing, such as all those of
    some Model Context Protocol servers.
    """
    if not chosen.read_only:
        return []
    nothing: list[str] = []
    for api, tools in offered:
        wholes: list[tuple[str, list[llm.Tool]]] = []
        if api.id in chosen.apis:
            wholes.append((api.name, tools))
        wholes.extend(
            (
                f"{api.name}, only {names[domain]}",
                [tool for tool in tools if tool.integration == domain],
            )
            for domain in _domains(tools)
            if passthrough_choice(api.id, domain) in chosen.integrations
        )
        nothing.extend(
            label
            for label, scope in wholes
            if scope and not any(tool.annotations.read_only for tool in scope)
        )
    return nothing


def _with_saved(
    offered: list[SelectOptionDict], saved: Iterable[str]
) -> list[SelectOptionDict]:
    """Return the options, and any saved one that is not offered now.

    A saved value missing from the options would make the form refuse to save. An
    API or tool can be away for a while, such as one of an integration not loaded.
    """
    known = {option["value"] for option in offered}
    return [
        *offered,
        *(
            SelectOptionDict(value=value, label=value)
            for value in saved
            if value not in known
        ),
    ]
