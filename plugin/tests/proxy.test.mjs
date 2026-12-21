// How the proxy notices that the tools changed, and gets Claude Code to load them again.

import assert from "node:assert/strict";
import { setTimeout as wait } from "node:timers/promises";
import test from "node:test";

import { HomeAssistant, HomeAssistantError } from "../server/home-assistant.mjs";
import { Proxy } from "../server/proxy.mjs";
import { startHomeAssistant, TOKEN, tool } from "./fake-home-assistant.mjs";

// A client that lists the tools again when told to only if `follows` is set.
async function connect(
  t,
  { token = TOKEN, checkMs = 0, follows = false, reloadMs = follows ? 60_000 : 10 } = {},
) {
  const ha = await startHomeAssistant(t);
  const client = { ha, notices: 0, tools: [], answers: new Map() };
  let nextId = 1;
  client.proxy = new Proxy({
    ha: new HomeAssistant(ha.url, token),
    checkMs,
    reloadMs,
    onTools: (tools) => (client.saved = tools),
    send(message) {
      if (message.id !== undefined) return client.answers.set(message.id, message);
      assert.equal(message.method, "notifications/tools/list_changed");
      client.notices += 1;
      if (follows) client.list();
    },
  });
  t.after(() => client.proxy.stop());
  client.ask = async (method, params, id = nextId++) => {
    await client.proxy.handle({ jsonrpc: "2.0", id, method, params });
    return client.answers.get(id);
  };
  client.list = async () => {
    const { result } = await client.ask("tools/list");
    client.tools = result.tools.map(({ name }) => name);
    return client.tools;
  };
  client.call = async (name, args) =>
    (await client.ask("tools/call", { name, arguments: args })).result;
  client.renew = async () => JSON.parse((await client.call("renew_connection")).content[0].text);
  await client.ask("initialize", { protocolVersion: "2025-06-18" });
  return client;
}

const until = async (condition) => {
  for (let tries = 0; !condition(); tries += 1) {
    assert.ok(tries < 200, "it did not happen in time");
    await wait(10);
  }
};

test("it says that its tools can change", async (t) => {
  const client = await connect(t);
  const { result } = await client.ask("initialize", { protocolVersion: "2025-06-18" });
  assert.equal(result.protocolVersion, "2025-06-18");
  assert.deepEqual(result.capabilities, { tools: { listChanged: true } });
  const other = await client.ask("initialize", { protocolVersion: "2099-01-01" });
  assert.equal(other.result.protocolVersion, "2025-11-25");
});

test("it passes on the tools, with its own renew_connection for that of the server", async (t) => {
  const client = await connect(t);
  client.ha.tools.push(tool("renew_connection", { description: "Ends sessions over SSE" }));
  const { result } = await client.ask("tools/list");
  assert.deepEqual(result.tools.slice(0, 2), client.ha.tools.slice(0, 2));
  const renewals = result.tools.filter(({ name }) => name === "renew_connection");
  assert.equal(renewals.length, 1);
  assert.doesNotMatch(renewals[0].description, /SSE/);
  assert.deepEqual(client.saved.map(({ name }) => name), ["get_capabilities", "list_entities"]);
  await client.renew();
  assert.equal(client.ha.count("tools/call"), 0);
});

test("it passes on a call as it is, and checks nothing when that works", async (t) => {
  const client = await connect(t);
  await client.list();
  const result = await client.call("list_entities", { limit: 5 });
  assert.equal(result.content[0].text, "list_entities answered");
  assert.deepEqual(client.ha.requests.at(-1), [
    "/api/mcp/llm_admin_tools",
    "tools/call",
    { name: "list_entities", arguments: { limit: 5 } },
  ]);
  assert.equal(client.ha.count("tools/list"), 1);
});

test("renewing says what changed since Claude Code loaded the tools", async (t) => {
  const client = await connect(t, { follows: true });
  await client.list();
  client.ha.tools = [
    tool("get_capabilities", { description: "Says something else now" }),
    tool("write_dashboard"),
  ];
  assert.deepEqual(await client.renew(), {
    tools: 2,
    added: ["write_dashboard"],
    removed: ["list_entities"],
    changed: ["get_capabilities"],
  });
  assert.equal(client.notices, 1);
  assert.ok(client.tools.includes("write_dashboard"), "it has them with the answer");
});

test("renewing without a change still has Claude Code load the tools", async (t) => {
  const client = await connect(t);
  await client.list();
  assert.deepEqual(await client.renew(), { tools: 2, unchanged: true });
  assert.equal(client.notices, 1);
});

test("renewals at the same time wait for the same reload", async (t) => {
  const client = await connect(t, { reloadMs: 60_000 });
  await client.list();
  let answered = 0;
  const renewals = [1, 2].map(() => client.renew().then(() => (answered += 1)));
  await until(() => client.notices === 2);
  await wait(20);
  assert.equal(answered, 0, "neither is answered before the tools were loaded");
  await client.list();
  await until(() => answered === 2);
  await Promise.all(renewals);
});

test("renewing explains an empty list", async (t) => {
  const client = await connect(t);
  client.ha.tools = [];
  assert.match((await client.renew()).why_none, /administrator/);
});

for (const [what, name, isError] of [
  ["a call fails, as when the tools are out of date", "list_entities", true],
  ["get_capabilities is read", "get_capabilities", false],
]) {
  test(`it checks the tools after ${what}`, async (t) => {
    const client = await connect(t);
    await client.list();
    client.ha.onCall = () => ({ content: [{ type: "text", text: "The answer" }], isError });
    const before = await client.call(name);
    assert.deepEqual(before.content, [{ type: "text", text: "The answer" }]);
    assert.equal(client.notices, 0);

    client.ha.tools.push(tool("write_helper"));
    const after = await client.call(name);
    assert.equal(client.notices, 1);
    assert.equal(after.isError, isError);
    assert.equal(after.content[0].text, "The answer");
    assert.match(after.content[1].text, /out of date.*"added":\["write_helper"\]/);
  });

  test(`Claude Code has the new tools with the answer after ${what}`, async (t) => {
    const client = await connect(t, { follows: true });
    await client.list();
    client.ha.onCall = () => ({ content: [], isError });
    client.ha.tools.push(tool("write_helper"));
    await client.call(name);
    assert.ok(client.tools.includes("write_helper"));
  });
}

test("it checks by itself, and gives one notice for each change", async (t) => {
  const client = await connect(t, { checkMs: 10 });
  await client.list();
  client.proxy.handle({ jsonrpc: "2.0", method: "notifications/initialized" });
  await until(() => client.ha.count("tools/list") > 3);
  assert.equal(client.notices, 0);

  client.ha.tools.push(tool("write_helper"));
  await until(() => client.notices);
  const checks = client.ha.count("tools/list");
  await until(() => client.ha.count("tools/list") > checks + 3);
  assert.equal(client.notices, 1);

  client.ha.tools.pop();
  await wait(50);
  assert.equal(client.notices, 1, "Claude Code never loaded the change, so has these");
  client.ha.tools.push(tool("write_script"));
  await until(() => client.notices === 2);
});

test("another order of tools, keys or allowed values is no change", async (t) => {
  const client = await connect(t);
  const schema = (kinds) => ({ type: "object", properties: { kind: { enum: kinds } } });
  client.ha.tools = [tool("a", { inputSchema: schema(["x", "y"]) }), tool("b")];
  await client.list();
  client.ha.tools = [
    tool("b"),
    Object.fromEntries(
      Object.entries(tool("a", { inputSchema: schema(["y", "x"]) })).reverse(),
    ),
  ];
  assert.equal((await client.renew()).unchanged, true);
  client.ha.tools[1].inputSchema = schema(["x", "y", "z"]);
  assert.deepEqual((await client.renew()).changed, ["a"]);
});

test("it outlives a restart of Home Assistant", async (t) => {
  const client = await connect(t, { checkMs: 10, follows: true });
  await client.ha.stop();
  assert.deepEqual(await client.list(), ["renew_connection"]);
  client.proxy.handle({ jsonrpc: "2.0", method: "notifications/initialized" });
  const failed = await client.call("list_entities");
  assert.equal(failed.isError, true);
  assert.match(failed.content[0].text, /cannot be reached.*Nothing was sent/);

  await client.ha.start();
  await until(() => client.tools.includes("list_entities"));

  await client.ha.stop();
  assert.ok((await client.list()).includes("list_entities"), "it keeps the tools it had");
});

test("it looks again sooner when the first list failed", async (t) => {
  let wake;
  const waits = [];
  t.mock.method(globalThis, "setTimeout", (callback, ms) => {
    wake = callback;
    waits.push(ms);
  });
  let request = () => Promise.reject(new HomeAssistantError("Not reachable"));
  let notices = 0;
  const proxy = new Proxy({
    ha: { request: () => request() },
    send: ({ id }) => (notices += id === undefined ? 1 : 0),
    checkMs: 60_000,
    reloadMs: 0,
  });
  proxy.handle({ method: "notifications/initialized" });
  await proxy.handle({ id: 1, method: "tools/list" });
  request = () => Promise.resolve({ tools: [tool("list_entities")] });
  await wake();
  assert.equal(notices, 1);
  assert.deepEqual(waits, [60_000, 15_000, 0, 60_000]);
});

test("it does not try a refused token again until asked to renew", async (t) => {
  const client = await connect(t, { token: "wrong", checkMs: 5 });
  await client.list();
  client.proxy.handle({ jsonrpc: "2.0", method: "notifications/initialized" });
  await wait(50);
  const failed = await client.call("list_entities");
  assert.match(failed.content[0].text, /refused the access token/);
  assert.equal(client.ha.requests.length, 1);

  const renewed = await client.call("renew_connection");
  assert.equal(renewed.isError, true);
  assert.equal(client.ha.requests.length, 2);
});

test("it never repeats a call", async (t) => {
  const client = await connect(t);
  await client.list();
  client.ha.respond = (response) => response.destroy();
  const failed = await client.call("write_helper", { name: "Test" });
  assert.equal(failed.isError, true);
  assert.match(failed.content[0].text, /check whether it did/);
  assert.equal(client.ha.count("tools/call"), 1);
});

test("a cancelled call gets no answer", async (t) => {
  const client = await connect(t);
  client.ha.respond = () => {};
  const call = client.ask("tools/call", { name: "list_entities" }, "slow");
  await until(() => client.ha.count("tools/call"));
  await client.proxy.handle({
    jsonrpc: "2.0",
    method: "notifications/cancelled",
    params: { requestId: "slow" },
  });
  assert.equal(await call, undefined);
});

test("it refuses what it does not offer, and passes on errors of the protocol", async (t) => {
  const client = await connect(t);
  assert.equal((await client.ask("server/discover")).error.code, -32601);
  assert.deepEqual((await client.ask("ping")).result, {});
  client.ha.respond = (response) =>
    response.end(JSON.stringify({ error: { code: -32602, message: "Invalid" } }));
  const { error } = await client.ask("tools/call", { name: "list_entities" });
  assert.deepEqual(error, { code: -32602, message: "Invalid", data: undefined });
});
