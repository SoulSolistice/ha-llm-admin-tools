---
name: permissions
description: Choose for each Home Assistant tool whether Claude Code asks first, allows or denies it. Without arguments, shows your choices.
argument-hint: "[ask|allow|deny|default] [tool ...] | reset"
disable-model-invocation: true
---

A hook of this plugin answers this command before it gets to you. You are reading this, so it
did not run. Change nothing yourself, and do not edit the plugin's files. Tell the user that
the choice was not saved, and that `/hooks` shows whether the hook of ha-llm-admin-tools is
there: it needs Node.js 18 or newer and hooks turned on. Until then, they can set the same as
permission rules of Claude Code, for tools named `mcp__plugin_ha-llm-admin-tools_ha__*`.
