---
name: renew
description: Load the current list of tools from Home Assistant now, after a change to the settings of LLM Admin Tools or when tools are missing.
disable-model-invocation: true
allowed-tools: mcp__plugin_ha-llm-admin-tools_ha__renew_connection
---

Call `mcp__plugin_ha-llm-admin-tools_ha__renew_connection` once, and tell the user in a
sentence or two what it answers: which tools were added, removed or changed, or that nothing
changed. If it fails, pass on what it says is wrong and what the user can do about it.

If you do not have that tool, the plugin's MCP server is not running. Ask the user to open
`/mcp`, select **plugin:ha-llm-admin-tools:ha** and reconnect it. The server needs Node.js 18
or newer.
