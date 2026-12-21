// Runs when the user types /ha-llm-admin-tools:permissions, and answers it.
//
// Claude Code only runs this for what the user typed, and the command never gets to the
// model. So the model cannot use it to give itself more.

import { readFileSync } from "node:fs";

import {
  decide,
  DECISIONS,
  isOn,
  matches,
  readChoices,
  readTools,
  TOGGLES,
  writeChoices,
} from "./choices.mjs";

const USAGE = `Usage, after /ha-llm-admin-tools:permissions:
  ask recreate_entity_ids      ask before each call
  allow get_* list_*           never ask; * stands for any text
  deny write_yaml_file         never call
  default recreate_entity_ids  take back your choice for it
  reset                        remove all of your choices made here`;
const AUTHORITY =
  "This only decides what Claude Code does. What the tools may read and change is set " +
  "in Home Assistant, in the settings of LLM Admin Tools, and holds either way.";

function overview(choices) {
  const tools = readTools();
  const toggles = Object.keys(TOGGLES).filter(isOn);
  const groups = [...DECISIONS, undefined].map((decision) => {
    const names = tools
      .filter(({ name }) => decide(choices, name) === decision)
      .map(({ name, readOnly }) => (readOnly ? name : `${name} (can change things)`));
    return names.length
      ? `${decision ?? "left to Claude Code"}: ${names.join(", ")}`
      : undefined;
  });
  return [
    choices.size
      ? `Your choices:\n${[...choices].map(([name, decision]) => `  ${decision} ${name}`).join("\n")}`
      : "You have made no choices here yet.",
    toggles.length
      ? "Turned on in the settings of the plugin, for tools you made no choice for here:\n" +
        toggles.map((toggle) => `  ${toggle}: ${TOGGLES[toggle].join(", ")}`).join("\n")
      : "Nothing is allowed in the settings of the plugin, so Claude Code decides for the rest.",
    tools.length
      ? `For the current tools, that means:\n${groups
          .filter(Boolean)
          .map((group) => `  ${group}`)
          .join("\n")}`
      : "The tools are not known yet: the plugin has not reached Home Assistant so far.",
    USAGE,
    AUTHORITY,
  ].join("\n\n");
}

function change(choices, decision, names) {
  for (const name of names) {
    if (decision === "default") choices.delete(name);
    else choices.set(name, decision);
  }
  writeChoices(choices);
  const tools = readTools();
  const unknown = names.filter(
    (name) => tools.length && !tools.some((tool) => matches(name, tool.name)),
  );
  return [
    `Saved: ${decision} for ${names.join(", ")}. It applies from the next call, in every session.`,
    ...(unknown.length
      ? [`No tool is called ${unknown.join(", ")} right now, so check the name.`]
      : []),
    AUTHORITY,
  ].join("\n\n");
}

function answer(words) {
  if (words.length === 1 && words[0] === "reset") {
    writeChoices(new Map());
    return (
      "Removed all of your choices made here. What you turned on in the settings of the " +
      "plugin still applies, and Claude Code decides for the rest."
    );
  }
  let choices;
  try {
    choices = readChoices();
  } catch {
    return (
      "Your choices cannot be read, so Claude Code asks before every tool. Start over " +
      "with /ha-llm-admin-tools:permissions reset."
    );
  }
  if (!words.length) return overview(choices);
  const [decision, ...names] = words;
  if (
    ![...DECISIONS, "default"].includes(decision) ||
    !names.length ||
    !names.every((name) => /^[\w*-]+$/.test(name))
  ) {
    return USAGE;
  }
  return change(choices, decision, names);
}

const { command_args: args } = JSON.parse(readFileSync(0, "utf8"));
console.log(
  JSON.stringify({
    decision: "block",
    reason: answer((args ?? "").split(/[\s,]+/).filter(Boolean)),
  }),
);
