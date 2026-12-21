// Choosing for each tool whether Claude Code asks, allows or denies it.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { PREFIX } from "../hooks/choices.mjs";

const path = (name) => fileURLToPath(new URL(`../${name}`, import.meta.url));

function setUp(t, { tools } = {}) {
  const data = mkdtempSync(join(tmpdir(), "llm-admin-tools-"));
  t.after(() => rmSync(data, { recursive: true }));
  if (tools) writeFileSync(join(data, "tools.json"), JSON.stringify(tools));
  const run = (script, input) => {
    const { status, stdout, stderr } = spawnSync(process.execPath, [path(script)], {
      input: JSON.stringify(input),
      env: { ...process.env, CLAUDE_PLUGIN_DATA: data },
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
  for (const content of ["{", "null", '{"write_helper": "never"}']) {
    writeFileSync(file, content);
    assert.equal(check("list_entities"), "ask");
    assert.match(type("allow list_entities"), /cannot be read/);
    assert.equal(readFileSync(file, "utf8"), content);
  }
  type("reset");
  assert.equal(check("list_entities"), undefined);
});

test("the names in the plugin's files agree", () => {
  const read = (name) => readFileSync(path(name), "utf8");
  const { name } = JSON.parse(read(".claude-plugin/plugin.json"));
  const [server] = Object.keys(JSON.parse(read(".mcp.json")).mcpServers);
  assert.equal(PREFIX, `mcp__plugin_${name}_${server}__`);
  const { hooks } = JSON.parse(read("hooks/hooks.json"));
  assert.match(`${PREFIX}list_entities`, new RegExp(hooks.PreToolUse[0].matcher));
  assert.match(`${name}:permissions`, new RegExp(hooks.UserPromptExpansion[0].matcher));
  assert.ok(read("skills/renew/SKILL.md").includes(`allowed-tools: ${PREFIX}renew_connection`));
});
