// Runs before each call of a tool, and answers what the user chose for it.

import { readFileSync } from "node:fs";

import { decide, PREFIX, readChoices } from "./choices.mjs";

const COMMAND = "/ha-llm-admin-tools:permissions";

const { tool_name: fullName } = JSON.parse(readFileSync(0, "utf8"));
const name = fullName.slice(PREFIX.length);

let decision;
let reason;
try {
  decision = decide(readChoices(), name);
  reason =
    decision === "deny"
      ? `The user denies ${name} in Claude Code, with ${COMMAND}. Do not look for ` +
        "another way to do the same."
      : `You chose "${decision}" for ${name}, with ${COMMAND} or in the settings of the plugin.`;
} catch {
  // A choice to deny or ask may be in there, so nothing goes ahead unseen.
  decision = "ask";
  reason = `Your choices for these tools cannot be read. Reset them with ${COMMAND} reset.`;
}

// Without a choice or option for it, the permission rules and mode of Claude Code decide.
if (decision) {
  console.log(
    JSON.stringify({
      hookSpecificOutput: {
        hookEventName: "PreToolUse",
        permissionDecision: decision,
        permissionDecisionReason: reason,
      },
    }),
  );
}
