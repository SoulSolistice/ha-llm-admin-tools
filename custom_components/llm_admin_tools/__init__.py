"""The LLM Admin Tools integration: admin tools for LLM clients."""

import asyncio

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .actions.definitions import DefinitionEditor
from .actions.yaml_files import YamlFileEditor
from .audit import AuditLog
from .const import DOMAIN
from .journal import WriteJournal
from .llm_api import async_register_llm_api
from .models import LlmAdminToolsConfigEntry, RuntimeData
from .panel import (
    async_hide_panel,
    async_setup_panel,
    async_show_panel,
    show_in_sidebar,
)
from .policy.exposure import ExposurePolicy
from .policy.redaction import Redactor
from .policy.secret_values import async_load_secret_files
from .policy.settings import ExposureSettings, PassthroughSettings, WriteSettings
from .policy.writes import WritePolicy

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the settings page, which works whether or not the entry is loaded."""
    await async_setup_panel(hass)
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: LlmAdminToolsConfigEntry
) -> bool:
    """Set up LLM Admin Tools from a config entry."""
    # First, so that what keeps the entry from loading can be changed on the page.
    async_show_panel(hass, show_in_sidebar(entry.options))
    settings = ExposureSettings.from_options(entry.options)
    try:
        secret_files = await async_load_secret_files(
            hass, settings.scrub_esphome_secrets
        )
    except HomeAssistantError as err:
        # Fail closed: without the secret values, results could leak them.
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="secrets_unreadable"
        ) from err

    secret_values = {value for file in secret_files for value in file.values}
    exposure = ExposurePolicy(hass, settings)
    journal = WriteJournal(hass)
    await journal.async_load()
    audit = AuditLog(hass)
    await audit.async_load()
    # Both editors change automations.yaml and the like.
    file_lock = asyncio.Lock()
    entry.runtime_data = RuntimeData(
        audit=audit,
        exposure=exposure,
        redactor=Redactor(secret_values, settings),
        secret_files=secret_files,
        writes=WritePolicy(hass, exposure, WriteSettings.from_options(entry.options)),
        journal=journal,
        definitions=DefinitionEditor(hass, file_lock),
        yaml_files=YamlFileEditor(hass, file_lock),
        full_log_lock=asyncio.Lock(),
        passthrough=PassthroughSettings.from_options(entry.options),
    )
    entry.async_on_unload(async_register_llm_api(hass, entry.runtime_data))
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: LlmAdminToolsConfigEntry
) -> bool:
    """Unload a config entry; the API is unregistered by its unload callback.

    The settings page stays through a reload, but not once the entry is disabled.
    """
    await entry.runtime_data.journal.async_save()
    await entry.runtime_data.audit.async_save()
    if entry.disabled_by is not None:
        async_hide_panel(hass)
    return True


async def async_remove_entry(
    hass: HomeAssistant, entry: LlmAdminToolsConfigEntry
) -> None:
    """Remove the settings page, and what is stored, when the integration is removed."""
    async_hide_panel(hass)
    await WriteJournal(hass).async_remove()
    await AuditLog(hass).async_remove()
