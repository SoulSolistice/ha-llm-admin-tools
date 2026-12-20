"""Tests for changing part of a file or configuration, and for what a change shows."""

from pathlib import Path
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.llm_admin_tools.const import CONF_WRITE_YAML_PATHS
from custom_components.llm_admin_tools.policy.patching import (
    apply_patch,
    apply_text_edits,
)
from custom_components.llm_admin_tools.policy.redaction import REDACTED, Redactor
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


def _scrub(text: str) -> str:
    return text.replace("SECRET", REDACTED)


def _edit_refusal(text: str, *edits: tuple[str, str]) -> str | None:
    with pytest.raises(HomeAssistantError) as err:
        apply_text_edits(
            text, [{"old_text": old, "new_text": new} for old, new in edits], _scrub
        )
    return err.value.translation_key


def test_text_edits_change_only_lines_shown_as_they_are() -> None:
    """Edits are found in what a client was shown, and keep what was withheld."""
    text = "a: 1\npassword: SECRET\nb: 2\nc: 3\n"
    assert apply_text_edits(
        text,
        [
            {"old_text": "a: 1", "new_text": "a: 10"},
            # Across lines, up to and with the line break.
            {"old_text": "b: 2\nc", "new_text": "b: 20\nd: 4\nc"},
            {"old_text": "c: 3\n", "new_text": "c: 30\n"},
        ],
        _scrub,
    ) == ("a: 10\npassword: SECRET\nb: 20\nd: 4\nc: 30\n")
    assert _edit_refusal(text, ("missing", "x")) == "edit_not_found"
    assert _edit_refusal(text, (": ", "x")) == "edit_not_unique"
    assert _edit_refusal(text, (f"password: {REDACTED}", "x")) == (
        "edit_touches_withheld"
    )
    assert _edit_refusal(text, ("1\npass", "x")) == "edit_touches_withheld"
    # A line an edit makes is withheld as it is shown from then on.
    assert _edit_refusal(text, ("a: 1", "a: SECRET"), ("a: SECRET", "a: 2")) == (
        "edit_not_found"
    )
    long = "x" * 100
    with pytest.raises(HomeAssistantError) as err:
        apply_text_edits(text, [{"old_text": long, "new_text": ""}], _scrub)
    assert err.value.translation_placeholders == {"text": f"{'x' * 57}..."}


def test_text_edits_refuse_a_value_withheld_across_lines() -> None:
    """Where the lines would not show what the whole text shows, nothing is edited."""

    def across(text: str) -> str:
        return text.replace("A\nB", REDACTED)

    with pytest.raises(HomeAssistantError) as err:
        apply_text_edits("x\nA\nB\n", [{"old_text": "x", "new_text": "y"}], across)
    assert err.value.translation_key == "edit_withheld_unclear"


def _patch(config: Any, *changes: dict[str, Any]) -> Any:
    return apply_patch(
        config,
        [{"remove": False, **change} for change in changes],
        Redactor([SECRET_VALUE]),
    )


def _patch_refusal(config: Any, *changes: dict[str, Any]) -> str | None:
    with pytest.raises(HomeAssistantError) as err:
        _patch(config, *changes)
    return err.value.translation_key


def test_patch_sets_and_removes_values_a_client_could_see() -> None:
    """A path of keys and positions leads to each value that changes."""
    config = {"alias": "Old", "items": [1, 2], "webhook_id": "kept", "more": {"a": 1}}
    assert _patch(
        config,
        {"path": ["alias"], "value": "New"},
        {"path": ["items", 0], "value": 10},
        {"path": ["items", 2], "value": 3},
        {"path": ["more", "b"], "value": 2},
        {"path": ["more", "a"], "remove": True},
        {"path": ["items", 1], "remove": True},
        # A withheld value can be replaced, which tells nothing about it.
        {"path": ["webhook_id"], "value": "new"},
    ) == {"alias": "New", "items": [10, 3], "webhook_id": "new", "more": {"b": 2}}
    assert config["alias"] == "Old"

    assert _patch_refusal(config, {"path": ["alias"]}) == "patch_value_required"
    for path in (
        ["missing", "a"],
        ["items", 5, "a"],
        ["items", "a"],
        ["alias", "a"],
        ["webhook_id", "a"],
        ["items", 3],
        ["more", 1],
    ):
        assert _patch_refusal(config, {"path": path, "value": 1}) == (
            "patch_path_invalid"
        ), path
    assert _patch_refusal(config, {"path": ["gone"], "remove": True}) == (
        "patch_path_invalid"
    )
    assert _patch_refusal(config, {"path": ["items", 2], "remove": True}) == (
        "patch_path_invalid"
    )
    # A mapping with a key a client was not shown can only be guessed at.
    hidden = {"outer": {f"key_{SECRET_VALUE}": 1, "plain": 2}}
    assert _patch_refusal(hidden, {"path": ["outer", "plain"], "value": 3}) == (
        "patch_path_invalid"
    )


@pytest.fixture
async def everything(
    hass: HomeAssistant, init_integration: MockConfigEntry, tmp_path: Path
) -> Path:
    """Have files, dashboards, panels and automations, and all of them allowed."""
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text(
        "homeassistant:\n"
        "  packages: !include_dir_named packages\n"
        "automation: !include automations.yaml\n",
        encoding="utf-8",
    )
    (tmp_path / "automations.yaml").write_text("[]\n", encoding="utf-8")
    (tmp_path / "packages").mkdir()
    for component in (
        "websocket_api",
        "config",
        "lovelace",
        "automation",
        "input_boolean",
    ):
        assert await async_setup_component(hass, component, {})
    await async_setup_frontend_storage(hass)
    await hass.async_block_till_done()
    await apply_options(
        hass,
        init_integration,
        write_subjects=["yaml_files", "helpers", "dashboards", "automations"],
        allowed_services=["light"],
        **{CONF_WRITE_YAML_PATHS: list(DEFAULT_YAML_PATHS)},
    )
    return tmp_path


async def test_edits_a_yaml_file_around_what_is_withheld(
    everything: Path, call_tool: CallTool
) -> None:
    """The line with a withheld value stays, and the change is shown by line."""
    package = everything / "packages" / "boost.yaml"
    package.write_text(
        f"input_boolean:\n  boost:\n    name: Boost\n    # pin {SECRET_VALUE}\n",
        encoding="utf-8",
    )
    done = (
        await call_tool(
            "write_yaml_file",
            path="packages/boost.yaml",
            operation="edit",
            edits=[{"old_text": "name: Boost", "new_text": "name: Faster"}],
            reason=_REASON,
        )
    ).data
    assert done["diff"]["changes"] == [
        "@@ -2,3 +2,3 @@",
        "   boost:",
        "-    name: Boost",
        "+    name: Faster",
        f"     # pin {REDACTED}",
    ]
    # The client has the rest of the file, so it is not sent back with every edit.
    assert "before" not in done
    assert package.read_text(encoding="utf-8").endswith(f"# pin {SECRET_VALUE}\n")

    with pytest.raises(HomeAssistantError) as err:
        await call_tool(
            "write_yaml_file",
            path="packages/boost.yaml",
            operation="edit",
            reason=_REASON,
        )
    assert err.value.translation_key == "yaml_edits_required"


async def test_patches_a_dashboard_and_a_panel(
    hass: HomeAssistant, everything: Path, call_tool: CallTool
) -> None:
    """Only the values at the paths change, and the change is shown by path."""
    await call_tool(
        "write_dashboard",
        operation="create",
        fields={"url_path": "made-up", "title": "Made"},
        reason=_REASON,
    )

    async def patch(url_path: str, **args: Any) -> Any:
        return (
            await call_tool(
                "write_dashboard",
                operation="patch_config",
                url_path=url_path,
                reason=_REASON,
                **args,
            )
        ).data

    with pytest.raises(HomeAssistantError) as err:
        await patch("made-up", changes=[{"path": ["title"], "value": "X"}])
    assert err.value.translation_key == "patch_nothing_saved"
    await call_tool(
        "write_dashboard",
        operation="save_config",
        url_path="made-up",
        config={"views": [{"title": "One"}]},
        reason=_REASON,
    )
    done = await patch(
        "made-up", changes=[{"path": ["views", 0, "title"], "value": "Two"}]
    )
    assert done["diff"] == {
        "changes": [{"path": ["views", 0, "title"], "before": "One", "after": "Two"}]
    }
    assert "before" not in done
    with pytest.raises(HomeAssistantError) as err:
        await patch("made-up")
    assert err.value.translation_key == "patch_changes_required"

    await (await async_system_store(hass)).async_set_item(
        "home", {"favorite_entities": ["sensor.old"]}
    )
    await patch(
        "home", changes=[{"path": ["favorite_entities", 0], "value": "sensor.new"}]
    )
    store = await async_system_store(hass)
    assert store.data["home"] == {"favorite_entities": ["sensor.new"]}


async def test_patches_an_automation_keeping_what_is_withheld(
    hass: HomeAssistant, everything: Path, call_tool: CallTool
) -> None:
    """A withheld value stays where it is, and no diff shows it."""
    config = {
        "alias": "Old",
        "triggers": [{"trigger": "event", "event_type": "go"}],
        "actions": [
            {"action": "light.turn_on", "data": {"token": SECRET_VALUE}},
        ],
    }
    await call_tool(
        "write_definition",
        kind="automation",
        operation="create",
        id="patched",
        config=config,
        reason=_REASON,
    )

    async def patch(**args: Any) -> Any:
        return (
            await call_tool(
                "write_definition",
                kind="automation",
                operation="patch",
                id="patched",
                reason=_REASON,
                **args,
            )
        ).data

    done = await patch(changes=[{"path": ["alias"], "value": "New"}])
    assert done["diff"] == {
        "changes": [{"path": ["alias"], "before": "Old", "after": "New"}]
    }
    assert "before" not in done
    # Replacing the whole of it still gives what was there, to undo it with.
    replaced = (
        await call_tool(
            "write_definition",
            kind="automation",
            operation="update",
            id="patched",
            config={**config, "alias": "New"},
            reason=_REASON,
            dry_run=True,
        )
    ).data
    assert replaced["before"]["alias"] == "New"
    stored = (everything / "automations.yaml").read_text(encoding="utf-8")
    assert SECRET_VALUE in stored
    assert "New" in stored

    # A withheld value that changes is not shown changing, either.
    done = await patch(
        changes=[{"path": ["actions", 0, "data", "token"], "value": "other-value"}]
    )
    assert done["diff"] == {"changes": []}

    with pytest.raises(HomeAssistantError) as err:
        await patch()
    assert err.value.translation_key == "patch_changes_required"
