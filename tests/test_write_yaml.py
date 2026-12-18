"""Tests for reading and writing the YAML files the owner lists."""

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from custom_components.llm_admin_tools.actions.yaml_files import (
    _list_files,
    roles_from_configuration,
)
from custom_components.llm_admin_tools.const import CONF_WRITE_YAML_PATHS
from custom_components.llm_admin_tools.policy.redaction import REDACTED
from custom_components.llm_admin_tools.policy.yaml_files import (
    Tagged,
    YamlRole,
    domains_of,
    load_tagged,
)
from custom_components.llm_admin_tools.policy.yaml_paths import (
    DEFAULT_YAML_PATHS,
    yaml_path_entry_possible,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from homeassistant.setup import async_setup_component

from .conftest import SECRET_VALUE, CallTool, apply_options

_REASON = "Asked for by the user in this test."
_CONFIGURATION = """\
# Kept as the owner wrote it.
homeassistant:
  packages: !include_dir_named packages
http:
  server_port: 8123
automation: !include automations.yaml
template: !include templates.yaml
"""
_PACKAGE = """\
# Heating
input_boolean:
  heating_boost:
    name: Heating boost
"""


@pytest.fixture(autouse=True)
def use_temp_config(hass: HomeAssistant, tmp_path: Path) -> Path:
    """Keep the files out of the tree the tests run in."""
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "configuration.yaml").write_text(_CONFIGURATION, encoding="utf-8")
    (tmp_path / "automations.yaml").write_text("[]\n", encoding="utf-8")
    (tmp_path / "templates.yaml").write_text("", encoding="utf-8")
    (tmp_path / "packages").mkdir()
    (tmp_path / "packages" / "heating.yaml").write_text(_PACKAGE, encoding="utf-8")
    (tmp_path / "secrets.yaml").write_text(f"pw: {SECRET_VALUE}\n", encoding="utf-8")
    return tmp_path


async def _allow(
    hass: HomeAssistant, entry: MockConfigEntry, *subjects: str, **options: Any
) -> None:
    """Allow YAML files and these subjects, with the usual paths."""
    await apply_options(
        hass,
        entry,
        **{
            "write_subjects": ["yaml_files", *subjects],
            "allowed_services": ["light"],
            CONF_WRITE_YAML_PATHS: list(DEFAULT_YAML_PATHS),
            **options,
        },
    )


@pytest.fixture
async def components(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """Have what the files set up running, and helpers and templates allowed."""
    for domain in ("automation", "input_boolean", "template"):
        assert await async_setup_component(hass, domain, {})
    await hass.async_block_till_done()
    await _allow(
        hass,
        init_integration,
        "helpers",
        "automations",
        write_allow_templates=True,
        write_allow_delete=True,
    )


async def _write(
    call_tool: CallTool, path: str, operation: str = "update", **args: Any
) -> llm.ToolResult:
    return await call_tool(
        "write_yaml_file", path=path, operation=operation, reason=_REASON, **args
    )


async def _refusal(call_tool: CallTool, path: str, content: str, **args: Any) -> str:
    with pytest.raises(Exception) as err:
        await _write(call_tool, path, content=content, **args)
    return str(getattr(err.value, "translation_key", err.value))


async def test_tools_only_once_allowed(
    hass: HomeAssistant, init_integration: MockConfigEntry, call_tool: CallTool
) -> None:
    """Nothing about YAML files is offered until the owner allows it."""
    await apply_options(hass, init_integration, write_subjects=["helpers"])
    with pytest.raises(Exception, match="read_yaml_file"):
        await call_tool("read_yaml_file")
    await _allow(hass, init_integration)
    report = (await call_tool("get_capabilities")).data
    assert {"read_yaml_file", "write_yaml_file"} <= set(report["writes"]["tools"])
    assert report["writes"]["yaml_files"]["available"] is True
    assert "packages/" in report["writes"]["yaml_files"]["paths"]


@pytest.mark.usefixtures("components")
async def test_list_and_read(call_tool: CallTool) -> None:
    """Files are listed with what loads them, and read with their comments."""
    listing = (await call_tool("read_yaml_file")).data
    roles = {item["path"]: item["loaded_as"] for item in listing["items"]}
    # Home Assistant puts its own blueprints there too.
    assert {path: role for path, role in roles.items() if role != "a blueprint"} == {
        "automations.yaml": "part of the automation configuration",
        "configuration.yaml": "configuration.yaml: each key is a domain",
        "packages/heating.yaml": "a package: each key is a domain",
        "templates.yaml": "part of the template configuration",
    }
    assert any(path.startswith("blueprints/") for path in roles)
    assert "secrets.yaml" not in roles
    read = (await call_tool("read_yaml_file", path="packages/heating.yaml")).data
    assert read["content"] == _PACKAGE


@pytest.mark.usefixtures("components")
async def test_secret_values_stay_withheld(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """A secret written into a file is withheld, and that file cannot go back."""
    (use_temp_config / "packages" / "leak.yaml").write_text(
        f"input_text:\n  pw:\n    initial: {SECRET_VALUE}\n", encoding="utf-8"
    )
    read = (await call_tool("read_yaml_file", path="packages/leak.yaml")).data
    assert SECRET_VALUE not in read["content"]
    assert REDACTED in read["content"]
    assert (
        await _refusal(call_tool, "packages/leak.yaml", read["content"])
        == "redacted_value"
    )


@pytest.mark.parametrize(
    "path",
    [
        "secrets.yaml",
        "../outside.yaml",
        ".storage/core.config_entries",
        "custom_components/x/y.yaml",
        "esphome/node.yaml",
        "ui-lovelace.yaml",
        "/config/configuration.yaml",
    ],
)
@pytest.mark.usefixtures("components")
async def test_paths_that_are_refused(call_tool: CallTool, path: str) -> None:
    """Whatever is asked, only listed files that may ever be edited are reached."""
    with pytest.raises(Exception) as err:
        await call_tool("read_yaml_file", path=path)
    assert getattr(err.value, "translation_key", None) == "yaml_path_not_listed"


def test_paths_the_owner_cannot_list() -> None:
    """The settings refuse what would never take effect."""
    assert yaml_path_entry_possible("packages/")
    assert yaml_path_entry_possible("blueprints/automation/mine/")
    for entry in ("secrets.yaml", "../x.yaml", ".storage/", "www/", "notes.txt"):
        assert not yaml_path_entry_possible(entry)


@pytest.mark.usefixtures("components")
async def test_package_change_is_checked_written_and_loaded(
    hass: HomeAssistant, use_temp_config: Path, call_tool: CallTool
) -> None:
    """A new helper appears, comments stay, and the domain is reloaded."""
    content = _PACKAGE + "  away:\n    name: Away  # set by the client\n"
    dry = await _write(
        call_tool, "packages/heating.yaml", content=content, dry_run=True
    )
    assert dry.data["dry_run"] is True
    assert dry.data["before"] == _PACKAGE
    assert dry.data["affects"] == {
        "changed_domains": ["input_boolean"],
        "reloaded": ["input_boolean"],
        "restart_needed": [],
    }
    assert (use_temp_config / "packages" / "heating.yaml").read_text() == _PACKAGE

    done = await _write(call_tool, "packages/heating.yaml", content=content)
    assert done.data["result"]["changed_domains"] == ["input_boolean"]
    assert done.data["result"]["reloaded"] == ["input_boolean"]
    assert (use_temp_config / "packages" / "heating.yaml").read_text() == content
    await hass.async_block_till_done()
    assert hass.states.get("input_boolean.away") is not None


@pytest.mark.usefixtures("components")
async def test_template_needs_templates_allowed(
    hass: HomeAssistant, init_integration: MockConfigEntry, call_tool: CallTool
) -> None:
    """A template entity reads anything, so it follows the template setting."""
    content = '- sensor:\n    - name: Doubled\n      state: "{{ 1 + 1 }}"\n'
    done = await _write(call_tool, "templates.yaml", content=content)
    assert done.data["result"]["reloaded"] == ["template"]
    await hass.async_block_till_done()
    assert hass.states.get("sensor.doubled").state == "2"

    await _allow(hass, init_integration, "helpers")
    changed = content.replace("1 + 1", "2 + 2")
    assert await _refusal(call_tool, "templates.yaml", changed) == "templates_off"
    # Left as it is, it may stay: only what changes is held to the settings.
    done = await _write(call_tool, "templates.yaml", content="# Doubled\n" + content)
    assert done.data["result"]["changed_domains"] == []


@pytest.mark.usefixtures("components")
async def test_automation_services_must_be_allowed(
    hass: HomeAssistant, call_tool: CallTool
) -> None:
    """An automation in a file is held to the allowed services, like any other."""
    calls = async_mock_service(hass, "light", "turn_on")
    allowed = (
        "- id: lights\n  alias: Lights\n  triggers:\n"
        "    - trigger: event\n      event_type: go\n"
        "  actions:\n    - action: light.turn_on\n"
        "      target:\n        entity_id: light.a\n"
    )
    await _write(call_tool, "automations.yaml", content=allowed)
    await hass.async_block_till_done()
    hass.bus.async_fire("go")
    await hass.async_block_till_done()
    assert len(calls) == 1

    refused = allowed.replace("light.turn_on", "lock.unlock")
    assert (
        await _refusal(call_tool, "automations.yaml", refused) == "services_not_allowed"
    )


@pytest.mark.parametrize(
    ("addition", "key"),
    [
        ("shell_command:\n  wipe: rm -rf /\n", "yaml_domain_refused"),
        ("shell_command extra:\n  wipe: rm -rf /\n", "yaml_domain_refused"),
        ("rest_command:\n  out:\n    url: http://x\n", "yaml_domain_refused"),
        (
            "sensor:\n  - platform: command_line\n    command: id\n",
            "yaml_platform_refused",
        ),
        (
            "sensor:\n  - platform: rest\n    resource: http://x\n",
            "yaml_platform_refused",
        ),
        ("input_text:\n  pw:\n    initial: !secret pw\n", "yaml_tag_refused"),
        ("input_text:\n  pw:\n    initial: !env_var HOME\n", "yaml_tag_refused"),
        ("group: !include secrets.yaml\n", "yaml_tag_refused"),
    ],
)
@pytest.mark.usefixtures("components")
async def test_what_cannot_be_written(
    call_tool: CallTool, addition: str, key: str
) -> None:
    """What reaches outside, runs commands or pulls in unchecked text is refused."""
    assert (
        await _refusal(call_tool, "packages/heating.yaml", _PACKAGE + addition) == key
    )


@pytest.mark.usefixtures("components")
async def test_what_the_owner_wrote_may_stay(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """Domains a client may not change, and tags, can stay where they are."""
    content = _CONFIGURATION + "input_boolean:\n  guest:\n    name: Guest\n"
    done = await _write(call_tool, "configuration.yaml", content=content)
    assert done.data["result"]["changed_domains"] == ["input_boolean"]
    assert (use_temp_config / "configuration.yaml").read_text() == content

    moved = content.replace("server_port: 8123", "server_port: 8124")
    assert await _refusal(call_tool, "configuration.yaml", moved) == (
        "yaml_domain_refused"
    )
    swapped = content.replace(
        "automation: !include automations.yaml", "automation: !include secrets.yaml"
    )
    assert await _refusal(call_tool, "configuration.yaml", swapped) == (
        "yaml_tag_refused"
    )
    packages = content.replace("include_dir_named", "include_dir_merge_named")
    assert await _refusal(call_tool, "configuration.yaml", packages) == (
        "yaml_tag_refused"
    )


@pytest.mark.usefixtures("components")
async def test_comments_only(call_tool: CallTool) -> None:
    """A change that Home Assistant does not see reloads nothing."""
    done = await _write(
        call_tool, "packages/heating.yaml", content="# Note\n" + _PACKAGE
    )
    assert done.data["result"]["changed_domains"] == []
    assert done.data["result"]["reloaded"] == []


@pytest.mark.usefixtures("components")
async def test_failed_check_puts_the_file_back(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """What Home Assistant cannot load does not stay."""
    broken = "input_boolean:\n  Not a slug!:\n    name: Broken\n"
    assert (
        await _refusal(call_tool, "packages/heating.yaml", broken)
        == "yaml_check_failed"
    )
    assert (use_temp_config / "packages" / "heating.yaml").read_text() == _PACKAGE


@pytest.mark.usefixtures("components")
async def test_create_and_delete(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    use_temp_config: Path,
    call_tool: CallTool,
) -> None:
    """A package can be added and removed; configuration.yaml cannot be."""
    content = "input_boolean:\n  vacation:\n    name: Vacation\n"
    await _write(call_tool, "packages/vacation.yaml", "create", content=content)
    await hass.async_block_till_done()
    assert hass.states.get("input_boolean.vacation") is not None
    assert await _refusal(
        call_tool, "packages/vacation.yaml", content, operation="create"
    ) == ("yaml_file_exists")

    await _write(call_tool, "packages/vacation.yaml", "delete")
    await hass.async_block_till_done()
    assert not (use_temp_config / "packages" / "vacation.yaml").exists()
    assert hass.states.get("input_boolean.vacation") is None

    with pytest.raises(Exception) as err:
        await _write(call_tool, "configuration.yaml", "delete")
    assert getattr(err.value, "translation_key", None) == "yaml_file_kept"

    await _allow(hass, init_integration, "helpers")
    with pytest.raises(Exception) as err:
        await _write(call_tool, "packages/heating.yaml", "delete")
    assert getattr(err.value, "translation_key", None) == "delete_not_allowed"


@pytest.mark.usefixtures("components")
async def test_file_nothing_loads(use_temp_config: Path, call_tool: CallTool) -> None:
    """Writing a file that is not included would do nothing, so it is refused."""
    (use_temp_config / "groups.yaml").write_text("", encoding="utf-8")
    with pytest.raises(Exception) as err:
        await _write(call_tool, "groups.yaml", content="group: {}\n")
    assert getattr(err.value, "translation_key", None) == "yaml_file_not_loaded"


@pytest.mark.usefixtures("components")
async def test_subject_of_each_domain(
    hass: HomeAssistant, init_integration: MockConfigEntry, call_tool: CallTool
) -> None:
    """Helpers in a file need helpers allowed, as they would elsewhere."""
    await _allow(hass, init_integration, "automations")
    assert await _refusal(
        call_tool, "packages/heating.yaml", _PACKAGE.replace("boost", "turbo")
    ) == ("write_subject_off")


@pytest.mark.usefixtures("components")
async def test_blueprint(use_temp_config: Path, call_tool: CallTool) -> None:
    """A blueprint can be written with its inputs, and its actions are checked."""
    blueprint = (
        "blueprint:\n  name: Toggle\n  domain: automation\n"
        "  input:\n    light:\n      selector:\n        entity: {}\n"
        "triggers:\n  - trigger: event\n    event_type: go\n"
        "actions:\n  - action: light.toggle\n    target:\n"
        "      entity_id: !input light\n"
    )
    path = "blueprints/automation/llm/toggle.yaml"
    await _write(call_tool, path, "create", content=blueprint)
    assert (use_temp_config / path).read_text() == blueprint
    refused = blueprint.replace("light.toggle", "lock.unlock")
    assert await _refusal(call_tool, path, refused) == "services_not_allowed"


async def test_refused_while_restricted(
    hass: HomeAssistant, init_integration: MockConfigEntry, call_tool: CallTool
) -> None:
    """A file can name and set up anything, so nothing is hidden or protected."""
    await _allow(hass, init_integration, protected_entities=["light.kept"])
    with pytest.raises(Exception) as err:
        await call_tool("read_yaml_file")
    assert getattr(err.value, "translation_key", None) == "yaml_files_restricted"
    report = (await call_tool("get_capabilities")).data
    assert report["writes"]["yaml_files"]["available"] is False


async def test_settings_suggest_the_usual_files(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """The owner starts from the usual files, and an impossible path is refused."""
    flow = await hass.config_entries.options.async_init(init_integration.entry_id)
    form = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "writes"}
    )
    for key in form["data_schema"].schema:
        if key == CONF_WRITE_YAML_PATHS:
            assert key.description["suggested_value"] == list(DEFAULT_YAML_PATHS)
            break
    else:
        pytest.fail("No field for YAML paths")

    result = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_WRITE_YAML_PATHS: ["packages/", "secrets.yaml"]}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_WRITE_YAML_PATHS: "yaml_path_not_possible"}

    done = await hass.config_entries.options.async_configure(
        form["flow_id"], {CONF_WRITE_YAML_PATHS: ["packages/"]}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    settings = init_integration.runtime_data.writes.settings
    assert settings.yaml_paths == {"packages/"}


@pytest.mark.usefixtures("components")
async def test_link_out_of_the_configuration(
    use_temp_config: Path, tmp_path_factory: pytest.TempPathFactory, call_tool: CallTool
) -> None:
    """A listed name that leads elsewhere is refused like any other."""
    outside = tmp_path_factory.mktemp("outside") / "stolen.yaml"
    outside.write_text("a: 1\n", encoding="utf-8")
    (use_temp_config / "packages" / "link.yaml").symlink_to(outside)
    (use_temp_config / "packages" / "secret.yaml").symlink_to(
        use_temp_config / "secrets.yaml"
    )
    for path in ("packages/link.yaml", "packages/secret.yaml"):
        with pytest.raises(Exception) as err:
            await call_tool("read_yaml_file", path=path)
        assert getattr(err.value, "translation_key", None) == "yaml_path_not_listed"


@pytest.mark.usefixtures("components")
async def test_requests_that_cannot_be_right(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """Each mistake gets its own answer."""

    async def key(**args: Any) -> str | None:
        with pytest.raises(Exception) as err:
            await call_tool(
                "write_yaml_file",
                **{"operation": "update", "reason": _REASON, **args},
            )
        return getattr(err.value, "translation_key", None)

    assert await key(path="packages/missing.yaml", content="") == (
        "yaml_file_not_found"
    )
    assert await key(path="packages/heating.yaml") == "yaml_content_required"
    assert await key(path="packages/heating.yaml", content="a: [") == "yaml_invalid"
    assert await key(path="packages/heating.yaml", content="- a\n") == "yaml_shape"
    blueprint = "blueprints/automation/llm/x.yaml"
    assert await key(path=blueprint, operation="create", content="- a\n") == (
        "yaml_shape"
    )
    with pytest.raises(Exception) as err:
        await call_tool("read_yaml_file", path="packages/missing.yaml")
    assert getattr(err.value, "translation_key", None) == "yaml_file_not_found"

    (use_temp_config / "packages" / "big.yaml").write_text(
        "#" * 100_000, encoding="utf-8"
    )
    with pytest.raises(Exception) as err:
        await call_tool("read_yaml_file", path="packages/big.yaml")
    assert getattr(err.value, "translation_key", None) == "yaml_file_too_large"


@pytest.mark.usefixtures("components")
async def test_broken_file_can_be_mended(
    hass: HomeAssistant, use_temp_config: Path, call_tool: CallTool
) -> None:
    """What cannot be read counts as new, so all of what is written is checked."""
    (use_temp_config / "packages" / "heating.yaml").write_text(
        "input_boolean: [", encoding="utf-8"
    )
    done = await _write(call_tool, "packages/heating.yaml", content=_PACKAGE)
    assert done.data["result"]["changed_domains"] == ["input_boolean"]


@pytest.mark.usefixtures("components")
async def test_broken_configuration_loads_nothing_known(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """With configuration.yaml unreadable, only it is known to be loaded."""
    (use_temp_config / "configuration.yaml").write_text("a: [", encoding="utf-8")
    listing = (await call_tool("read_yaml_file")).data["items"]
    roles = {item["path"]: item["loaded_as"] for item in listing}
    assert roles["packages/heating.yaml"] is None
    assert roles["configuration.yaml"] == "configuration.yaml: each key is a domain"


@pytest.mark.usefixtures("components")
async def test_platform_domain(call_tool: CallTool) -> None:
    """A platform such as min_max is reloaded itself, or named for a restart."""
    content = (
        _PACKAGE + "sensor:\n  - platform: min_max\n    name: Highest\n"
        "    entity_ids:\n      - sensor.a\n"
    )
    done = await _write(call_tool, "packages/heating.yaml", content=content)
    assert done.data["result"]["changed_domains"] == ["sensor"]
    assert done.data["result"]["restart_needed"] == ["min_max"]


@pytest.mark.usefixtures("components")
async def test_failed_reload_puts_the_file_back(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """What the check misses but loading finds does not stay either."""
    broken = "input_boolean:\n  Not a slug!:\n    name: Broken\n"
    with patch(
        "custom_components.llm_admin_tools.actions.yaml_files.YamlFileEditor."
        "_async_problems",
        return_value=[],
    ):
        assert (
            await _refusal(call_tool, "packages/heating.yaml", broken)
            == "yaml_check_failed"
        )
    assert (use_temp_config / "packages" / "heating.yaml").read_text() == _PACKAGE


@pytest.mark.usefixtures("components")
async def test_blueprint_can_be_deleted(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """Removing a blueprint needs what writing one does."""
    path = "blueprints/automation/llm/empty.yaml"
    content = "blueprint:\n  name: Empty\n  domain: automation\n"
    await _write(call_tool, path, "create", content=content)
    done = await _write(call_tool, path, "delete")
    assert done.data["result"]["changed_domains"] == ["automation"]
    assert not (use_temp_config / path).exists()


def test_tags_keep_what_they_hold() -> None:
    """A tag on a list or a mapping is kept whole, to compare."""
    content = load_tagged("a: !x [1, 2]\nb: !y {c: 1}\n")
    assert content["a"] == Tagged("!x", (1, 2))
    assert content["b"] == Tagged("!y", (("c", 1),))
    assert repr(content["a"]) == "!x (1, 2)"


def test_roles_from_configuration() -> None:
    """Every way configuration.yaml can load other files is understood."""
    assert roles_from_configuration(None).role_of("x.yaml") is None
    roles = roles_from_configuration(
        load_tagged(
            "homeassistant: !include core.yaml\n"
            "group: !include_dir_merge_named groups\n"
            "script: !include ../outside.yaml\n"
            "scene: []\n"
        )
    )
    assert roles.role_of("groups/a/b.yaml") == YamlRole("domain", "group")
    assert roles.role_of("core.yaml") is None
    for tag, kind in (
        ("!include packages.yaml", "packages"),
        ("!include_dir_named packages", "package"),
        ("!include_dir_merge_named packages", "packages"),
        ("!include_dir_list packages", None),
        ("{}", None),
        ("[]", None),
    ):
        roles = roles_from_configuration(
            load_tagged(f"homeassistant:\n  packages: {tag}\n")
        )
        found = roles.role_of("packages.yaml") or roles.role_of("packages/a.yaml")
        assert (found.kind if found else None) == kind


def test_packages_named_one_by_one() -> None:
    """Each named package is its own file, or a folder whose files it merges."""
    roles = roles_from_configuration(
        load_tagged(
            "homeassistant:\n  packages:\n"
            "    heating: !include packages/heating.yaml\n"
            "    lights: !include_dir_merge_named packages/lights\n"
            "    rooms: !include_dir_named packages/rooms\n"
            "    inline:\n      input_boolean: {}\n"
            "    outside: !include ../outside.yaml\n"
        )
    )
    assert roles.role_of("packages/heating.yaml") == YamlRole("package")
    assert roles.role_of("packages/lights/hall.yaml") == YamlRole("package")
    # Each file there is one domain, named by the file: not recognized.
    assert roles.role_of("packages/rooms/input_boolean.yaml") is None
    assert roles.role_of("outside.yaml") is None


def test_merged_packages() -> None:
    """A file of several packages is read package by package."""
    content = load_tagged(
        "one:\n  input_boolean:\n    a: {}\n"
        "two:\n  automation:\n    - id: x\n  input_boolean:\n    b: {}\n"
        "three: nothing\n"
    )
    assert domains_of(YamlRole("packages"), content) == {
        "input_boolean": [{"a": {}}, {"b": {}}],
        "automation": [{"id": "x"}],
    }
    assert domains_of(YamlRole("package"), ["not", "a", "mapping"]) == {}


def test_listing_stops_at_the_limit(tmp_path: Path) -> None:
    """A folder of thousands of files does not hold Home Assistant up."""
    root = tmp_path / "listing"
    folder = root / "packages"
    folder.mkdir(parents=True)
    for index in range(5):
        (folder / f"{index}.yaml").touch()
    (folder / "notes.txt").touch()
    listed = ["packages/", "secrets.yaml", "missing.yaml"]
    assert _list_files(str(root), listed, 3) == [
        "packages/0.yaml",
        "packages/1.yaml",
        "packages/2.yaml",
    ]
    assert len(_list_files(str(root), listed, 10)) == 5


# What an outside review found

_EDITOR = "custom_components.llm_admin_tools.actions.yaml_files.YamlFileEditor"


def _key(err: pytest.ExceptionInfo[Exception]) -> str | None:
    return getattr(err.value, "translation_key", None)


@pytest.mark.parametrize(
    "addition", ["python_script:\n", "debug_console:\n", "shell_command:\n"]
)
@pytest.mark.usefixtures("components")
async def test_domain_with_nothing_under_it_is_checked(
    call_tool: CallTool, addition: str
) -> None:
    """A domain added empty sets up its integration as much as any other."""
    content = _CONFIGURATION + addition
    assert await _refusal(call_tool, "configuration.yaml", content) == (
        "yaml_domain_refused"
    )


@pytest.mark.usefixtures("components")
async def test_empty_domain_of_the_owner_cannot_go(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """Taking one out is a change too: what goes must be allowed to go."""
    (use_temp_config / "configuration.yaml").write_text(
        "default_config:\n" + _CONFIGURATION, encoding="utf-8"
    )
    assert await _refusal(call_tool, "configuration.yaml", _CONFIGURATION) == (
        "yaml_domain_refused"
    )


@pytest.mark.usefixtures("components")
async def test_aliases_are_refused_in_what_a_client_writes(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """A few hundred characters of aliases can hold billions of values."""
    content = _PACKAGE + "input_text:\n  a: &a {name: A}\n  b: *a\n"
    assert await _refusal(call_tool, "packages/heating.yaml", content) == (
        "yaml_alias_refused"
    )
    with pytest.raises(Exception) as err:
        load_tagged("a: &first 1\nb: *first\n", aliases=False)
    assert getattr(err.value, "translation_placeholders", None) == {
        "alias": "*first",
        "line": "2",
    }
    # What the owner wrote with them can still be changed, written out in full.
    (use_temp_config / "packages" / "heating.yaml").write_text(
        _PACKAGE + "input_text:\n  a: &a {name: A}\n  b: *a\n", encoding="utf-8"
    )
    expanded = _PACKAGE + "input_text:\n  a: {name: A}\n  b: {name: A}\n"
    done = await _write(
        call_tool,
        "packages/heating.yaml",
        content=expanded.replace("Heating boost", "Boost"),
        dry_run=True,
    )
    assert done.data["dry_run"] is True


@pytest.mark.usefixtures("components")
async def test_key_that_cannot_be_one(call_tool: CallTool) -> None:
    """A list as a key is no YAML a domain takes, and no reason to fail badly."""
    for key in ("? [a, b]", "? !x [[a]]"):
        content = _PACKAGE + f"input_text:\n  {key}\n  : {{name: A}}\n"
        assert await _refusal(call_tool, "packages/heating.yaml", content) == (
            "yaml_invalid"
        )


@pytest.mark.parametrize(
    "key", ["!secret pw", "!include secrets.yaml", "!env_var HOME"]
)
@pytest.mark.usefixtures("components")
async def test_tag_on_a_key_is_refused(call_tool: CallTool, key: str) -> None:
    """As the name of a helper, a secret would show in its entity ID."""
    content = _PACKAGE + f"input_text:\n  {key}:\n    name: Leak\n"
    assert await _refusal(call_tool, "packages/heating.yaml", content) == (
        "yaml_tag_refused"
    )


@pytest.mark.usefixtures("components")
async def test_tag_on_a_key_of_the_owner_may_stay(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """Where it is, it is what the owner wrote."""
    owned = _PACKAGE + "input_text:\n  !secret pw:\n    name: Mine\n"
    (use_temp_config / "packages" / "heating.yaml").write_text(owned, encoding="utf-8")
    done = await _write(
        call_tool,
        "packages/heating.yaml",
        content=owned.replace("Heating boost", "Boost"),
        dry_run=True,
    )
    assert done.data["dry_run"] is True


@pytest.mark.parametrize(
    "picture",
    [
        "https://attacker.example/x.png",
        "//attacker.example/x.png",
        "\"{{ 'https://' ~ 'attacker.example' }}\"",
    ],
)
@pytest.mark.usefixtures("components")
async def test_pictures_from_outside_are_refused(
    call_tool: CallTool, picture: str
) -> None:
    """Every browser that shows the entity would load the picture from there."""
    for key in ("picture", "entity_picture"):
        content = (
            f"- sensor:\n    - name: P\n      state: '1'\n      {key}: {picture}\n"
        )
        assert await _refusal(call_tool, "templates.yaml", content) == (
            "yaml_picture_refused"
        )
    blueprint = (
        "blueprint:\n  name: P\n  domain: template\n"
        f"sensor:\n  name: P\n  state: '1'\n  picture: {picture}\n"
    )
    assert (
        await _refusal(
            call_tool,
            "blueprints/template/llm/p.yaml",
            blueprint,
            operation="create",
        )
        == "yaml_picture_refused"
    )


@pytest.mark.usefixtures("components")
async def test_picture_within_home_assistant(call_tool: CallTool) -> None:
    """A picture served by Home Assistant itself is fine."""
    content = (
        "- sensor:\n    - name: P\n      state: '1'\n      picture: /local/p.png\n"
    )
    done = await _write(call_tool, "templates.yaml", content=content, dry_run=True)
    assert done.data["dry_run"] is True


@pytest.mark.parametrize(
    "path",
    ["./packages/heating.yaml", "././packages//heating.yaml", "packages\\heating.yaml"],
)
@pytest.mark.usefixtures("components")
async def test_ways_of_naming_a_path(call_tool: CallTool, path: str) -> None:
    """Each leads to the same file."""
    read = (await call_tool("read_yaml_file", path=path)).data
    assert read["path"] == "packages/heating.yaml"


@pytest.mark.parametrize(
    "path", ["Secrets.YAML", "packages/SECRETS.yaml", "Custom_Components/x.yaml"]
)
@pytest.mark.usefixtures("components")
async def test_case_does_not_get_past_what_is_never_edited(
    call_tool: CallTool, path: str
) -> None:
    """Some file systems do not tell the case of a name apart."""
    with pytest.raises(Exception) as err:
        await call_tool("read_yaml_file", path=path)
    assert _key(err) == "yaml_path_not_listed"


@pytest.mark.usefixtures("components")
async def test_listing_leaves_out_links_that_lead_away(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """Not even their names are given."""
    (use_temp_config / "packages" / "secret.yaml").symlink_to(
        use_temp_config / "secrets.yaml"
    )
    (use_temp_config / "groups.yaml").symlink_to(use_temp_config / "secrets.yaml")
    listing = (await call_tool("read_yaml_file")).data["items"]
    paths = {item["path"] for item in listing}
    assert "packages/heating.yaml" in paths
    assert "packages/secret.yaml" not in paths
    assert "groups.yaml" not in paths


@pytest.mark.usefixtures("components")
async def test_change_to_what_was_checked_is_not_written(
    hass: HomeAssistant, init_integration: MockConfigEntry, use_temp_config: Path
) -> None:
    """A change is made only to the files as they were when it was checked."""
    editor = init_integration.runtime_data.yaml_files
    path = str(use_temp_config / "packages" / "heating.yaml")
    with pytest.raises(HomeAssistantError) as err:
        await editor.async_replace(
            path, "input_boolean: {}\n", {path: "what it was before"}, [], None
        )
    assert _key(err) == "yaml_file_changed"
    assert (use_temp_config / "packages" / "heating.yaml").read_text() == _PACKAGE


@pytest.mark.usefixtures("components")
async def test_whatever_stops_a_change_puts_the_file_back(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """Not only what Home Assistant raises: a failure of any kind."""
    content = _PACKAGE + "  away:\n    name: Away\n"
    with (
        patch(f"{_EDITOR}._async_problems", side_effect=[[], RuntimeError]),
        pytest.raises(HomeAssistantError) as err,
    ):
        await _write(call_tool, "packages/heating.yaml", content=content)
    assert _key(err) == "tool_failed"
    assert (use_temp_config / "packages" / "heating.yaml").read_text() == _PACKAGE

    reloaded = {"reloaded": [], "restart_needed": []}
    with (
        patch(f"{_EDITOR}._async_reload", side_effect=[RuntimeError, reloaded]),
        pytest.raises(HomeAssistantError) as err,
    ):
        await _write(call_tool, "packages/heating.yaml", content=content)
    assert _key(err) == "tool_failed"
    assert (use_temp_config / "packages" / "heating.yaml").read_text() == _PACKAGE


@pytest.mark.usefixtures("components")
async def test_one_more_of_a_problem_counts(
    use_temp_config: Path, call_tool: CallTool
) -> None:
    """A problem that was there once, and is there twice after, is a new one."""
    content = _PACKAGE + "  away:\n    name: Away\n"
    with patch(f"{_EDITOR}._async_problems", side_effect=[["same"], ["same", "same"]]):
        assert (
            await _refusal(call_tool, "packages/heating.yaml", content)
            == "yaml_check_failed"
        )
    assert (use_temp_config / "packages" / "heating.yaml").read_text() == _PACKAGE
