// The proxy as Claude Code runs it: a process that reads and writes lines of JSON.

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { startHomeAssistant, TOKEN, tool } from "./fake-home-assistant.mjs";

const MAIN = fileURLToPath(new URL("../server/main.mjs", import.meta.url));

test("Claude Code gets a tool the owner turns on, without reconnecting", async (t) => {
  const ha = await startHomeAssistant(t);
  const data = await mkdtemp(join(tmpdir(), "llm-admin-tools-"));
  t.after(() => rm(data, { recursive: true }));
  const server = spawn(process.execPath, [MAIN], {
    env: {
      ...process.env,
      LLM_ADMIN_TOOLS_URL: ha.url,
      LLM_ADMIN_TOOLS_TOKEN: TOKEN,
      LLM_ADMIN_TOOLS_CHECK_SECONDS: "0.05",
      LLM_ADMIN_TOOLS_DATA: data,
    },
    stdio: ["pipe", "pipe", "inherit"],
  });
  t.after(() => server.kill());
  const lines = createInterface({ input: server.stdout })[Symbol.asyncIterator]();
  const send = (message) =>
    server.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", ...message })}\n`);
  const next = async () => JSON.parse((await lines.next()).value);
  const list = async (id) => {
    send({ id, method: "tools/list" });
    return (await next()).result.tools.map(({ name }) => name);
  };

  send({ id: 1, method: "initialize", params: { protocolVersion: "2025-11-25" } });
  assert.equal((await next()).result.serverInfo.name, "ha-llm-admin-tools");
  send({ method: "notifications/initialized" });
  assert.deepEqual(await list(2), ["get_capabilities", "list_entities", "renew_connection"]);

  ha.tools.push(tool("recreate_entity_ids", { annotations: { readOnlyHint: false } }));
  assert.equal((await next()).method, "notifications/tools/list_changed");
  assert.ok((await list(3)).includes("recreate_entity_ids"));
  assert.deepEqual(JSON.parse(await readFile(join(data, "tools.json"), "utf8")), [
    { name: "get_capabilities", readOnly: true },
    { name: "list_entities", readOnly: true },
    { name: "recreate_entity_ids", readOnly: false },
  ]);

  server.stdin.end();
  assert.deepEqual(await once(server, "exit"), [0, null]);
});
