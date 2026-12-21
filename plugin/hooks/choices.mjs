// What the user chose for each tool: whether Claude Code asks, allows or denies it.

import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";

export const PREFIX = "mcp__plugin_ha-llm-admin-tools_ha__";
// The strictest first.
export const DECISIONS = ["deny", "ask", "allow"];

const file = (name) => join(process.env.CLAUDE_PLUGIN_DATA, name);

function read(name, fallback) {
  let content;
  try {
    content = readFileSync(file(name), "utf8");
  } catch (error) {
    if (error.code === "ENOENT") return fallback;
    throw error;
  }
  return JSON.parse(content);
}

// By name of the tool, which may hold * for any text.
export function readChoices() {
  const choices = read("permissions.json", {});
  if (
    choices === null ||
    typeof choices !== "object" ||
    !Object.values(choices).every((decision) => DECISIONS.includes(decision))
  ) {
    throw new Error("permissions.json holds something else than choices");
  }
  return new Map(Object.entries(choices));
}

export function writeChoices(choices) {
  mkdirSync(process.env.CLAUDE_PLUGIN_DATA, { recursive: true });
  // Replaced in one go, as another session may be reading it.
  const temporary = file(`permissions.${process.pid}.tmp`);
  writeFileSync(temporary, `${JSON.stringify(Object.fromEntries(choices), null, 2)}\n`);
  renameSync(temporary, file("permissions.json"));
}

// The tools the proxy last got from Home Assistant, or none if it never did.
export function readTools() {
  try {
    return read("tools.json", []);
  } catch {
    return [];
  }
}

export function matches(pattern, name) {
  const parts = pattern.split("*").map((part) => part.replace(/\W/g, "\\$&"));
  return new RegExp(`^${parts.join(".*")}$`).test(name);
}

// The choice for the exact name, else the strictest of those with a * that fit.
export function decide(choices, name) {
  if (choices.has(name)) return choices.get(name);
  const fitting = [...choices]
    .filter(([pattern]) => pattern.includes("*") && matches(pattern, name))
    .map(([, decision]) => decision);
  return DECISIONS.find((decision) => fitting.includes(decision));
}
