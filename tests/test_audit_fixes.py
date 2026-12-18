"""Tests for what an outside review found, each kept from coming back."""

from pathlib import Path
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.llm_admin_tools.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.llm_admin_tools.policy.redaction import REDACTED, Redactor
from custom_components.llm_admin_tools.policy.secret_values import (
    async_load_secret_files,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from .conftest import CallTool, apply_options

_REASON = "Asked for by the user in this test."


def _key(err: pytest.ExceptionInfo[Exception]) -> str | None:
    return getattr(err.value, "translation_key", None)


# Definitions


@pytest.fixture
def config_dir(hass: HomeAssistant, tmp_path: Path) -> Path:
    """Keep definition files out of the tree the tests run in."""
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text(
        "automation: !include automations.yaml\n", encoding="utf-8"
    )
    (tmp_path / "automations.yaml").write_text("[]\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
async def definitions(
    hass: HomeAssistant, init_integration: MockConfigEntry, config_dir: Path
) -> None:
    """Have automations running, and lights allowed."""
    assert await async_setup_component(hass, "automation", {})
    await hass.async_block_till_done()
    await apply_options(
        hass,
        init_integration,
        write_subjects=["automations"],
        allowed_services=["light"],
    )


def _automation(trigger: dict[str, Any]) -> dict[str, Any]:
    return {
        "alias": "Hook",
        "triggers": [trigger],
        "actions": [{"action": "light.turn_on", "target": {"entity_id": "light.a"}}],
    }


async def _create(call_tool: CallTool, config: dict[str, Any]) -> Any:
    return await call_tool(
        "write_definition",
        kind="automation",
        operation="create",
        config=config,
        reason=_REASON,
        dry_run=True,
    )


@pytest.mark.parametrize(
    "trigger",
    [
        {"trigger": "webhook", "webhook_id": "x", "local_only": False},
        {"platform": "webhook", "webhook_id": "x", "local_only": "false"},
        {"trigger": "webhook", "webhook_id": "x", "local_only": "{{ false }}"},
    ],
)
@pytest.mark.usefixtures("definitions")
async def test_webhook_from_outside_is_refused(
    call_tool: CallTool, trigger: dict[str, Any]
) -> None:
    """Anyone who can reach Home Assistant could start it, from the internet too."""
    with pytest.raises(HomeAssistantError) as err:
        await _create(call_tool, _automation(trigger))
    assert _key(err) == "webhook_trigger_refused"


@pytest.mark.usefixtures("definitions")
async def test_webhook_on_the_local_network(call_tool: CallTool) -> None:
    """As Home Assistant has it by default."""
    for trigger in (
        {"trigger": "webhook", "webhook_id": "x"},
        {"trigger": "webhook", "webhook_id": "y", "local_only": True},
    ):
        result = await _create(call_tool, _automation(trigger))
        assert result.data["dry_run"] is True


@pytest.mark.usefixtures("definitions")
async def test_file_with_tags_is_not_rewritten(
    config_dir: Path, call_tool: CallTool
) -> None:
    """Writing it back would put what an !include pulls in, in its place."""
    (config_dir / "automations.yaml").write_text(
        "- id: a\n  alias: A\n  variables: !include vars.yaml\n", encoding="utf-8"
    )
    with pytest.raises(HomeAssistantError) as err:
        await _create(call_tool, _automation({"trigger": "event", "event_type": "go"}))
    assert _key(err) == "definition_file_tagged"


# Entities


async def test_case_of_an_entity_id_does_not_get_past_hiding(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    entity_registry: er.EntityRegistry,
) -> None:
    """The state machine finds an entity whatever the case of its ID."""
    hass.states.async_set("light.secret", "on")
    shown = entity_registry.async_get_or_create("light", "test", "shown")
    hass.states.async_set(shown.entity_id, "off")
    await apply_options(hass, init_integration, excluded_entities=["light.secret"])
    for name in ("LIGHT.SECRET", " Light.Secret "):
        with pytest.raises(HomeAssistantError) as err:
            await call_tool("get_entity", entity_id=name)
        assert _key(err) == "entity_not_found"
    result = await call_tool("get_entity", entity_id=shown.entity_id.upper())
    assert result.data["entity_id"] == shown.entity_id
    assert result.data["registry"] is not None

    await apply_options(hass, init_integration, excluded_domains=["light"])
    with pytest.raises(HomeAssistantError) as err:
        await call_tool("get_entity", entity_id="Light.secret")
    assert _key(err) == "entity_not_found"


async def test_find_references_takes_any_case(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    entity_registry: er.EntityRegistry,
) -> None:
    """A visible entity named in capitals is still the one in the registry."""
    shown = entity_registry.async_get_or_create("light", "test", "shown")
    result = await call_tool("find_references", target=shown.entity_id.upper())
    assert result.data["target"] == shown.entity_id.upper()


# Computed helpers


async def test_helper_reading_what_is_hidden_is_left_alone(
    hass: HomeAssistant, init_integration: MockConfigEntry, call_tool: CallTool
) -> None:
    """Its settings would name what it reads, which is hidden now."""
    hass.states.async_set("sensor.freezer", "-18.5", {"unit_of_measurement": "°C"})
    await apply_options(
        hass, init_integration, write_subjects=["helpers"], write_allow_delete=True
    )
    created = await call_tool(
        "write_computed_helper",
        operation="create",
        kind="derivative",
        fields={
            "name": "Warming",
            "source": "sensor.freezer",
            "round": 2,
            "time_window": {"minutes": 10},
            "unit_time": "h",
        },
        reason=_REASON,
    )
    entry_id = created.data["result"]["entry_id"]
    await apply_options(
        hass,
        init_integration,
        write_subjects=["helpers"],
        write_allow_delete=True,
        excluded_entities=["sensor.freezer"],
    )
    for operation, extra in (("update", {"fields": {}}), ("delete", {})):
        with pytest.raises(HomeAssistantError) as err:
            await call_tool(
                "write_computed_helper",
                operation=operation,
                entry_id=entry_id,
                reason=_REASON,
                dry_run=True,
                **extra,
            )
        assert _key(err) == "computed_helper_reads_hidden"
        assert "sensor.freezer" not in str(err.value)


async def test_entities_in_a_section_of_a_form_are_checked(
    hass: HomeAssistant, init_integration: MockConfigEntry, call_tool: CallTool
) -> None:
    """A form can hold its fields in sections."""
    hass.states.async_set("sensor.freezer", "1")
    await apply_options(
        hass,
        init_integration,
        write_subjects=["helpers"],
        excluded_entities=["sensor.freezer"],
    )
    with pytest.raises(HomeAssistantError) as err:
        await call_tool(
            "write_computed_helper",
            operation="create",
            kind="derivative",
            fields={"name": "W", "advanced": {"source": ["sensor.freezer"]}},
            reason=_REASON,
            dry_run=True,
        )
    assert _key(err) == "entity_not_found"


# Redaction


def test_calls_that_overlap_keep_each_others_values() -> None:
    """One call starting cannot take away what another still needs withheld."""
    redactor = Redactor({"hunter2-the-secret"})
    first = redactor.hold({"old-password-value"})
    second = redactor.hold({"new-password-value"})
    first.add({"new-password-value", "old-password-value"})
    second.release()
    assert redactor.scrub_text("old-password-value new-password-value") == (
        f"{REDACTED} {REDACTED}"
    )
    first.release()
    assert redactor.scrub_text("old-password-value hunter2-the-secret") == (
        f"old-password-value {REDACTED}"
    )


# Secrets


async def test_secrets_file_that_links_to_nothing(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    """It is not a missing file: what it should hold cannot be withheld."""
    (tmp_path / "secrets.yaml").symlink_to(tmp_path / "gone.yaml")
    hass.config.config_dir = str(tmp_path)
    with pytest.raises(HomeAssistantError):
        await async_load_secret_files(hass, False)


async def test_diagnostics_count_the_yaml_paths(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """As they count protected names, never naming them."""
    await apply_options(hass, init_integration, write_subjects=["yaml_files"])
    result = await async_get_config_entry_diagnostics(hass, init_integration)
    assert result["writes"]["yaml_paths"] == 11
