"""Tests for pointing what names old entity IDs at new ones."""

from pathlib import Path
from typing import Any
from unittest.mock import patch

import probatio
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.llm_admin_tools.const import CONF_WRITE_YAML_PATHS
from custom_components.llm_admin_tools.policy.yaml_paths import DEFAULT_YAML_PATHS
from custom_components.llm_admin_tools.queries.outside import outside_consumers
from custom_components.llm_admin_tools.tools import write_references
from homeassistant.components.energy import websocket_api as energy_websocket
from homeassistant.components.energy.data import async_get_manager
from homeassistant.components.frontend.storage import (
    async_setup_frontend_storage,
    async_system_store,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component

from .conftest import CallTool, apply_options

_REASON = "Asked for by the user in this test."
_ALL_SUBJECTS = [
    "automations",
    "scripts",
    "scenes",
    "dashboards",
    "helpers",
    "persons",
    "yaml_files",
]
_RENAMED = ("sensor", "binary_sensor", "device_tracker")
_PACKAGE = """\
# Reads sensor.old, which was renamed.
template:
  - sensor:
      - name: Copy
        state: "{{ states('sensor.old') }}"
"""


@pytest.fixture(autouse=True)
def use_temp_config(hass: HomeAssistant, tmp_path: Path) -> Path:
    """Keep the files out of the tree the tests run in."""
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text(
        "homeassistant:\n"
        "  packages: !include_dir_named packages\n"
        "automation: !include automations.yaml\n"
        "script: !include scripts.yaml\n"
        "scene: !include scenes.yaml\n",
        encoding="utf-8",
    )
    for name in ("automations.yaml", "scripts.yaml", "scenes.yaml"):
        (tmp_path / name).touch()
    (tmp_path / "packages").mkdir()
    return tmp_path


@pytest.fixture
async def everything(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """Have what the places live in running, and all of it allowed."""
    for component in (
        "websocket_api",
        "config",
        "lovelace",
        "person",
        "automation",
        "script",
        "scene",
        "template",
    ):
        assert await async_setup_component(hass, component, {})
    await async_setup_frontend_storage(hass)
    energy_websocket.async_setup(hass)
    hass.config.components.add("energy")
    for entity_id in (
        "sensor.new",
        "light.lamp",
        "device_tracker.new",
        "binary_sensor.new",
    ):
        hass.states.async_set(entity_id, "on")
    await hass.async_block_till_done()
    await apply_options(
        hass,
        init_integration,
        write_subjects=_ALL_SUBJECTS,
        allowed_services=["light"],
        write_allow_templates=True,
        **{CONF_WRITE_YAML_PATHS: list(DEFAULT_YAML_PATHS)},
    )


async def _replace(
    call_tool: CallTool, dry_run: bool = False, domains: tuple[str, ...] = ("sensor",)
) -> Any:
    replacements = {f"{domain}.old": f"{domain}.new" for domain in domains}
    return (
        await call_tool(
            "replace_references",
            replacements=replacements,
            reason=_REASON,
            dry_run=dry_run,
        )
    ).data


def _by_place(data: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(row["kind"], row["id"]): row for row in data["affects"]["places"]}


async def _refusal(call_tool: CallTool, replacements: dict[str, Any]) -> str | None:
    with pytest.raises(HomeAssistantError) as err:
        await call_tool("replace_references", replacements=replacements, reason=_REASON)
    return err.value.translation_key


@pytest.mark.usefixtures("everything")
async def test_refuses_what_is_no_rename(
    hass: HomeAssistant, init_integration: MockConfigEntry, call_tool: CallTool
) -> None:
    """Both must be entity IDs of one domain, and the new one must exist."""
    for replacements in (
        {"sensor.old": "light.lamp"},
        {"sensor.new": "sensor.new"},
        {"not an id": "sensor.new"},
    ):
        assert await _refusal(call_tool, replacements) == "replacement_invalid"
    # Its parameters say each new ID is text, so anything else is not taken.
    with pytest.raises(probatio.Invalid):
        await call_tool(
            "replace_references", replacements={"sensor.old": 5}, reason=_REASON
        )
    assert await _refusal(call_tool, {"sensor.old": "sensor.none"}) == (
        "entity_not_found"
    )
    await apply_options(
        hass,
        init_integration,
        write_subjects=_ALL_SUBJECTS,
        excluded_entities=["sensor.new"],
    )
    assert await _refusal(call_tool, {"sensor.old": "sensor.new"}) == (
        "entity_not_found"
    )
    hass.states.async_set("sensor.hidden", "1")
    await apply_options(
        hass,
        init_integration,
        write_subjects=_ALL_SUBJECTS,
        excluded_entities=["sensor.hidden"],
    )
    assert await _refusal(call_tool, {"sensor.hidden": "sensor.new"}) == (
        "entity_not_found"
    )


@pytest.mark.usefixtures("everything")
async def test_replaces_in_each_kind_of_place(
    hass: HomeAssistant, call_tool: CallTool, use_temp_config: Path
) -> None:
    """Each place changes as its own tool would change it."""
    await call_tool(
        "write_definition",
        kind="automation",
        operation="create",
        id="uses_old",
        config={
            "alias": "Uses old",
            "triggers": [{"trigger": "state", "entity_id": "sensor.old"}],
            "actions": [
                {"action": "light.turn_on", "target": {"entity_id": "light.lamp"}}
            ],
        },
        reason=_REASON,
    )
    await call_tool(
        "write_dashboard",
        operation="create",
        fields={"url_path": "made-up", "title": "Made"},
        reason=_REASON,
    )
    await call_tool(
        "write_dashboard",
        operation="save_config",
        url_path="made-up",
        config={"views": [{"cards": [{"type": "tile", "entity": "sensor.old"}]}]},
        reason=_REASON,
    )
    await (await async_system_store(hass)).async_set_item(
        "home", {"favorite_entities": ["sensor.old", "light.lamp"]}
    )
    await call_tool(
        "write_helper",
        kind="person",
        operation="create",
        fields={"name": "Jamie", "device_trackers": ["device_tracker.old"]},
        reason=_REASON,
    )
    manager = await async_get_manager(hass)
    await manager.async_update(
        {"device_consumption": [{"stat_consumption": "sensor.old"}]}
    )
    group = MockConfigEntry(
        domain="group",
        title="Both",
        options={
            "group_type": "binary_sensor",
            "name": "Both",
            "entities": ["binary_sensor.old"],
            "hide_members": False,
            "all": False,
        },
    )
    group.add_to_hass(hass)
    (use_temp_config / "packages" / "copy.yaml").write_text(_PACKAGE, encoding="utf-8")

    dry = await _replace(call_tool, dry_run=True, domains=_RENAMED)
    places = _by_place(dry)
    assert set(places) == {
        ("automation", "automation.uses_old"),
        ("dashboard", "made-up"),
        ("panel", "home"),
        ("person", "person.jamie"),
        ("energy", "preferences"),
        ("helper", group.entry_id),
        ("yaml_file", "packages/copy.yaml"),
    }
    assert places["automation", "automation.uses_old"]["changes"] == [
        {
            "path": ["triggers", 0, "entity_id"],
            "before": "sensor.old",
            "after": "sensor.new",
        }
    ]
    assert places["yaml_file", "packages/copy.yaml"]["changes"] == [
        "@@ -1,2 +1,2 @@",
        "-# Reads sensor.old, which was renamed.",
        "+# Reads sensor.new, which was renamed.",
        " template:",
        "@@ -4,2 +4,2 @@",
        "       - name: Copy",
        "-        state: \"{{ states('sensor.old') }}\"",
        "+        state: \"{{ states('sensor.new') }}\"",
    ]
    assert dry["summary"] == "replace 3 entity IDs in 7 places"
    assert (await async_system_store(hass)).data["home"]["favorite_entities"][0] == (
        "sensor.old"
    )

    done = await _replace(call_tool, domains=_RENAMED)
    assert len(done["result"]["changed"]) == 7
    assert "failed" not in done["result"]
    assert (await async_system_store(hass)).data["home"]["favorite_entities"] == [
        "sensor.new",
        "light.lamp",
    ]
    assert manager.data["device_consumption"][0]["stat_consumption"] == "sensor.new"
    assert group.options["entities"] == ["binary_sensor.new"]
    assert "sensor.new" in (use_temp_config / "packages" / "copy.yaml").read_text(
        encoding="utf-8"
    )
    left = (
        await call_tool(
            "find_references",
            targets=["sensor.old", "binary_sensor.old", "device_tracker.old"],
        )
    ).data
    assert left["items"] == []

    again = await _replace(call_tool, dry_run=True)
    assert again["affects"]["places"] == []
    assert again["warnings"] == ["Nothing that may be changed names them."]


@pytest.mark.usefixtures("everything")
async def test_says_why_a_place_stays(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    call_tool: CallTool,
    use_temp_config: Path,
) -> None:
    """A place that may not change is listed with why, and left as it is."""
    # Defined in a package, with an ID and without, so the UI can edit neither.
    (use_temp_config / "packages" / "automations.yaml").write_text(
        "automation:\n"
        "  - id: in_yaml\n"
        "    alias: In YAML\n"
        "    triggers: [{trigger: state, entity_id: sensor.old}]\n"
        "    actions: []\n"
        "  - alias: Without ID\n"
        "    triggers: [{trigger: state, entity_id: sensor.old}]\n"
        "    actions: []\n",
        encoding="utf-8",
    )
    await hass.services.async_call("automation", "reload", blocking=True)
    only_setup = MockConfigEntry(
        domain="group", data={"entities": ["sensor.old"]}, options={"name": "Old"}
    )
    only_setup.add_to_hass(hass)
    templated = MockConfigEntry(
        domain="template",
        options={"template_type": "sensor", "state": "{{ states('sensor.old') }}"},
    )
    templated.add_to_hass(hass)
    await (await async_system_store(hass)).async_set_item(
        "home", {"favorite_entities": ["sensor.old"]}
    )
    await apply_options(
        hass,
        init_integration,
        write_subjects=["automations", "helpers"],
        allowed_services=["light"],
    )
    places = _by_place(await _replace(call_tool, dry_run=True))
    assert places["automation", "automation.in_yaml"]["not_changed"] == (
        write_references._NOT_EDITABLE
    )
    assert places["automation", "automation.without_id"]["not_changed"] == (
        write_references._NOT_EDITABLE
    )
    assert places["helper", only_setup.entry_id]["not_changed"] == (
        write_references._ONLY_IN_SETUP
    )
    assert "Templates" in places["helper", templated.entry_id]["not_changed"]
    assert "dashboards" in places["panel", "home"]["not_changed"]


@pytest.mark.usefixtures("everything")
async def test_goes_on_past_a_place_that_fails(
    hass: HomeAssistant, call_tool: CallTool
) -> None:
    """A failure, or the limit of changes, leaves the rest reported, not undone."""
    store = await async_system_store(hass)
    await store.async_set_item("home", {"favorite_entities": ["sensor.old"]})
    await store.async_set_item("security", {"favorite_entities": ["sensor.old"]})
    await store.async_set_item("light", {"hidden": ["sensor.old"]})

    journal = hass.config_entries.async_entries("llm_admin_tools")[
        0
    ].runtime_data.journal
    allowed = 0

    def capacity() -> None:
        nonlocal allowed
        allowed += 1
        if allowed > 2:
            raise HomeAssistantError("too fast")

    with patch.object(journal, "require_capacity", side_effect=capacity):
        done = await _replace(call_tool)
    assert done["result"]["changed"] == [
        {"kind": "panel", "id": "home"},
        {"kind": "panel", "id": "light"},
    ]
    assert done["result"]["failed"] == [
        {"kind": "panel", "id": "security", "error": write_references._NO_TIME_LEFT}
    ]

    await store.async_set_item("home", {"favorite_entities": ["sensor.old"]})

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise HomeAssistantError("broken")

    with patch.object(
        write_references.WriteDashboardTool, "async_plan", autospec=True
    ) as planned:
        planned.return_value = write_references.WritePlan(
            summary="broken", apply=broken
        )
        done = await _replace(call_tool)
    assert done["result"]["changed"] == []
    assert [row["id"] for row in done["result"]["failed"]] == ["home", "security"]


@pytest.mark.usefixtures("everything")
async def test_leaves_places_for_a_later_call(
    hass: HomeAssistant, call_tool: CallTool
) -> None:
    """Beyond the places one call changes, the rest are counted."""
    store = await async_system_store(hass)
    await store.async_set_item("home", {"favorite_entities": ["sensor.old"]})
    await store.async_set_item("security", {"favorite_entities": ["sensor.old"]})
    with patch.object(write_references, "MAX_REPLACED_PLACES", 1):
        dry = await _replace(call_tool, dry_run=True)
    assert len(dry["affects"]["places"]) == 1
    assert dry["affects"]["places_left_for_later"] == 1


async def test_names_what_outside_may_name_old_ids(hass: HomeAssistant) -> None:
    """Integrations and add-ons that keep entity IDs elsewhere are named."""
    assert outside_consumers(hass) == []
    hass.config.components.add("influxdb")
    hass.config.components.add("hassio")
    with patch(
        "homeassistant.components.hassio.get_addons_info",
        return_value={"a0d7b954_nodered": {}, "core_ssh": {}, "appdaemon": {}},
    ):
        found = outside_consumers(hass)
    assert [item["name"] for item in found] == [
        "influxdb",
        "a0d7b954_nodered",
        "appdaemon",
    ]
    with patch("homeassistant.components.hassio.get_addons_info", return_value=None):
        assert [item["name"] for item in outside_consumers(hass)] == ["influxdb"]
