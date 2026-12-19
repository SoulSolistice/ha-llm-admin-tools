"""Tests for the settings that keep withheld values and check only what changes."""

from pathlib import Path
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.llm_admin_tools.const import (
    CONF_WRITE_KEEP_WITHHELD,
    CONF_WRITE_YAML_CHANGED_ONLY,
    CONF_WRITE_YAML_PATHS,
)
from custom_components.llm_admin_tools.policy.redaction import REDACTED, Redactor
from custom_components.llm_admin_tools.policy.withheld import (
    restore_withheld,
    restore_withheld_text,
)
from custom_components.llm_admin_tools.policy.yaml_paths import DEFAULT_YAML_PATHS
from homeassistant.components.frontend.storage import (
    async_setup_frontend_storage,
    async_system_store,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component

from .conftest import SECRET_VALUE, CallTool, apply_options

_REASON = "Asked for by the user in this test."
_SUBJECTS = ["yaml_files", "helpers", "dashboards", "automations", "scripts"]
_OWNERS_PACKAGE = """\
automation:
  - id: owners
    alias: Owner's
    triggers: [{trigger: event, event_type: go}]
    actions: [{action: homeassistant.update_entity, target: {entity_id: sensor.x}}]
script:
  owners_script:
    sequence: [{action: homeassistant.update_entity, target: {entity_id: sensor.x}}]
"""


@pytest.fixture
async def everything(
    hass: HomeAssistant, init_integration: MockConfigEntry, tmp_path: Path
) -> Path:
    """Have files, dashboards, panels and automations, all of them allowed."""
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text(
        "homeassistant:\n"
        "  packages: !include_dir_named packages\n"
        "automation: !include automations.yaml\n"
        "script: !include scripts.yaml\n",
        encoding="utf-8",
    )
    (tmp_path / "automations.yaml").write_text("[]\n", encoding="utf-8")
    (tmp_path / "scripts.yaml").write_text("", encoding="utf-8")
    (tmp_path / "packages").mkdir()
    for component in ("websocket_api", "config", "lovelace", "automation", "script"):
        assert await async_setup_component(hass, component, {})
    await async_setup_frontend_storage(hass)
    await hass.async_block_till_done()
    await _settings(hass, init_integration)
    return tmp_path


async def _settings(
    hass: HomeAssistant, entry: MockConfigEntry, **options: Any
) -> None:
    await apply_options(
        hass,
        entry,
        write_subjects=_SUBJECTS,
        allowed_services=["light"],
        **{CONF_WRITE_YAML_PATHS: list(DEFAULT_YAML_PATHS), **options},
    )


async def _refusal(call_tool: CallTool, tool: str, **args: Any) -> str | None:
    with pytest.raises(HomeAssistantError) as err:
        await call_tool(tool, reason=_REASON, **args)
    return err.value.translation_key


def test_restores_only_where_the_client_was_shown_a_marker() -> None:
    """A marker stands for what is stored in that place, and nowhere else."""
    redactor = Redactor([SECRET_VALUE])
    stored = {
        "token": {"nested": "value"},
        "items": [f"key {SECRET_VALUE}", "plain"],
        "keep": 1,
    }
    sent = {
        "token": REDACTED,
        "items": [f"key {REDACTED}", "changed", "added"],
        "new": "value",
    }
    assert restore_withheld(sent, stored, redactor) == (
        {
            "token": {"nested": "value"},
            "items": [f"key {SECRET_VALUE}", "changed", "added"],
            "new": "value",
        },
        2,
    )
    for moved in (
        {"other": REDACTED},
        {"items": [REDACTED]},
        {"items": ["plain", "x", REDACTED]},
        {REDACTED: 1},
        {"keep": REDACTED},
    ):
        with pytest.raises(HomeAssistantError) as err:
            restore_withheld(moved, stored, redactor)
        assert err.value.translation_key == "withheld_not_matched", moved


def test_restores_lines_shown_withheld_in_order() -> None:
    """Each line sent with a marker takes the next stored line shown that way."""

    def scrub(text: str) -> str:
        return text.replace("one", REDACTED).replace("two", REDACTED)

    stored = "a: one\nb: 1\na: two\n"
    assert restore_withheld_text(
        f"a: {REDACTED}\nb: 2\na: {REDACTED}\n", stored, scrub
    ) == ("a: one\nb: 2\na: two\n", 2)
    with pytest.raises(HomeAssistantError) as err:
        restore_withheld_text(f"c: {REDACTED}\n", stored, scrub)
    assert err.value.translation_key == "withheld_not_matched"
    with pytest.raises(HomeAssistantError) as err:
        restore_withheld_text("x", "x\nA\nB", lambda text: text.replace("A\nB", "?"))
    assert err.value.translation_key == "edit_withheld_unclear"


async def test_keeps_withheld_values_only_once_allowed(
    hass: HomeAssistant,
    everything: Path,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
) -> None:
    """Sent back where it was shown, a withheld value stays as it was."""
    config = {
        "alias": "Old",
        "triggers": [{"trigger": "event", "event_type": "go"}],
        "actions": [{"action": "light.turn_on", "data": {"token": SECRET_VALUE}}],
    }
    await call_tool(
        "write_definition",
        kind="automation",
        operation="create",
        id="kept",
        config=config,
        reason=_REASON,
    )
    shown = (
        await call_tool("get_definition", kind="automation", entity_id="automation.old")
    ).data["config"]
    assert shown["actions"][0]["data"]["token"] == REDACTED
    sent = {**shown, "alias": "New"}
    update = {"kind": "automation", "operation": "update", "id": "kept", "config": sent}
    assert await _refusal(call_tool, "write_definition", **update) == "redacted_value"

    await _settings(hass, init_integration, **{CONF_WRITE_KEEP_WITHHELD: True})
    report = (await call_tool("get_capabilities", sections=["writes"])).data
    assert report["writes"]["keep_withheld"].startswith("Send")
    done = (await call_tool("write_definition", reason=_REASON, **update)).data
    assert done["kept_withheld"] == 1
    stored = (everything / "automations.yaml").read_text(encoding="utf-8")
    assert SECRET_VALUE in stored
    assert "New" in stored

    # A tool that cannot tell where a value was withheld refuses, as without it.
    helper = {
        "kind": "input_boolean",
        "operation": "create",
        "fields": {"name": REDACTED},
    }
    assert await _refusal(call_tool, "write_helper", **helper) == "redacted_value"
    for refused, key in (
        ({**update, "operation": "create", "id": "other"}, "redacted_value"),
        ({**update, "id": "missing"}, "definition_not_found"),
        (
            {**update, "config": {**sent, "description": REDACTED}},
            "withheld_not_matched",
        ),
    ):
        assert await _refusal(call_tool, "write_definition", **refused) == key
    await _settings(
        hass,
        init_integration,
        excluded_entities=["automation.old"],
        **{CONF_WRITE_KEEP_WITHHELD: True},
    )
    assert await _refusal(call_tool, "write_definition", **update) == (
        "definition_not_found"
    )


async def test_keeps_withheld_values_of_dashboards_and_files(
    hass: HomeAssistant,
    everything: Path,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
) -> None:
    """Dashboards, panels and YAML files keep them as definitions do."""
    await _settings(hass, init_integration, **{CONF_WRITE_KEEP_WITHHELD: True})
    await call_tool(
        "write_dashboard",
        operation="create",
        fields={"url_path": "made-up", "title": "Made"},
        reason=_REASON,
    )
    card = {"type": "iframe", "url": "/local/x", "token": SECRET_VALUE}
    await call_tool(
        "write_dashboard",
        operation="save_config",
        url_path="made-up",
        config={"views": [{"cards": [card]}]},
        reason=_REASON,
    )
    sent = {"views": [{"title": "New", "cards": [{**card, "token": REDACTED}]}]}
    done = (
        await call_tool(
            "write_dashboard",
            operation="save_config",
            url_path="made-up",
            config=sent,
            reason=_REASON,
        )
    ).data
    assert done["kept_withheld"] == 1
    # Nothing saved on the default dashboard, so nothing there was withheld.
    assert (
        await _refusal(
            call_tool, "write_dashboard", operation="save_config", config=sent
        )
        == "withheld_not_matched"
    )
    assert (
        await _refusal(
            call_tool,
            "write_dashboard",
            operation="patch_config",
            url_path="made-up",
            changes=[{"path": ["views", 0, "title"], "value": REDACTED}],
        )
        == "redacted_value"
    )

    store = await async_system_store(hass)
    await store.async_set_item("home", {"password": SECRET_VALUE, "hidden": []})
    await call_tool(
        "write_dashboard",
        operation="save_config",
        url_path="home",
        config={"password": REDACTED, "hidden": ["sensor.x"]},
        reason=_REASON,
    )
    assert store.data["home"] == {"password": SECRET_VALUE, "hidden": ["sensor.x"]}

    package = everything / "packages" / "boost.yaml"
    package.write_text(
        f"input_boolean:\n  boost:\n    name: Boost\n# pin {SECRET_VALUE}\n",
        encoding="utf-8",
    )
    done = (
        await call_tool(
            "write_yaml_file",
            path="packages/boost.yaml",
            operation="update",
            content=f"input_boolean:\n  boost:\n    name: Faster\n# pin {REDACTED}\n",
            reason=_REASON,
        )
    ).data
    assert done["kept_withheld"] == 1
    assert package.read_text(encoding="utf-8").endswith(f"# pin {SECRET_VALUE}\n")
    for args, key in (
        ({"path": "packages/none.yaml", "operation": "update"}, "yaml_file_not_found"),
        (
            {"path": "packages/boost.yaml", "operation": "create"},
            "redacted_value",
        ),
    ):
        assert (
            await _refusal(
                call_tool, "write_yaml_file", content=f"# {REDACTED}\n", **args
            )
            == key
        )


async def test_checks_only_what_changes_once_allowed(
    hass: HomeAssistant,
    everything: Path,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
) -> None:
    """What the owner wrote can stay beside a change, but cannot change itself."""
    package = everything / "packages" / "owners.yaml"
    package.write_text(_OWNERS_PACKAGE, encoding="utf-8")
    owners_automation, owners_script = _OWNERS_PACKAGE.split("\nscript:\n")
    mine = (
        "  - id: mine\n"
        "    alias: Mine\n"
        "    triggers: [{trigger: event, event_type: go}]\n"
        "    actions: [{action: light.turn_on, target: {entity_id: light.x}}]\n"
    )
    my_script = "  my_script:\n    sequence: [{action: light.turn_on}]\n"
    added = f"{owners_automation}\n{mine}script:\n{owners_script}{my_script}"

    async def write(content: str) -> Any:
        return await call_tool(
            "write_yaml_file",
            path="packages/owners.yaml",
            operation="update",
            content=content,
            reason=_REASON,
            dry_run=True,
        )

    with pytest.raises(HomeAssistantError) as err:
        await write(added)
    assert err.value.translation_key == "services_not_allowed"
    report = (await call_tool("get_capabilities", sections=["writes"])).data
    assert report["writes"]["yaml_files"]["checked"].startswith("every")

    await _settings(hass, init_integration, **{CONF_WRITE_YAML_CHANGED_ONLY: True})
    report = (await call_tool("get_capabilities", sections=["writes"])).data
    assert report["writes"]["yaml_files"]["checked"].startswith("only")
    assert (await write(added)).data["dry_run"] is True
    # A new domain is all new, and checked whole.
    assert (await write(f"{_OWNERS_PACKAGE}input_boolean:\n  x:\n")).data["dry_run"]

    other_script = owners_script.replace("sensor.x", "sensor.y")
    for changed in (
        _OWNERS_PACKAGE.replace("alias: Owner's", "alias: Changed"),
        f"{owners_automation}\nscript:\n{other_script}",
    ):
        with pytest.raises(HomeAssistantError) as err:
            await write(changed)
        assert err.value.translation_key == "services_not_allowed"
