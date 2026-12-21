"""The tools that get_capabilities reports on, which is why it is not one of them."""

from .action_history import GetActionHistoryTool
from .base import BaseTool
from .connection import RenewConnectionTool
from .dashboards import GetDashboardTool, ListDashboardsTool
from .definitions import GetDefinitionTool, ListDefinitionsTool
from .entities import GetEntityTool, ListEntitiesTool
from .extended_history import GetExtendedHistoryTool
from .full_log import GetFullLogTool
from .health import GetHealthReportTool
from .helpers import ListHelpersTool
from .history import GetEntityHistoryTool
from .integrations import ListIntegrationsTool
from .log_summary import SummarizeLogTool
from .logs import GetSystemLogTool
from .references import FindReferencesTool
from .registries import ListAreasTool, ListDevicesTool, ListRegistryItemsTool
from .repairs import ListRepairsTool
from .services import FindServicesTool
from .system import GetSystemInfoTool
from .traces import GetAutomationTraceTool
from .write_base import WriteTool
from .write_computed_helpers import WriteComputedHelperTool
from .write_config_entries import ManageConfigEntryTool
from .write_dashboards import WriteDashboardTool
from .write_definitions import WriteDefinitionTool
from .write_entity_ids import RecreateEntityIdsTool
from .write_helpers import WriteHelperTool
from .write_references import ReplaceReferencesTool
from .write_registries import (
    UpdateDeviceTool,
    UpdateEntityTool,
    WriteRegistryItemTool,
)
from .write_services import CallServiceTool
from .yaml_files import ReadYamlFileTool, WriteYamlFileTool

READ_TOOL_CLASSES: tuple[type[BaseTool], ...] = (
    GetSystemInfoTool,
    GetHealthReportTool,
    ListRepairsTool,
    ListEntitiesTool,
    GetEntityTool,
    GetEntityHistoryTool,
    GetExtendedHistoryTool,
    ListDevicesTool,
    ListAreasTool,
    ListRegistryItemsTool,
    ListIntegrationsTool,
    ListDefinitionsTool,
    GetDefinitionTool,
    GetAutomationTraceTool,
    GetActionHistoryTool,
    FindReferencesTool,
    ListHelpersTool,
    ListDashboardsTool,
    GetDashboardTool,
    GetSystemLogTool,
    SummarizeLogTool,
    GetFullLogTool,
    # It ends sessions of MCP clients, and changes nothing in Home Assistant.
    RenewConnectionTool,
)

# Apart from the tools above, as those are all on until the owner chooses otherwise.
WRITE_TOOL_CLASSES: tuple[type[WriteTool], ...] = (
    CallServiceTool,
    WriteDefinitionTool,
    UpdateEntityTool,
    RecreateEntityIdsTool,
    ReplaceReferencesTool,
    UpdateDeviceTool,
    WriteRegistryItemTool,
    WriteHelperTool,
    WriteComputedHelperTool,
    WriteDashboardTool,
    ManageConfigEntryTool,
    WriteYamlFileTool,
)

# Offered once the owner allows one of their subjects, and never otherwise.
TOOL_CLASSES_FOR_CHANGES: tuple[
    type[WriteTool] | type[FindServicesTool] | type[ReadYamlFileTool], ...
] = (
    *WRITE_TOOL_CLASSES,
    FindServicesTool,
    ReadYamlFileTool,
)
