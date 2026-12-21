// Starts the proxy: Claude Code runs this, and talks to it in lines of JSON.

import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createInterface } from "node:readline";

import { HomeAssistant } from "./home-assistant.mjs";
import { Proxy } from "./proxy.mjs";

const {
  LLM_ADMIN_TOOLS_URL: url,
  LLM_ADMIN_TOOLS_TOKEN: token,
  LLM_ADMIN_TOOLS_CHECK_SECONDS: checkSeconds,
  LLM_ADMIN_TOOLS_DATA: data,
} = process.env;

const { version } = JSON.parse(
  readFileSync(new URL("../.claude-plugin/plugin.json", import.meta.url), "utf8"),
);

// /ha-llm-admin-tools:permissions shows these names. Without them it still works.
function saveTools(tools) {
  if (!data) return;
  const saved = tools.map(({ name, annotations }) => ({
    name,
    readOnly: annotations?.readOnlyHint === true,
  }));
  try {
    writeFileSync(join(data, "tools.json"), JSON.stringify(saved));
  } catch {
    // Nothing depends on it.
  }
}

// Claude Code leaves the reference in place of an option that is not set.
const seconds = checkSeconds?.trim() ? Number(checkSeconds) : NaN;
const proxy = new Proxy({
  ha: new HomeAssistant(url, token),
  send: (message) => process.stdout.write(`${JSON.stringify(message)}\n`),
  onTools: saveTools,
  checkMs: seconds >= 0 ? seconds * 1000 : 60_000,
  version,
});

createInterface({ input: process.stdin })
  .on("line", (line) => {
    let message;
    try {
      message = JSON.parse(line);
    } catch {
      return;
    }
    proxy.handle(message);
  })
  .on("close", () => process.exit(0));
