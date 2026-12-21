// Choosing for each tool whether Claude Code asks, allows or denies it.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { PREFIX, TOGGLES } from "../hooks/choices.mjs";

const path = (name) => fileURLToPath(new URL(`../${name}`, import.meta.url));

function setUp(t, { tools, options = {} } = {}) {
  const data = mkdtempSync(join(tmpdir(), "llm-admin-tools-"));
  t.after(() => rmSync(data, { recursive: true }));
  if (tools) writeFileSync(join(data, "tools.json"), JSON.stringify(tools));
  const run = (script, input) => {
    const { status, stdout, stderr } = spawnSync(process.execPath, [path(script)], {
      input: JSON.stringify(input),
      env: {
        ...process.env,
        CLAUDE_PLUGIN_DATA: data,
        ...Object.fromEntries(
          Object.entries(options).map(([key, value]) => [
            `CLAUDE_PLUGIN_OPTION_${key.toUpperCase()}`,
            String(value),
          ]),
        ),
      },
      encoding: "utf8",
    });
    assert.equal(status, 0, stderr);
    return stdout && JSON.parse(stdout);
  };
  return {
    file: join(data, "permissions.json"),
    type(command_args) {
      const answer = run("hooks/set-permission.mjs", { command_args });
      assert.equal(answer.decision, "block", "the command must not get to the model");
      return answer.reason;
    },
    check(name) {
      const answer = run("hooks/check-tool.mjs", { tool_name: PREFIX + name });
      return answer ? answer.hookSpecificOutput.permissionDecision : undefined;
    },
  };
}

test("without a choice, Claude Code decides", (t) => {
  assert.equal(setUp(t).check("recreate_entity_ids"), undefined);
});

test("a choice applies until it is taken back", (t) => {
  const { type, check } = setUp(t);
  for (const decision of ["ask", "allow", "deny"]) {
    assert.match(type(`${decision} recreate_entity_ids`), /^Saved/);
    assert.equal(check("recreate_entity_ids"), decision);
    assert.equal(check("list_entities"), undefined);
  }
  type("default recreate_entity_ids");
  assert.equal(check("recreate_entity_ids"), undefined);
});

test("the exact name goes before a pattern, and the strictest pattern first", (t) => {
  const { type, check } = setUp(t);
  type("allow *");
  type("ask write_*, recreate_entity_ids");
  type("deny *_yaml_file");
  type("allow write_dashboard");
  assert.equal(check("list_entities"), "allow");
  assert.equal(check("recreate_entity_ids"), "ask");
  assert.equal(check("write_helper"), "ask");
  assert.equal(check("write_yaml_file"), "deny");
  assert.equal(check("write_dashboard"), "allow");
  type("reset");
  assert.equal(check("write_yaml_file"), undefined);
});

test("it shows the choices with the current tools, and where the authority is", (t) => {
  const { type } = setUp(t, {
    tools: [
      { name: "list_entities", readOnly: true },
      { name: "write_helper", readOnly: false },
    ],
  });
  type("ask write_*");
  const shown = type("");
  assert.match(shown, /ask: write_helper \(can change things\)/);
  assert.match(shown, /left to Claude Code: list_entities/);
  assert.match(shown, /settings of LLM Admin Tools/);
  assert.match(type("deny write_helpr"), /No tool is called write_helpr/);
});

test("what it does not understand changes nothing", (t) => {
  const { type } = setUp(t);
  type("ask write_helper");
  for (const args of ["maybe write_helper", "allow", "allow a/b", "reset write_helper"]) {
    assert.match(type(args), /^Usage/);
  }
  assert.match(type(""), /ask write_helper/);
});

test("it asks for every tool while the choices cannot be read", (t) => {
  const { file, type, check } = setUp(t);
  for (const content of ["{", "null", "[]", '["allow"]', '{"write_helper": "never"}']) {
    writeFileSync(file, content);
    assert.equal(check("list_entities"), "ask");
    assert.match(type("allow list_entities"), /cannot be read/);
    assert.equal(readFileSync(file, "utf8"), content);
  }
  type("reset");
  assert.equal(check("list_entities"), undefined);
});

test("an option allows its own tools and no others", (t) => {
  const all = Object.values(TOGGLES).flat();
  assert.equal(new Set(all).size, all.length, "a tool belongs to one option");
  for (const [toggle, tools] of Object.entries(TOGGLES)) {
    const on = setUp(t, { options: { [toggle]: true } });
    for (const name of [...all, "homeassistant__call_action", "list_entities"]) {
      assert.equal(on.check(name), tools.includes(name) ? "allow" : undefined, name);
    }
    const off = setUp(t, { options: { [toggle]: false } });
    assert.equal(off.check(tools[0]), undefined);
  }
});

test("a choice goes before an option, also one with a pattern", (t) => {
  const { type, check } = setUp(t, { options: { allow_updates: true, allow_edits: true } });
  type("deny update_entity");
  type("ask write_*");
  assert.equal(check("update_entity"), "deny");
  assert.equal(check("write_helper"), "ask");
  assert.equal(check("update_device"), "allow");
  assert.match(type(""), /allow_updates: update_entity, update_device/);
  assert.match(type("reset"), /still applies/);
  assert.equal(check("update_entity"), "allow");
});

test("options allow nothing while the choices cannot be read", (t) => {
  const { file, check } = setUp(t, { options: { allow_updates: true } });
  for (const content of ["{", "[]", '["allow"]']) {
    writeFileSync(file, content);
    assert.equal(check("update_entity"), "ask");
  }
});

test("the options cover every tool that changes something", () => {
  const folder = new URL("../../custom_components/llm_admin_tools/tools/", import.meta.url);
  const read = (file) => readFileSync(new URL(file, folder), "utf8");
  const names = readdirSync(folder)
    .filter((file) => file.endsWith(".py"))
    .flatMap((file) => [
      ...read(file).matchAll(/^class \w+\((\w*Write\w*)\):[^]*?^    name = "(\w+)"/gm),
    ])
    .map(([, , name]) => name);
  assert.deepEqual(names.sort(), Object.values(TOGGLES).flat().sort());
});

test("the names in the plugin's files agree", () => {
  const read = (name) => readFileSync(path(name), "utf8");
  const { name, userConfig } = JSON.parse(read(".claude-plugin/plugin.json"));
  for (const [toggle, tools] of Object.entries(TOGGLES)) {
    assert.equal(userConfig[toggle].type, "boolean");
    assert.equal(userConfig[toggle].default, false);
    for (const tool of tools) assert.ok(userConfig[toggle].description.includes(tool), tool);
  }
  assert.equal(
    Object.values(userConfig).filter(({ type }) => type === "boolean").length,
    Object.keys(TOGGLES).length,
  );
  const [server] = Object.keys(JSON.parse(read(".mcp.json")).mcpServers);
  assert.equal(PREFIX, `mcp__plugin_${name}_${server}__`);
  const { hooks } = JSON.parse(read("hooks/hooks.json"));
  assert.match(`${PREFIX}list_entities`, new RegExp(hooks.PreToolUse[0].matcher));
  assert.match(`${name}:permissions`, new RegExp(hooks.UserPromptExpansion[0].matcher));
  assert.ok(read("skills/renew/SKILL.md").includes(`allowed-tools: ${PREFIX}renew_connection`));
});
