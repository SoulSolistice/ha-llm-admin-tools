# LLM Admin Tools for Claude Code

A Claude Code plugin for [LLM Admin Tools](../README.md), the integration that gives an LLM
client administrator access to Home Assistant within limits you set. The plugin:

- **connects** Claude Code to the integration, and stays connected while Home Assistant
  restarts
- **keeps the list of tools current**: when you change a setting in Home Assistant, Claude
  gets the new tools without a reconnect
- **lets you choose**, in its settings or for each tool, whether Claude Code asks first
- **brings the skill** that tells Claude how to work with these tools

> [!IMPORTANT]
> The settings of LLM Admin Tools in Home Assistant decide what the tools may read and change.
> Nothing in this plugin can widen that. What you choose here only decides whether Claude Code
> asks you first.

## Install

You need Claude Code 2.1.323 or newer, [Node.js](https://nodejs.org) 18 or newer, and Home
Assistant with the integrations LLM Admin Tools and Model Context Protocol Server set up.

1. In Home Assistant, open your profile, go to **Security** and create a long-lived access
   token. Your user must be an administrator.
2. In Claude Code, install the plugin:

   ```text
   /plugin install ha-llm-admin-tools --marketplace SoulSolistice/ha-llm-admin-tools
   ```

3. Enter the address of Home Assistant, such as `http://homeassistant.local:8123`, and the
   token. If you are not asked, or to change them later, use:

   ```text
   /plugin configure ha-llm-admin-tools@soulsolistice
   ```

4. Run `/reload-plugins`. `/mcp` then shows **plugin:ha-llm-admin-tools:ha** as connected.

If you connected Claude Code to Home Assistant before, remove that connection with
`claude mcp remove <name>`. Your choices for each tool do not apply to it, and Claude would
have every tool twice. Also delete the skill if you copied it to `~/.claude/skills/`.

The plugin always uses `/api/mcp/llm_admin_tools`, whatever path you enter. The other
addresses of the MCP server offer tools that the settings of LLM Admin Tools do not cover.

## Keeping the tools current

Home Assistant's MCP server never tells a client that its tools changed. The plugin asks for
the list and compares it:

- every 60 seconds. You can change that with `/plugin configure`; `0` turns it off.
- after a tool fails, and after `get_capabilities`
- when you type `/ha-llm-admin-tools:renew`, or Claude uses `renew_connection`

If something changed, Claude Code loads the tools again by itself. These checks only read the
list of tools and call none, so LLM Admin Tools does not record them as activity.

`renew_connection` replaces the tool of the same name in Home Assistant. That one ends the
sessions of other clients, and could not do anything for Claude Code.

## Changes without asking

Claude Code asks before it changes something, unless its permission rules or mode say
otherwise. In the settings of the plugin, you can turn that off for groups of tools. All are
off at first:

| Setting | Tools |
| --- | --- |
| Update entities and devices without asking | `update_entity`, `update_device`, `write_registry_item` |
| Edit automations, dashboards and helpers without asking | `write_definition`, `write_dashboard`, `write_helper`, `write_computed_helper` |
| Run actions without asking | `call_service` |
| Make wide-reaching changes without asking | `recreate_entity_ids`, `replace_references`, `write_yaml_file`, `manage_config_entry` |

Change them with `/plugin configure ha-llm-admin-tools@soulsolistice`, then run
`/reload-plugins`. Off leaves a tool to Claude Code; it does not make it ask. Tools passed on
from other integrations are in no group: choose for those as below.

## Choosing for each tool

Type `/ha-llm-admin-tools:permissions` to see your choices and the current tools, or follow it
with one of these:

| Type | Claude Code |
| --- | --- |
| `ask recreate_entity_ids` | asks before each call, even in the modes that skip prompts |
| `allow get_* list_*` | never asks; `*` stands for any text |
| `deny write_yaml_file` | never calls it |
| `default recreate_entity_ids` | goes by the settings above again, then by its own permission rules and mode |
| `reset` | forgets all of the choices you made with this command |

A choice applies from the next call, in every session. The exact name goes before a pattern,
and of several patterns the strictest applies. Any of them goes before the settings above. A deny or ask rule in the settings of Claude
Code still applies on top of `allow`. In a run with nobody to answer, such as `claude -p`,
`ask` means no.

Only you can use this command. A hook answers it before it gets to the model.

## What this does not protect

- **Your choices are a convenience, not a boundary.** They are kept in files under
  `~/.claude/`, which a model with a shell could change. For anything that must
  not happen, turn the tool off in Home Assistant.
- **The token can do all your user can.** Home Assistant does not limit tokens, see [this does
  not limit your token](../README.md#this-does-not-limit-your-token). Claude Code keeps it in
  the Keychain on macOS, and elsewhere in the file `~/.claude/.credentials.json`, which is not
  encrypted. A model that has a shell could read it there. The plugin itself never writes the
  token anywhere, and never puts it in a message.
- With `http://`, the token crosses your network unencrypted. Use `https://` outside your home
  network.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| Claude only has `renew_connection` | Home Assistant cannot be reached, or refuses the token. Type `/ha-llm-admin-tools:renew`, which says why. |
| The access token was refused | Create a new one and enter it with `/plugin configure`. The plugin does not try a refused token again by itself, as Home Assistant counts each try as a failed login and may ban your computer. |
| The server does not start | Check that `node --version` gives 18 or newer in the shell you start Claude Code from. |
| `DEPTH_ZERO_SELF_SIGNED_CERT` or similar | Node.js does not trust the certificate of Home Assistant. Set `NODE_EXTRA_CA_CERTS` to the file of its certificate authority before you start Claude Code. |
| A change to Home Assistant may or may not have happened | The connection ended before the answer came. The plugin never repeats such a call; ask Claude to check first. |

## Development

The plugin needs no packages. `server/` is the MCP server that Claude Code starts, `hooks/`
handles your choices, and `skills/` holds the skill and the two commands.

```bash
node --test plugin/tests/*.test.mjs
claude plugin validate plugin
claude --plugin-dir plugin
```

Claude Code only updates an installed plugin when `version` in `.claude-plugin/plugin.json`
changes. It is separate from the version of the integration.
