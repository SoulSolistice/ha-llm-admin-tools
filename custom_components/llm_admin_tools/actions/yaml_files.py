"""Read and change the YAML files the owner lists, as a person would by hand.

A file is written as the client gives it, comments and all. Home Assistant then checks
the whole configuration, as Check configuration in the UI does, and the file goes back
to what it was if that finds a problem that was not there before. Only then is what
changed reloaded.
"""

import asyncio
from collections import Counter
from collections.abc import Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
import os
from pathlib import PurePosixPath
from typing import Any

from homeassistant.const import SERVICE_RELOAD
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.check_config import async_check_ha_config_file
from homeassistant.util.file import write_utf8_file_atomic

from ..errors import invalid_input
from ..policy.limits import MAX_YAML_CHECK_ERRORS, MAX_YAML_FILES_LISTED
from ..policy.yaml_files import Tagged, YamlRole, load_tagged
from ..policy.yaml_paths import (
    BLUEPRINTS_FOLDER,
    CONFIGURATION_FILE,
    YAML_SUFFIXES,
    normalize_yaml_path,
    path_listed,
    real_path_allowed,
    yaml_path_entry_possible,
)

_INCLUDE_FILE = "!include"
# Each file in the folder holds part of the domain; which part does not matter here.
_INCLUDE_FOLDER = frozenset(
    {
        "!include_dir_list",
        "!include_dir_merge_list",
        "!include_dir_named",
        "!include_dir_merge_named",
    }
)
_PACKAGES_ONE_PER_FILE = "!include_dir_named"
_PACKAGES_MERGED = "!include_dir_merge_named"
_CORE_DOMAIN = "homeassistant"
_PACKAGES_KEY = "packages"


@dataclass(slots=True)
class YamlRoles:
    """What configuration.yaml has Home Assistant load each file as."""

    files: dict[str, YamlRole] = field(default_factory=dict)
    # A folder, ending in /, and what each YAML file in it, at any depth, is.
    folders: list[tuple[str, YamlRole]] = field(default_factory=list)

    def role_of(self, path: str) -> YamlRole | None:
        """Return what a file is loaded as, or None if nothing loads it."""
        if path.startswith(f"{BLUEPRINTS_FOLDER}/"):
            return YamlRole("blueprint")
        if path in self.files:
            return self.files[path]
        return next(
            (role for folder, role in self.folders if path.startswith(folder)), None
        )


def _included(value: Any) -> str | None:
    """Return a path an include tag names, relative to the configuration."""
    if not isinstance(value, Tagged) or not isinstance(value.value, str):
        return None
    path = normalize_yaml_path(value.value)
    if value.tag in _INCLUDE_FOLDER:
        path = f"{path.rstrip('/')}/"
    return path if yaml_path_entry_possible(path) else None


def roles_from_configuration(content: Any) -> YamlRoles:
    """Return the roles of files, from the content of configuration.yaml."""
    roles = YamlRoles(files={CONFIGURATION_FILE: YamlRole("configuration")})
    if not isinstance(content, dict):
        return roles
    for domain, value in content.items():
        if domain == _CORE_DOMAIN:
            if isinstance(value, dict):
                _add_packages(roles, value.get(_PACKAGES_KEY))
            continue
        if (path := _included(value)) is None:
            continue
        role = YamlRole("domain", str(domain))
        if path.endswith("/"):
            roles.folders.append((path, role))
        else:
            roles.files[path] = role
    return roles


def _add_packages(roles: YamlRoles, value: Any) -> None:
    """Add where the packages are: a folder of them, or one file of several.

    The packages can also be named one by one, each from a file or a folder whose
    files it merges.
    """
    if isinstance(value, dict):
        for package in value.values():
            if (path := _included(package)) is None:
                continue
            assert isinstance(package, Tagged)
            if package.tag == _INCLUDE_FILE:
                roles.files[path] = YamlRole("package")
            elif package.tag == _PACKAGES_MERGED:
                roles.folders.append((path, YamlRole("package")))
        return
    if (path := _included(value)) is None:
        return
    assert isinstance(value, Tagged)
    if value.tag == _INCLUDE_FILE:
        roles.files[path] = YamlRole("packages")
    elif value.tag == _PACKAGES_ONE_PER_FILE:
        roles.folders.append((path, YamlRole("package")))
    elif value.tag == _PACKAGES_MERGED:
        roles.folders.append((path, YamlRole("packages")))


def _read_text(path: str) -> str | None:
    """Return the text of a file, or None if there is none."""
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as file:
        return file.read()


def _write_text(path: str, text: str) -> None:
    """Replace or create a file, and the folders it is in."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_utf8_file_atomic(path, text)


def _remove(path: str) -> None:
    """Remove a file, if it is there."""
    with suppress(FileNotFoundError):
        os.remove(path)


def _parse_configuration(text: str | None) -> YamlRoles:
    """Return the roles configuration.yaml gives files; for none, only its own."""
    try:
        content = load_tagged(text) if text is not None else None
    except HomeAssistantError:
        # The file is broken; then nothing but itself is known to be loaded.
        content = None
    return roles_from_configuration(content)


def _list_files(config_dir: str, listed: Iterable[str], limit: int) -> list[str]:
    """Return the YAML files there are under what the owner listed, up to a limit.

    A link that leads where a client may not read is left out, name and all.
    """
    found: set[str] = set()
    for entry in map(normalize_yaml_path, listed):
        if not yaml_path_entry_possible(entry):
            continue
        start = os.path.join(config_dir, *PurePosixPath(entry).parts)
        if not entry.endswith("/"):
            if os.path.isfile(start) and real_path_allowed(config_dir, entry):
                found.add(entry)
            continue
        for folder, subfolders, files in os.walk(start):
            subfolders[:] = sorted(name for name in subfolders if name[0] != ".")
            for name in files:
                relative = os.path.relpath(os.path.join(folder, name), config_dir)
                relative = relative.replace(os.sep, "/")
                if (
                    name.casefold().endswith(YAML_SUFFIXES)
                    and path_listed(relative, listed)
                    and real_path_allowed(config_dir, relative)
                ):
                    found.add(relative)
            if len(found) > limit:
                break
    return sorted(found)[:limit]


class YamlFileEditor:
    """Read and change YAML files, one change at a time."""

    def __init__(self, hass: HomeAssistant, lock: asyncio.Lock) -> None:
        """Initialize the editor.

        The lock is that of the editor of automation, script and scene files too, as
        both change those files.
        """
        self._hass = hass
        self._lock = lock

    @property
    def configuration_path(self) -> str:
        """Return where configuration.yaml is."""
        return self._hass.config.path(CONFIGURATION_FILE)

    async def async_configuration(self) -> tuple[str | None, YamlRoles]:
        """Return configuration.yaml as it is now, and what it has each file be."""
        text = await self.async_read(self.configuration_path)
        roles = await self._hass.async_add_executor_job(_parse_configuration, text)
        return text, roles

    async def async_read(self, path: str) -> str | None:
        """Return the text of a file, or None if there is none."""
        return await self._hass.async_add_executor_job(_read_text, path)

    async def async_list(self, listed: Iterable[str]) -> list[str]:
        """Return the YAML files under what the owner listed."""
        return await self._hass.async_add_executor_job(
            _list_files,
            self._hass.config.config_dir,
            list(listed),
            MAX_YAML_FILES_LISTED,
        )

    async def _async_problems(self) -> list[str]:
        """Return what Home Assistant finds wrong with its configuration.

        An integration whose configuration is wrong only gives a warning, unless the
        frontend depends on it, so both count.
        """
        result = await async_check_ha_config_file(self._hass)
        return [str(error.message) for error in (*result.errors, *result.warnings)]

    async def async_replace(
        self,
        path: str,
        text: str | None,
        checked: Mapping[str, str | None],
        reload_domains: Iterable[str],
        context: Context | None,
    ) -> dict[str, Any]:
        """Write a file, or remove it for None, check it, and reload what changed.

        checked holds each file as it was when the change was checked, the one
        written among them; if one is no longer so, nothing is written. Return what
        was reloaded and what only takes effect after a restart.
        """
        domains = sorted(set(reload_domains))
        before = checked[path]
        async with self._lock:
            for checked_path, checked_text in checked.items():
                if await self.async_read(checked_path) != checked_text:
                    raise invalid_input("yaml_file_changed")
            # Counted, so that one more of a problem that was there shows too.
            known = Counter(await self._async_problems())
            await self._async_put(path, text)
            try:
                problems = list(Counter(await self._async_problems()) - known)
                if problems:
                    raise invalid_input(
                        "yaml_check_failed",
                        errors="; ".join(problems[:MAX_YAML_CHECK_ERRORS]),
                    )
            except BaseException:
                # Whatever stopped it, what was not checked does not stay.
                await self._async_put(path, before)
                raise
            try:
                return await self._async_reload(domains, context)
            except BaseException as err:
                # The check does not see all that loading does.
                await self._async_put(path, before)
                with suppress(HomeAssistantError):
                    await self._async_reload(domains, context)
                if isinstance(err, HomeAssistantError):
                    raise invalid_input("yaml_check_failed", errors=str(err)) from err
                raise

    async def _async_put(self, path: str, text: str | None) -> None:
        """Write a file, or remove it for None."""
        if text is None:
            await self._hass.async_add_executor_job(_remove, path)
        else:
            await self._hass.async_add_executor_job(_write_text, path, text)

    def reload_plan(self, domains: Iterable[str]) -> dict[str, list[str]]:
        """Return which domains a change would reload, and which need a restart."""
        reloadable = [
            domain
            for domain in sorted(set(domains))
            if self._hass.services.has_service(domain, SERVICE_RELOAD)
        ]
        return {
            "reloaded": reloadable,
            "restart_needed": sorted(set(domains) - set(reloadable)),
        }

    async def _async_reload(
        self, domains: list[str], context: Context | None
    ) -> dict[str, Any]:
        """Reload each domain that can be, and name those that need a restart."""
        plan = self.reload_plan(domains)
        for domain in plan["reloaded"]:
            await self._hass.services.async_call(
                domain, SERVICE_RELOAD, {}, blocking=True, context=context
            )
        return plan
