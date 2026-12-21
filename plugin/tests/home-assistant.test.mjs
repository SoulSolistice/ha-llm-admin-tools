// What the user and the model are told when Home Assistant cannot be used.

import assert from "node:assert/strict";
import test from "node:test";

import { HomeAssistant } from "../server/home-assistant.mjs";
import { startHomeAssistant, TOKEN } from "./fake-home-assistant.mjs";

const failure = (url, token = TOKEN) =>
  new HomeAssistant(url, token).request("tools/list").then(
    () => assert.fail("it should fail"),
    ({ message }) => message,
  );

test("it always uses the endpoint of LLM Admin Tools", async (t) => {
  const ha = await startHomeAssistant(t);
  for (const path of ["", "/", "/api/mcp", "/lovelace/0?edit=1"]) {
    await new HomeAssistant(ha.url + path, ` ${TOKEN}\n`).request("tools/list");
    assert.equal(ha.requests.at(-1)[0], "/api/mcp/llm_admin_tools");
  }
});

for (const [what, url, token, expected] of [
  ["the token is not set", "http://localhost", "${user_config.token}", /no access token/],
  ["the token is empty", "http://localhost", "", /no access token/],
  ["the address is not set", "${user_config.url}", TOKEN, /no valid address/],
  ["the address lacks http", "homeassistant.local:8123", TOKEN, /no valid address/],
]) {
  test(`it says so when ${what}`, async () => {
    assert.match(await failure(url, token), expected);
  });
}

for (const [status, headers, expected] of [
  [403, {}, /ip_bans/],
  [404, {}, /Model Context Protocol Server/],
  [500, {}, /60 seconds/],
  [301, { Location: "https://home.example.com/api" }, /redirects to another address/],
]) {
  test(`it explains an answer of ${status}`, async (t) => {
    const ha = await startHomeAssistant(t);
    ha.respond = (response) => response.writeHead(status, headers).end();
    assert.match(await failure(ha.url), expected);
  });
}

test("it explains an answer that is not from the MCP server", async (t) => {
  const ha = await startHomeAssistant(t);
  ha.respond = (response) => response.end("<html>");
  assert.match(await failure(ha.url), /not the MCP server/);
});

test("no message holds the token", async (t) => {
  const ha = await startHomeAssistant(t);
  // A header cannot hold a line break, which fetch reports by quoting all of it.
  const broken = `${TOKEN}\nmore`;
  assert.doesNotMatch(await failure(ha.url, broken), new RegExp(TOKEN));
  assert.equal(ha.requests.length, 0);
});

const failOnce = (t, cause) => {
  const real = globalThis.fetch;
  let calls = 0;
  t.mock.method(globalThis, "fetch", (...args) =>
    (calls += 1) === 1
      ? Promise.reject(Object.assign(new TypeError("fetch failed"), { cause }))
      : real(...args),
  );
};

for (const [what, cause] of [
  ["one address", { code: "ETIMEDOUT", syscall: "connect" }],
  ["two addresses", { code: "ETIMEDOUT", errors: Array(2).fill({ syscall: "connect" }) }],
]) {
  test(`it tries again when connecting to ${what} timed out`, async (t) => {
    const ha = await startHomeAssistant(t);
    failOnce(t, cause);
    const { tools } = await new HomeAssistant(ha.url, TOKEN).request("tools/list");
    assert.equal(tools.length, 2);
    assert.equal(ha.requests.length, 1);
  });
}

for (const [what, cause] of [
  ["while reading", { code: "ETIMEDOUT", syscall: "read" }],
  ["without saying where", { code: "ETIMEDOUT", errors: [] }],
]) {
  test(`it does not try again after a failure ${what}`, async (t) => {
    const ha = await startHomeAssistant(t);
    failOnce(t, cause);
    assert.match(await failure(ha.url), /check whether it did/);
    assert.equal(ha.requests.length, 0);
  });
}
