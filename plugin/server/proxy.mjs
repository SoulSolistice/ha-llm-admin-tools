// The MCP server Claude Code talks to. It passes tools on from Home Assistant, and tells
// Claude Code to load them again when they changed there.
//
// Home Assistant's own server cannot do that: over Streamable HTTP it keeps no session, so
// there is nobody to notify. The proxy therefore compares the list of tools itself. That
// covers more than tools_fingerprint of get_capabilities, which leaves out the tools passed
// on from other integrations, and unlike that call it is not recorded as activity.

import { HomeAssistantError, ProtocolError } from "./home-assistant.mjs";

const PROTOCOL_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"];
const METHOD_NOT_FOUND = -32601;
const INTERNAL_ERROR = -32603;
// How soon to look again while Home Assistant cannot be reached, as when it restarts.
const RETRY_MS = 15_000;
// How long an answer waits for Claude Code to load the tools it was told of.
const RELOAD_MS = 2_000;

const RENEW_TOOL = {
  // Takes the place of the tool of this name in Home Assistant, which ends sessions of
  // other clients and could do nothing for this one.
  name: "renew_connection",
  title: "Renew connection",
  description:
    "Load the current list of tools from Home Assistant, and say what changed. Use it " +
    "when a tool you expect is missing or answers that it is out of date, or after the " +
    "owner changed a setting. It changes nothing in Home Assistant.",
  inputSchema: { type: "object", properties: {} },
  annotations: { readOnlyHint: true, destructiveHint: false, idempotentHint: true },
};
const INSTRUCTIONS =
  "Tools of LLM Admin Tools in Home Assistant. Call get_capabilities first. The list of " +
  "tools follows the owner's settings by itself; renew_connection loads it at once.";

const text = (value) => ({ type: "text", text: value });
const failure = (message) => ({ content: [text(message)], isError: true });

// Lists of plain values, such as enum and required, can come in another order each time
// Home Assistant starts, which is no change.
function canonical(value) {
  if (Array.isArray(value)) {
    const items = value.map(canonical);
    return items.some((item) => item && typeof item === "object") ? items : items.sort();
  }
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.keys(value)
        .sort()
        .map((key) => [key, canonical(value[key])]),
    );
  }
  return value;
}

// What each tool looks like to Claude, by name.
const describe = (tools) =>
  new Map(tools.map((tool) => [tool.name, JSON.stringify(canonical(tool))]));

function compare(before, after) {
  const added = [...after.keys()].filter((name) => !before.has(name)).sort();
  const removed = [...before.keys()].filter((name) => !after.has(name)).sort();
  const changed = [...after.keys()]
    .filter((name) => before.has(name) && before.get(name) !== after.get(name))
    .sort();
  return added.length + removed.length + changed.length
    ? { added, removed, changed }
    : undefined;
}

export class Proxy {
  #ha;
  #send;
  #onTools;
  #checkMs;
  #reloadMs;
  #version;
  // The tools as Home Assistant last gave them.
  #tools = [];
  // What Claude Code last got, and what it was last told to load.
  #shown = new Map();
  #announced;
  #loading;
  // Settles once Claude Code has loaded the tools it was last told of. Not set while there
  // is nothing to wait for.
  #reload;
  #reloadTimer;
  // Called once Claude Code has the list it asked for.
  #reloaded = () => {};
  #reachable = true;
  // Set once Claude Code is ready to hear of changes.
  #started = false;
  #timer;
  #running = new Map();

  constructor({
    ha,
    send,
    onTools = () => {},
    checkMs = 60_000,
    reloadMs = RELOAD_MS,
    version = "0",
  }) {
    this.#ha = ha;
    this.#send = send;
    this.#onTools = onTools;
    this.#checkMs = checkMs;
    this.#reloadMs = reloadMs;
    this.#version = version;
  }

  async handle({ id, method, params }) {
    if (id === undefined) {
      if (method === "notifications/initialized") {
        this.#started = true;
        this.#schedule();
      }
      if (method === "notifications/cancelled") {
        this.#running.get(params?.requestId)?.abort();
      }
      return;
    }
    // An answer to a request, of which this server sends none.
    if (method === undefined) return;
    const abort = new AbortController();
    this.#running.set(id, abort);
    let answer;
    try {
      answer = { result: await this.#answer(method, params ?? {}, abort.signal) };
    } catch (error) {
      answer = {
        error:
          error instanceof ProtocolError
            ? { code: error.code, message: error.message, data: error.data }
            : { code: INTERNAL_ERROR, message: "The plugin failed to answer" },
      };
    } finally {
      this.#running.delete(id);
    }
    // Nobody waits for the answer to a cancelled request.
    if (!abort.signal.aborted) this.#send({ jsonrpc: "2.0", id, ...answer });
    if (method === "tools/list") this.#reloaded();
  }

  stop() {
    this.#started = false;
    clearTimeout(this.#timer);
  }

  async #answer(method, params, signal) {
    switch (method) {
      case "initialize":
        return {
          protocolVersion: PROTOCOL_VERSIONS.includes(params.protocolVersion)
            ? params.protocolVersion
            : PROTOCOL_VERSIONS[0],
          capabilities: { tools: { listChanged: true } },
          serverInfo: { name: "ha-llm-admin-tools", version: this.#version },
          instructions: INSTRUCTIONS,
        };
      case "ping":
        return {};
      case "tools/list":
        return { tools: await this.#listTools() };
      case "tools/call":
        return params.name === RENEW_TOOL.name
          ? this.#renew()
          : this.#callTool(params, signal);
      default:
        throw new ProtocolError({ code: METHOD_NOT_FOUND, message: "Method not found" });
    }
  }

  async #listTools() {
    try {
      await this.#load();
    } catch (error) {
      // Claude Code would mark the server as failed. It rather keeps the tools it had, and
      // hears of the others once Home Assistant can be reached.
      if (!isExpected(error)) throw error;
    }
    this.#shown = describe(this.#tools);
    this.#announced = undefined;
    return [...this.#tools, RENEW_TOOL];
  }

  async #callTool({ name, arguments: args }, signal) {
    let result;
    try {
      // Not repeated once it may have been sent: it can have changed something, even if
      // its answer got lost.
      result = await this.#ha.request("tools/call", { name, arguments: args ?? {} }, signal);
    } catch (error) {
      if (!(error instanceof HomeAssistantError)) throw error;
      return failure(error.message);
    }
    // A call can fail because the owner changed the tools, and get_capabilities may name
    // tools that Claude does not have yet.
    if (result.isError || name === "get_capabilities") {
      const changes = await this.#check().catch(() => undefined);
      if (changes) {
        await this.#reload;
        result.content = [
          ...(result.content ?? []),
          text(
            "Note from the plugin, not from Home Assistant: your list of tools was out " +
              `of date and was loaded again. ${JSON.stringify(changes)} There is no ` +
              "need to ask the user to reconnect.",
          ),
        ];
      }
    }
    return result;
  }

  async #renew() {
    this.#ha.forgetRefusal();
    const before = this.#shown;
    try {
      await this.#load();
    } catch (error) {
      if (!isExpected(error)) throw error;
      return failure(error.message);
    }
    // Even without a change, in case Claude Code missed an earlier notice.
    this.#announce();
    await this.#reload;
    const answer = {
      tools: this.#tools.length,
      ...(compare(before, describe(this.#tools)) ?? { unchanged: true }),
    };
    if (!this.#tools.length) {
      answer.why_none =
        "Home Assistant offers no tools to the user of the access token, who must be an " +
        "administrator.";
    }
    return { content: [text(JSON.stringify(answer))] };
  }

  // Tell Claude Code to load the tools again if they are not those it has.
  async #check() {
    await this.#load();
    const current = describe(this.#tools);
    const changes = compare(this.#shown, current);
    if (!changes) {
      this.#announced = undefined;
      return undefined;
    }
    // Once for each change, not at every check until Claude Code has loaded them.
    if (!this.#announced || compare(this.#announced, current)) this.#announce();
    return changes;
  }

  #announce() {
    this.#announced = describe(this.#tools);
    // An answer that waits for this gets to Claude together with the tools it speaks of.
    // One that waits already goes on doing so, as it speaks of these tools too.
    this.#reload ??= new Promise((resolve) => {
      this.#reloaded = () => {
        clearTimeout(this.#reloadTimer);
        this.#reload = undefined;
        resolve();
      };
    });
    clearTimeout(this.#reloadTimer);
    this.#reloadTimer = setTimeout(this.#reloaded, this.#reloadMs);
    this.#send({ jsonrpc: "2.0", method: "notifications/tools/list_changed" });
  }

  // Get the tools from Home Assistant, once for all who ask at the same time.
  #load() {
    this.#loading ??= this.#ha
      .request("tools/list")
      .then(
        ({ tools }) => {
          this.#reachable = true;
          this.#tools = tools.filter(({ name }) => name !== RENEW_TOOL.name);
          this.#onTools(this.#tools);
        },
        (error) => {
          if (this.#reachable) {
            this.#reachable = false;
            this.#schedule();
          }
          throw error;
        },
      )
      .finally(() => {
        this.#loading = undefined;
      });
    return this.#loading;
  }

  #schedule() {
    clearTimeout(this.#timer);
    if (!this.#started || !this.#checkMs) return;
    const wait = this.#reachable ? this.#checkMs : Math.min(this.#checkMs, RETRY_MS);
    this.#timer = setTimeout(async () => {
      // What went wrong shows when Claude uses a tool, and the next check may succeed.
      await this.#check().catch(() => {});
      this.#schedule();
    }, wait);
  }
}

const isExpected = (error) =>
  error instanceof HomeAssistantError || error instanceof ProtocolError;
