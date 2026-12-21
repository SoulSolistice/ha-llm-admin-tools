/**
 * The page of LLM Admin Tools: an overview, the settings and the audit log.
 *
 * Plain web components, without a build step or anything from the frontend beyond
 * ha-icon. The settings are steps the server describes as it would for a form, with
 * their texts; the server checks and saves each change.
 *
 * Everything shown is set as text, never as HTML. The audit log holds text written by
 * clients, and an image in there would make the browser of the owner fetch it.
 */

const DOMAIN = "llm_admin_tools";

const PAGES = [
  { id: "overview", title: "Overview", icon: "mdi:view-dashboard-outline" },
  { id: "settings", title: "Settings", icon: "mdi:cog-outline" },
  { id: "audit", title: "Audit log", icon: "mdi:clipboard-text-clock-outline" },
];

const DOCS = "https://github.com/SoulSolistice/ha-llm-admin-tools";
// Where the README says more than the page has room for.
const STEP_DOCS = {
  tools: "#all-tools",
  other_tools: "#tools-of-other-integrations",
  scope: "#what-is-hidden",
  redaction: "#values-that-are-withheld",
  writes: "#what-can-be-changed",
};
const FIELD_DOCS = {
  write_allow_templates: "#templates",
  write_keep_withheld: "#keep-withheld-values",
  write_yaml_paths: "#yaml-files",
  write_yaml_check_changed_only: "#yaml-files",
};

const AUDIT_FILTERS = [
  { id: "all", title: "Everything" },
  { id: "changes", title: "Changes" },
  { id: "reads", title: "Reads" },
  { id: "failed", title: "Failed" },
];
const MAX_AUDIT_ROWS = 200;

const STEP_ICONS = {
  tools: "mdi:tools",
  other_tools: "mdi:puzzle-outline",
  scope: "mdi:eye-off-outline",
  redaction: "mdi:shield-lock-outline",
  writes: "mdi:pencil-lock-outline",
};

// How the fields of a step are grouped into cards. A field not listed here goes into
// a last card, so a setting that a later version adds is never left out.
const CARDS = {
  // One field, whose heading would repeat that of the card.
  tools: [{ fields: ["enabled_tools"] }],
  other_tools: [
    {
      title: "What is passed on",
      icon: "mdi:puzzle-outline",
      fields: ["passthrough_apis", "passthrough_tools"],
    },
    {
      title: "How",
      icon: "mdi:tune-variant",
      fields: ["passthrough_read_only", "passthrough_prompts"],
    },
  ],
  scope: [
    {
      title: "Entities",
      icon: "mdi:shape-outline",
      fields: ["assist_exposed_only", "excluded_domains", "excluded_entities"],
    },
    {
      title: "Places, labels and integrations",
      icon: "mdi:sofa-outline",
      fields: ["excluded_areas", "excluded_labels", "excluded_integrations"],
    },
    { title: "Logs", icon: "mdi:text-box-outline", fields: ["excluded_loggers"] },
  ],
  redaction: [
    {
      title: "What is withheld",
      icon: "mdi:shield-lock-outline",
      fields: [
        "redact_location",
        "redact_personal",
        "redact_network",
        "scrub_esphome_secrets",
      ],
    },
    {
      title: "Your own",
      icon: "mdi:form-textbox-password",
      fields: ["extra_redacted_keys", "extra_redacted_text"],
    },
  ],
  writes: [
    {
      title: "What can be changed",
      icon: "mdi:pencil-outline",
      fields: ["write_subjects", "write_allow_delete"],
    },
    { title: "Services", icon: "mdi:play-box-outline", fields: ["allowed_services"] },
    {
      title: "YAML files",
      icon: "mdi:file-code-outline",
      fields: ["write_yaml_paths", "write_yaml_check_changed_only"],
    },
    {
      title: "Protected",
      icon: "mdi:lock-outline",
      fields: [
        "protected_domains",
        "protected_entities",
        "protected_areas",
        "protected_labels",
        "protected_integrations",
      ],
    },
    {
      title: "Use with care",
      icon: "mdi:alert-outline",
      fields: [
        "write_allow_templates",
        "write_allow_custom_cards",
        "write_keep_withheld",
      ],
    },
  ],
};

const REDACTION_NAMES = {
  redact_location: "location",
  redact_personal: "personal details",
  redact_network: "network details",
  scrub_esphome_secrets: "ESPHome's secrets",
};

// What Scope hides and Changes protects, by the end of the setting's name.
const GROUP_NAMES = [
  ["domains", "domain", "domains"],
  ["entities", "entity", "entities"],
  ["areas", "area", "areas"],
  ["labels", "label", "labels"],
  ["integrations", "integration", "integrations"],
];

const STATE_TEXTS = {
  setup_retry: "It could not start and keeps trying.",
  setup_error: "It failed to start.",
  setup_in_progress: "It is starting.",
  not_loaded: "It is not loaded.",
  failed_unload: "It could not be stopped.",
  migration_error: "Its settings could not be migrated.",
};

const MAX_SUGGESTIONS = 40;
const SAVED_TOAST_MS = 2000;

/** Return an element with attributes, listeners and children; text stays text. */
function h(tag, props = {}, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") element.className = value;
    else if (key === "value") element.value = value;
    else if (key.startsWith("on")) element.addEventListener(key.slice(2), value);
    else element.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child === undefined || child === null || child === false) continue;
    element.append(child instanceof Node ? child : String(child));
  }
  return element;
}

function icon(name, extra = "") {
  return h("ha-icon", { icon: name, class: `icon ${extra}`.trim() });
}

function plural(count, one, many) {
  return `${count} ${count === 1 ? one : many}`;
}

/** Return "a, b and c". */
function listing(items) {
  if (items.length < 2) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

function capitalize(text) {
  return text ? text[0].toUpperCase() + text.slice(1) : text;
}

function same(first, second) {
  return JSON.stringify(first) === JSON.stringify(second);
}

/** Return what kind of control shows a field, from its serialized selector. */
function controlKind(field) {
  const selector = field.selector || {};
  if ("boolean" in selector) return "switch";
  const select = selector.select;
  if (select && select.multiple && select.mode === "list") return "toggles";
  for (const kind of ["select", "entity", "area", "label", "text"]) {
    if (selector[kind] && selector[kind].multiple) return "chips";
  }
  return "unknown";
}

function switchButton(checked, label, onToggle) {
  const button = h(
    "button",
    {
      class: "switch",
      type: "button",
      role: "switch",
      "aria-checked": String(Boolean(checked)),
      "aria-label": label,
      onclick: () => onToggle(button.getAttribute("aria-checked") !== "true"),
    },
    h("span", { class: "knob" })
  );
  return button;
}

function setSwitch(button, checked) {
  button.setAttribute("aria-checked", String(Boolean(checked)));
}

/**
 * One setting: its heading and explanation from the server, its control, and
 * what is wrong with it after a save.
 */
class SettingRow {
  constructor(panel, stepId, field) {
    this.panel = panel;
    this.stepId = stepId;
    this.name = field.name;
    this.kind = controlKind(field);
    this.field = field;
    const description = panel.fieldDescription(stepId, field.name);
    const warning = description.startsWith("Warning:");
    this.errorNode = h("div", { class: "row-error", role: "alert", hidden: true });
    const docs = FIELD_DOCS[field.name];
    this.text = h(
      "div",
      { class: "row-text" },
      h("div", { class: "row-title" }, panel.fieldLabel(stepId, field.name)),
      description &&
        h(
          "div",
          { class: `row-description${warning ? " warning" : ""}` },
          warning && icon("mdi:alert-outline", "small"),
          h(
            "span",
            {},
            description,
            docs && " ",
            docs &&
              h(
                "a",
                { href: `${DOCS}${docs}`, target: "_blank", rel: "noreferrer" },
                "Learn more"
              )
          )
        )
    );
    this.node = h("div", {
      class: `row ${this.kind === "switch" ? "inline" : "stacked"}`,
      "data-field": field.name,
    });
    this.build();
  }

  build() {
    const field = this.field;
    if (this.kind === "switch") {
      this.state = h("span", { class: "switch-state" });
      this.switch = switchButton(
        field.value,
        this.panel.fieldLabel(this.stepId, field.name),
        (checked) => this.change(checked)
      );
      this.node.append(
        this.text,
        h("div", { class: "row-control" }, this.state, this.switch),
        this.errorNode
      );
    } else if (this.kind === "toggles") {
      this.list = h("div", { class: "toggles" });
      this.count = h("span", { class: "count" });
      this.text.querySelector(".row-title").append(this.count);
      // Only where turning everything on is the safe choice.
      this.allOn =
        field.name === "enabled_tools" &&
        h(
          "button",
          {
            type: "button",
            class: "button small",
            onclick: () =>
              this.change(this.panel.selectOptions(this.field).map((o) => o.value)),
          },
          "Turn all on"
        );
      this.node.append(this.text, this.list, this.allOn || "", this.errorNode);
    } else if (this.kind === "chips") {
      this.chips = new ChipsField(this.panel, this.stepId, field, (value) =>
        this.change(value)
      );
      this.node.append(this.text, this.chips.node, this.errorNode);
    } else {
      this.node.append(
        this.text,
        h(
          "div",
          { class: "row-unknown" },
          "This page cannot show this setting yet. Reload the browser after an update."
        ),
        this.errorNode
      );
    }
    this.update(field);
  }

  change(value) {
    this.panel.change(this.stepId, this.name, value);
  }

  update(field) {
    this.field = field;
    if (this.kind === "switch") {
      setSwitch(this.switch, field.value);
      this.state.textContent = field.value ? "on" : "off";
    } else if (this.kind === "toggles") {
      this.renderToggles();
    } else if (this.kind === "chips") {
      this.chips.update(field);
    }
  }

  renderToggles() {
    const options = this.panel.selectOptions(this.field);
    const value = this.field.value || [];
    const on = value.filter((item) => options.some((o) => o.value === item)).length;
    this.count.textContent = options.length ? ` · ${on} of ${options.length} on` : "";
    if (this.allOn) this.allOn.hidden = on >= options.length;
    this.list.replaceChildren(
      ...(options.length
        ? options.map((option) =>
            h(
              "div",
              { class: "toggle" },
              h(
                "div",
                { class: "toggle-text" },
                h("span", {}, option.label),
                option.label !== option.value &&
                  h("span", { class: "secondary mono" }, option.value)
              ),
              switchButton(value.includes(option.value), option.label, (checked) =>
                this.change(
                  checked
                    ? [...value, option.value]
                    : value.filter((item) => item !== option.value)
                )
              )
            )
          )
        : [h("div", { class: "empty" }, "Nothing to choose from right now.")])
    );
  }

  setError(text) {
    this.errorNode.hidden = !text;
    this.errorNode.textContent = text || "";
    this.node.classList.toggle("has-error", Boolean(text));
  }
}

/**
 * A list of values shown as chips, with a field to add one: from the choices it
 * offers, or typed in where the setting takes any value.
 */
class ChipsField {
  constructor(panel, stepId, field, onChange) {
    this.panel = panel;
    this.field = field;
    this.onChange = onChange;
    this.highlighted = 0;
    this.chips = h("div", { class: "chips" });
    this.input = h("input", {
      type: "text",
      class: "chip-input",
      placeholder: this.placeholder(),
      "aria-label": panel.fieldLabel(stepId, field.name),
      autocomplete: "off",
      spellcheck: "false",
      oninput: () => this.suggest(),
      onfocus: () => this.suggest(),
      onblur: () => setTimeout(() => this.close(), 150),
      onkeydown: (event) => this.key(event),
    });
    this.addButton = h(
      "button",
      {
        type: "button",
        class: "add-button",
        hidden: true,
        onclick: () => this.addTyped(),
      },
      icon("mdi:plus", "small"),
      "Add"
    );
    this.list = h("div", { class: "suggestions", role: "listbox", hidden: true });
    this.node = h(
      "div",
      { class: "chips-field" },
      this.chips,
      h("div", { class: "picker" }, this.input, this.addButton, this.list)
    );
  }

  get free() {
    return "text" in (this.field.selector || {});
  }

  get custom() {
    const select = (this.field.selector || {}).select;
    return this.free || Boolean(select && select.custom_value);
  }

  placeholder() {
    const selector = this.field.selector || {};
    if (selector.entity) return "Add an entity…";
    if (selector.area) return "Add an area…";
    if (selector.label) return "Add a label…";
    if (this.free) return "Type and press Enter…";
    return this.custom ? "Choose or type…" : "Choose…";
  }

  update(field) {
    this.field = field;
    const labels = new Map(this.panel.choices(field).map((o) => [o.value, o]));
    this.chips.replaceChildren(
      ...(field.value || []).map((value) => {
        const option = labels.get(value);
        const label = option ? option.label : value;
        return h(
          "span",
          { class: "chip", title: value },
          h("span", { class: "chip-label" }, label),
          option &&
            option.label !== value &&
            h("span", { class: "chip-value mono" }, value),
          h(
            "button",
            {
              type: "button",
              class: "chip-remove",
              "aria-label": `Remove ${label}`,
              onclick: () =>
                this.onChange(field.value.filter((item) => item !== value)),
            },
            icon("mdi:close", "tiny")
          )
        );
      })
    );
  }

  matches() {
    const query = this.input.value.trim().toLowerCase();
    const chosen = new Set(this.field.value || []);
    const found = [];
    for (const option of this.panel.choices(this.field)) {
      if (chosen.has(option.value)) continue;
      if (
        query &&
        !option.label.toLowerCase().includes(query) &&
        !option.value.toLowerCase().includes(query)
      ) {
        continue;
      }
      found.push(option);
      if (found.length >= MAX_SUGGESTIONS) break;
    }
    return found;
  }

  suggest() {
    const typed = this.input.value.trim();
    this.addButton.hidden = !(this.custom && typed);
    if (this.free) return;
    this.found = this.matches();
    this.highlighted = Math.min(this.highlighted, Math.max(this.found.length - 1, 0));
    this.list.replaceChildren(
      ...this.found.map((option, index) =>
        h(
          "div",
          {
            class: `suggestion${index === this.highlighted ? " highlighted" : ""}`,
            role: "option",
            "aria-selected": String(index === this.highlighted),
            onmousedown: (event) => {
              event.preventDefault();
              this.add(option.value);
            },
          },
          h("span", {}, option.label),
          option.label !== option.value &&
            h("span", { class: "secondary mono" }, option.value)
        )
      ),
      ...(this.found.length
        ? []
        : [
            h(
              "div",
              { class: "suggestion empty" },
              typed && this.custom
                ? `Press Enter to add “${typed}”`
                : "Nothing matches."
            ),
          ])
    );
    this.list.hidden = false;
  }

  close() {
    this.list.hidden = true;
  }

  key(event) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (!this.found || !this.found.length) return;
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      this.highlighted =
        (this.highlighted + step + this.found.length) % this.found.length;
      this.suggest();
    } else if (event.key === "Enter") {
      event.preventDefault();
      const typed = this.input.value.trim();
      const exact =
        this.found && this.found.find((o) => o.value.toLowerCase() === typed.toLowerCase());
      if (exact) this.add(exact.value);
      else if (this.custom && typed) this.addTyped();
      else if (this.found && this.found.length) {
        this.add(this.found[this.highlighted].value);
      }
    } else if (event.key === "Escape") {
      this.close();
    }
  }

  addTyped() {
    const typed = this.input.value.trim();
    if (typed) this.add(typed);
  }

  add(value) {
    this.input.value = "";
    this.highlighted = 0;
    this.addButton.hidden = true;
    this.close();
    if (!(this.field.value || []).includes(value)) {
      this.onChange([...(this.field.value || []), value]);
    }
    this.input.focus();
  }
}

class LlmAdminToolsPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._page = "overview";
    this._stepId = null;
    this._settings = null;
    this._audit = null;
    this._auditFilter = "all";
    this._auditQuery = "";
    this._loadError = null;
    this._rows = new Map();
    this._baseError = null;
    this._confirmed = {};
    // Changes not sent yet, by step; they outlast an answer to an earlier save.
    this._edits = {};
    this._pending = new Set();
    this._queue = Promise.resolve();
    this._saving = 0;
    this._highlight = null;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._load();
  }

  get hass() {
    return this._hass;
  }

  set narrow(narrow) {
    if (this._narrow === narrow) return;
    this._narrow = narrow;
    this.toggleAttribute("narrow", Boolean(narrow));
  }

  set route(route) {
    this._route = route;
    const parts = ((route && route.path) || "").split("/").filter(Boolean);
    let page = parts[0];
    if (!PAGES.some((item) => item.id === page)) page = "overview";
    const stepId = parts[1] || null;
    if (page === this._page && (stepId || this._stepId) === this._stepId && this._rendered) {
      return;
    }
    this._show(page, stepId);
  }

  set panel(panel) {
    this._panel = panel;
  }

  connectedCallback() {
    this._render();
  }

  // ---- Data ----

  async _load() {
    this._loadError = null;
    try {
      const [settings, audit] = await Promise.all([
        this._hass.callWS({
          type: `${DOMAIN}/settings`,
          language: this._hass.language,
        }),
        this._hass.callWS({ type: `${DOMAIN}/audit_log` }),
      ]);
      this._setSettings(settings);
      this._audit = audit;
    } catch (err) {
      this._loadError = (err && err.message) || String(err);
    }
    this._render();
  }

  async _loadAudit() {
    try {
      this._audit = await this._hass.callWS({ type: `${DOMAIN}/audit_log` });
    } catch (err) {
      this._toast(`The audit log could not be read: ${(err && err.message) || err}`, "error");
    }
    if (this._page === "audit") this._renderAudit();
    else if (this._page === "overview") this._render();
  }

  async _renew() {
    this._toast("Renewing…", "busy");
    try {
      const { renewed } = await this._hass.callWS({ type: `${DOMAIN}/renew` });
      this._toast(
        renewed
          ? "Renewed: clients on SSE connect again. Reconnect those on Streamable HTTP in the client."
          : "The MCP Server integration is not running, so there is nothing to renew.",
        renewed ? "done-long" : "error"
      );
    } catch (err) {
      this._toast(`Not renewed: ${(err && err.message) || err}`, "error");
    }
  }

  _setSettings(settings) {
    const { errors, placeholders, ...rest } = settings;
    this._settings = { ...(this._settings || {}), ...rest };
    for (const step of this._settings.steps) {
      this._confirmed[step.id] = Object.fromEntries(
        step.fields.map((field) => [field.name, field.value])
      );
    }
    this._applyEdits();
  }

  /** Show again what was changed after the last save was sent; it is saved next. */
  _applyEdits() {
    for (const [stepId, edits] of Object.entries(this._edits)) {
      const step = this.step(stepId);
      for (const field of (step && step.fields) || []) {
        if (field.name in edits) field.value = edits[field.name];
      }
    }
  }

  step(stepId) {
    return this._settings && this._settings.steps.find((step) => step.id === stepId);
  }

  value(stepId, name) {
    const step = this.step(stepId);
    const field = step && step.fields.find((item) => item.name === name);
    return field ? field.value : undefined;
  }

  text(key, fallback = "") {
    const texts = (this._settings && this._settings.texts) || {};
    return key in texts ? texts[key] : fallback;
  }

  fieldLabel(stepId, name) {
    return this.text(`options.step.${stepId}.data.${name}`, name);
  }

  fieldDescription(stepId, name) {
    return this.text(`options.step.${stepId}.data_description.${name}`);
  }

  stepTitle(stepId) {
    return this.text(`options.step.${stepId}.title`, stepId);
  }

  errorText(key, placeholders = {}) {
    let text = this.text(`options.error.${key}`, key);
    for (const [name, value] of Object.entries(placeholders)) {
      text = text.split(`{${name}}`).join(value);
    }
    return text;
  }

  /** Return the options of a select field, labelled by the menu's texts. */
  selectOptions(field) {
    const select = (field.selector || {}).select || {};
    const options = (select.options || []).map((option) => {
      if (typeof option === "string") {
        const label = select.translation_key
          ? this.text(`selector.${select.translation_key}.options.${option}`, option)
          : option;
        return { value: option, label };
      }
      return { value: option.value, label: option.label };
    });
    if (select.sort) options.sort((a, b) => a.label.localeCompare(b.label));
    return options;
  }

  /** Return what a field of chips can hold, or nothing for one of free text. */
  choices(field) {
    const selector = field.selector || {};
    if (selector.select) return this.selectOptions(field);
    if (selector.area) return this._settings.areas || [];
    if (selector.label) return this._settings.labels || [];
    if (selector.entity) return this._entityOptions();
    return [];
  }

  _entityOptions() {
    const hass = this._hass;
    if (this._entityCache && this._entityCache.states === hass.states) {
      return this._entityCache.options;
    }
    const ids = new Set([
      ...Object.keys(hass.states || {}),
      ...Object.keys(hass.entities || {}),
    ]);
    const options = [...ids].sort().map((id) => {
      const state = hass.states[id];
      const entry = hass.entities && hass.entities[id];
      const name =
        (state && state.attributes && state.attributes.friendly_name) ||
        (entry && entry.name) ||
        id;
      return { value: id, label: name };
    });
    this._entityCache = { states: hass.states, options };
    return options;
  }

  // ---- Saving ----

  /** Show a change at once, and save the step it belongs to after earlier saves. */
  change(stepId, name, value) {
    const step = this.step(stepId);
    const field = step.fields.find((item) => item.name === name);
    field.value = value;
    this._edits[stepId] = { ...(this._edits[stepId] || {}), [name]: value };
    const row = this._rows.get(name);
    if (row && row.stepId === stepId) row.update(field);
    if (this._pending.has(stepId)) return;
    this._pending.add(stepId);
    this._queue = this._queue.then(() => {
      this._pending.delete(stepId);
      return this._save(stepId);
    });
  }

  async _save(stepId) {
    const step = this.step(stepId);
    const values = Object.fromEntries(step.fields.map((field) => [field.name, field.value]));
    delete this._edits[stepId];
    this._saving += 1;
    this._toast("Saving…", "busy");
    let result;
    try {
      result = await this._hass.callWS({
        type: `${DOMAIN}/settings/save`,
        step: stepId,
        values,
      });
    } catch (err) {
      result = { errors: { base: "" }, failure: (err && err.message) || String(err) };
    }
    this._saving -= 1;
    const errors = result.errors || {};
    if (Object.keys(errors).length) {
      this._revert(stepId);
      const texts = Object.fromEntries(
        Object.entries(errors).map(([name, key]) => [
          name,
          result.failure || this.errorText(key, result.placeholders),
        ])
      );
      this._showErrors(stepId, texts);
      this._toast("Not saved", "error");
      return;
    }
    const state = this._settings.state;
    this._setSettings(result);
    this._showErrors(stepId, {});
    this._refreshRows();
    if (state !== this._settings.state) this._renderBanner();
    if (!this._saving) this._toast("Saved", "done");
  }

  _revert(stepId) {
    const confirmed = this._confirmed[stepId] || {};
    for (const field of this.step(stepId).fields) {
      if (field.name in confirmed) field.value = confirmed[field.name];
    }
    this._applyEdits();
    this._refreshRows();
  }

  _refreshRows() {
    for (const row of this._rows.values()) {
      const field = this.step(row.stepId).fields.find((item) => item.name === row.name);
      if (field) row.update(field);
    }
  }

  _showErrors(stepId, texts) {
    const { base, ...fields } = texts;
    for (const row of this._rows.values()) {
      if (row.stepId === stepId) row.setError(fields[row.name]);
    }
    const unshown = Object.entries(fields)
      .filter(([name]) => !this._rows.has(name))
      .map(([, text]) => text);
    this._baseError =
      base !== undefined || unshown.length
        ? [base, ...unshown].filter(Boolean).join(" ") || "This could not be saved."
        : null;
    if (this._baseErrorNode) {
      this._baseErrorNode.hidden = !this._baseError;
      this._baseErrorNode.textContent = this._baseError || "";
    }
  }

  // ---- Navigation ----

  _navigate(page, stepId = null, field = null) {
    const prefix = (this._route && this._route.prefix) || "/llm-admin-tools";
    const path = `${prefix}/${page}${stepId ? `/${stepId}` : ""}`;
    this._highlight = field;
    if (this._page !== page || this._stepId !== stepId) this._show(page, stepId);
    else this._flash();
    history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }

  _show(page, stepId) {
    if (page !== this._page || stepId !== this._stepId) this._baseError = null;
    this._page = page;
    this._stepId = stepId;
    this._render();
    // What clients did changes while the page is open.
    if (page !== "settings" && this._settings) this._loadAudit();
  }

  _flash() {
    const name = this._highlight;
    this._highlight = null;
    const row = name && this._rows.get(name);
    if (!row) return;
    requestAnimationFrame(() => {
      row.node.scrollIntoView({ behavior: "smooth", block: "center" });
      row.node.classList.remove("flash");
      void row.node.offsetWidth;
      row.node.classList.add("flash");
    });
  }

  // ---- Rendering ----

  _render() {
    if (!this.shadowRoot) return;
    this._rendered = true;
    this._rows = new Map();
    this._baseErrorNode = null;
    this._bannerNode = h("div", { class: "banner-slot" });
    const content = h("div", { class: "content" }, this._nav(), this._bannerNode);
    if (this._loadError) {
      content.append(this._failure());
    } else if (!this._settings) {
      content.append(h("div", { class: "loading" }, "Loading…"));
    } else if (this._page === "settings") {
      content.append(this._settingsPage());
    } else if (this._page === "audit") {
      content.append(this._auditPage());
    } else {
      content.append(this._overviewPage());
    }
    this._toastNode = this._toastNode || h("div", { class: "toast", role: "status", hidden: true });
    this.shadowRoot.replaceChildren(
      h("style", {}, STYLES),
      this._toolbar(),
      content,
      this._toastNode
    );
    this._renderBanner();
    if (this._page === "settings" && this._highlight) this._flash();
  }

  _toolbar() {
    return h(
      "div",
      { class: "toolbar" },
      h(
        "button",
        {
          type: "button",
          class: "menu-button",
          "aria-label": "Sidebar",
          onclick: () =>
            this.dispatchEvent(
              new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true })
            ),
        },
        icon("mdi:menu")
      ),
      h("div", { class: "toolbar-title" }, "LLM Admin Tools"),
      h(
        "button",
        {
          type: "button",
          class: "icon-button",
          title: "Read again",
          "aria-label": "Read again",
          onclick: () => this._load(),
        },
        icon("mdi:refresh")
      )
    );
  }

  _nav() {
    return h(
      "nav",
      { class: "pills", "aria-label": "Pages" },
      PAGES.map((page) =>
        h(
          "button",
          {
            type: "button",
            class: `pill${page.id === this._page ? " active" : ""}`,
            "aria-current": page.id === this._page ? "page" : false,
            onclick: () => this._navigate(page.id),
          },
          icon(page.icon, "small"),
          page.title
        )
      )
    );
  }

  _renderBanner() {
    if (!this._bannerNode) return;
    const state = this._settings && this._settings.state;
    this._bannerNode.replaceChildren(
      ...(state && state !== "loaded"
        ? [
            h(
              "div",
              { class: "banner" },
              icon("mdi:alert-circle-outline"),
              h(
                "div",
                {},
                h(
                  "strong",
                  {},
                  `LLM Admin Tools is not running. ${STATE_TEXTS[state] || `(${state})`}`
                ),
                h(
                  "div",
                  {},
                  "Clients get none of its tools now. You can still change the settings: they apply once it runs, and a change starts it again."
                )
              )
            ),
          ]
        : [])
    );
  }

  _failure() {
    return h(
      "div",
      { class: "card padded failure" },
      h("h2", {}, "The settings could not be read"),
      h("p", { class: "muted" }, this._loadError),
      h(
        "button",
        { type: "button", class: "button primary", onclick: () => this._load() },
        icon("mdi:refresh", "small"),
        "Try again"
      )
    );
  }

  // ---- Overview ----

  _posture() {
    const subjects = this.value("writes", "write_subjects") || [];
    const warnings = this._notices().filter((notice) => notice.level === "warning");
    if (warnings.length) return { level: "warning", eyebrow: "Read the warnings" };
    if (subjects.length) return { level: "change", eyebrow: "Can change things" };
    return { level: "read", eyebrow: "Read only" };
  }

  _notices() {
    const v = (step, name) => this.value(step, name);
    const subjects = v("writes", "write_subjects") || [];
    const notices = [];
    const add = (level, text, step, field) => notices.push({ level, text, step, field });
    if (v("writes", "write_allow_templates")) {
      add(
        "warning",
        "Templates are allowed: a client that changes things can read what redaction withholds.",
        "writes",
        "write_allow_templates"
      );
    }
    if (v("writes", "write_allow_custom_cards")) {
      add(
        "warning",
        "Custom cards are allowed on dashboards that clients write. They run in the browser of whoever opens them.",
        "writes",
        "write_allow_custom_cards"
      );
    }
    if (v("writes", "write_keep_withheld")) {
      add(
        "warning",
        "Withheld values are kept when a client writes back what it read. A changed template next to one could pass it on.",
        "writes",
        "write_keep_withheld"
      );
    }
    if (v("writes", "write_yaml_check_changed_only") && subjects.includes("yaml_files")) {
      add(
        "warning",
        "Only what changes in a YAML file is checked.",
        "writes",
        "write_yaml_check_changed_only"
      );
    }
    if ((v("writes", "allowed_services") || []).includes("*") && subjects.includes("services")) {
      add(
        "warning",
        "Every service can be called, apart from those of homeassistant and hassio.",
        "writes",
        "allowed_services"
      );
    }
    const passing =
      (v("other_tools", "passthrough_apis") || []).length +
      (v("other_tools", "passthrough_tools") || []).length;
    if (passing && v("other_tools", "passthrough_read_only") === false) {
      add(
        "warning",
        "Tools of other integrations that can change things are passed on, without a reason or a dry run.",
        "other_tools",
        "passthrough_read_only"
      );
    }
    if (v("redaction", "redact_location") === false) {
      add("info", "Location is not withheld.", "redaction", "redact_location");
    }
    if (v("redaction", "redact_personal") === false) {
      add("info", "Personal details are not withheld.", "redaction", "redact_personal");
    }
    if (subjects.length && v("writes", "write_allow_delete")) {
      add("info", "Clients can delete what they can change.", "writes", "write_allow_delete");
    }
    return notices;
  }

  _summaries() {
    const v = (step, name) => this.value(step, name) || [];
    const tools = this.step("tools");
    const toolsField = tools && tools.fields.find((f) => f.name === "enabled_tools");
    const toolsTotal = toolsField ? this.selectOptions(toolsField).length : 0;
    const toolsOn = v("tools", "enabled_tools").length;

    const apis = v("other_tools", "passthrough_apis").length;
    const single = v("other_tools", "passthrough_tools").length;
    let other = "Nothing is passed on";
    if (apis || single) {
      const parts = [];
      if (apis) parts.push(plural(apis, "whole API or integration", "whole APIs or integrations"));
      if (single) parts.push(plural(single, "single tool", "single tools"));
      other = `${capitalize(listing(parts))} passed on${
        this.value("other_tools", "passthrough_read_only") === false ? "" : ", only tools that read"
      }`;
    }

    const counted = (step, prefix) =>
      listing(
        GROUP_NAMES.map(([name, one, many]) => [v(step, `${prefix}_${name}`).length, one, many])
          .filter(([count]) => count)
          .map(([count, one, many]) => plural(count, one, many))
      );
    const assist = this.value("scope", "assist_exposed_only");
    const scopeParts = [];
    if (assist) scopeParts.push("Only what is exposed to Assist");
    const hidden = counted("scope", "excluded");
    if (hidden) scopeParts.push(`${hidden} hidden`);
    const loggers = v("scope", "excluded_loggers").length;
    if (loggers) scopeParts.push(plural(loggers, "logger hidden", "loggers hidden"));
    const scope = scopeParts.length ? scopeParts.join(" · ") : "Everything is visible";

    const withheld = Object.entries(REDACTION_NAMES)
      .filter(([name]) => this.value("redaction", name))
      .map(([, text]) => text);
    const own =
      v("redaction", "extra_redacted_keys").length + v("redaction", "extra_redacted_text").length;
    const redaction = `${capitalize(listing(["credentials", ...withheld]))}${
      own ? ` · ${own} of your own` : ""
    }`;

    const subjects = v("writes", "write_subjects").length;
    let writes = "Nothing can be changed";
    if (subjects) {
      writes = `${plural(subjects, "kind of thing", "kinds of things")} can be changed`;
      const guarded = counted("writes", "protected");
      if (guarded) writes += ` · ${guarded} protected`;
    }

    return {
      tools: toolsOn >= toolsTotal ? `All ${toolsTotal} offered` : `${toolsOn} of ${toolsTotal} offered`,
      other_tools: other,
      scope,
      redaction,
      writes,
    };
  }

  _headline() {
    const subjects = this.value("writes", "write_subjects") || [];
    if (!subjects.length) return "Clients can read your home, and change nothing";
    return `Clients can read your home, and change ${
      subjects.length === 1 ? "one kind of thing" : `${subjects.length} kinds of things`
    }`;
  }

  _withheldLine() {
    const on = Object.entries(REDACTION_NAMES)
      .filter(([name]) => this.value("redaction", name))
      .map(([, text]) => text);
    const own =
      (this.value("redaction", "extra_redacted_keys") || []).length +
      (this.value("redaction", "extra_redacted_text") || []).length;
    if (own) on.push(`${plural(own, "value", "values")} of your own`);
    return on.length
      ? `Credentials are always withheld, and so ${on.length === 1 ? "is" : "are"} ${listing(on)}.`
      : "Credentials are always withheld. Nothing else is.";
  }

  _overviewPage() {
    const posture = this._posture();
    const notices = this._notices();
    const summaries = this._summaries();
    const subjects = this.value("writes", "write_subjects") || [];
    const subjectField = this.step("writes").fields.find((f) => f.name === "write_subjects");
    const subjectLabels = new Map(
      (subjectField ? this.selectOptions(subjectField) : []).map((o) => [o.value, o.label])
    );
    return h(
      "div",
      { class: "page" },
      h(
        "section",
        { class: `hero ${posture.level}` },
        h("div", { class: "hero-ring" }, icon("mdi:shield-key-outline", "hero-icon")),
        h(
          "div",
          { class: "hero-text" },
          h("div", { class: "eyebrow" }, posture.eyebrow),
          h("h1", {}, this._headline()),
          h("p", { class: "lead" }, this._withheldLine()),
          subjects.length > 0 &&
            h(
              "div",
              { class: "tags" },
              subjects.map((subject) =>
                h("span", { class: "tag" }, (subjectLabels.get(subject) || subject).split(":")[0])
              )
            ),
          h(
            "div",
            { class: "hero-actions" },
            h(
              "button",
              { type: "button", class: "button", onclick: () => this._navigate("settings") },
              icon("mdi:cog-outline", "small"),
              "Open the settings"
            ),
            h(
              "button",
              { type: "button", class: "button", onclick: () => this._navigate("audit") },
              icon("mdi:clipboard-text-clock-outline", "small"),
              "Show the audit log"
            )
          ),
          h(
            "div",
            { class: "meta" },
            h("span", {}, summaries.tools.replace("offered", "tools offered")),
            h("span", {}, `Version ${this._settings.version}`),
            h("span", {}, "Only administrators can call them")
          )
        )
      ),
      this._noticesCard(notices),
      h("h2", { class: "section-title" }, "At a glance"),
      h(
        "div",
        { class: "tiles" },
        this._settings.steps.map((step) =>
          h(
            "button",
            {
              type: "button",
              class: "tile",
              onclick: () => this._navigate("settings", step.id),
            },
            h("span", { class: "tile-icon" }, icon(STEP_ICONS[step.id] || "mdi:cog-outline")),
            h(
              "span",
              { class: "tile-text" },
              h("span", { class: "tile-title" }, this.stepTitle(step.id)),
              h("span", { class: "tile-summary" }, summaries[step.id] || "")
            ),
            icon("mdi:chevron-right", "chevron")
          )
        )
      ),
      this._recentCard(),
      this._connectionsCard()
    );
  }

  _renewButton() {
    return h(
      "button",
      { type: "button", class: "button small", onclick: () => this._renew() },
      icon("mdi:connection", "small"),
      "Renew client connections"
    );
  }

  _connectionsCard() {
    const servers = this._settings.mcp_servers || 0;
    return h(
      "section",
      { class: "card" },
      h(
        "div",
        { class: "card-header" },
        icon("mdi:connection"),
        h("h2", {}, "Client connections"),
        h("span", { class: "push" }, this._renewButton())
      ),
      h(
        "p",
        { class: "padded lead" },
        servers
          ? "A client keeps the tools it listed when it connected. Renewing reloads the MCP server: clients on SSE connect again and get the current tools. A client on Streamable HTTP, such as Claude Code, gets them once you reconnect it there. Clients can ask for this themselves, with renew_connection."
          : "The MCP Server integration is not running, so no client is connected through it."
      )
    );
  }

  _noticesCard(notices) {
    return h(
      "section",
      { class: "card" },
      h(
        "div",
        { class: "card-header" },
        icon("mdi:eye-outline"),
        h("h2", {}, "Worth a look"),
        h(
          "span",
          { class: "muted header-note" },
          "Settings that let clients do more than they can at first."
        )
      ),
      notices.length
        ? notices.map((notice) =>
            h(
              "div",
              { class: `notice ${notice.level}` },
              icon(notice.level === "warning" ? "mdi:alert-outline" : "mdi:information-outline"),
              h("span", { class: "notice-text" }, notice.text),
              h(
                "button",
                {
                  type: "button",
                  class: "button small",
                  onclick: () => this._navigate("settings", notice.step, notice.field),
                },
                "Show the setting"
              )
            )
          )
        : h(
            "div",
            { class: "notice calm" },
            icon("mdi:check-circle-outline"),
            h("span", { class: "notice-text" }, "Nothing stands out: none of those settings is on.")
          )
    );
  }

  _recentCard() {
    const audit = this._audit;
    const changes = ((audit && audit.entries) || []).filter((entry) => entry.changes.length);
    return h(
      "section",
      { class: "card" },
      h(
        "div",
        { class: "card-header" },
        icon("mdi:history"),
        h("h2", {}, "Recent changes"),
        h(
          "button",
          {
            type: "button",
            class: "button small push",
            onclick: () => this._navigate("audit"),
          },
          "Show all"
        )
      ),
      changes.length
        ? changes.slice(0, 5).map((entry) => this._auditRow(entry))
        : h(
            "div",
            { class: "empty padded" },
            audit && !audit.loaded
              ? "Nothing to show while LLM Admin Tools is not running."
              : "No client has changed anything yet."
          )
    );
  }

  // ---- Settings ----

  _settingsPage() {
    const steps = this._settings.steps;
    if (!steps.some((step) => step.id === this._stepId)) this._stepId = steps[0].id;
    const step = this.step(this._stepId);
    this._baseErrorNode = h("div", { class: "base-error", role: "alert", hidden: true });
    const description = this.text(`options.step.${step.id}.description`);
    const page = h(
      "div",
      { class: "page" },
      h(
        "div",
        { class: "page-head" },
        h("h1", {}, "Settings"),
        this._renewButton()
      ),
      h(
        "p",
        { class: "lead" },
        "What LLM clients can see and do. A change is saved by itself and applies at once. A tool you turn off can no longer be called, but clients keep listing it until they reconnect: renew their connections when you are done."
      ),
      h(
        "div",
        { class: "chips-nav", role: "tablist" },
        steps.map((item) =>
          h(
            "button",
            {
              type: "button",
              role: "tab",
              class: `nav-chip${item.id === step.id ? " active" : ""}`,
              "aria-selected": String(item.id === step.id),
              onclick: () => this._navigate("settings", item.id),
            },
            icon(STEP_ICONS[item.id] || "mdi:cog-outline", "small"),
            this.stepTitle(item.id)
          )
        )
      ),
      h("h2", { class: "step-title" }, this.stepTitle(step.id)),
      (description || STEP_DOCS[step.id]) &&
        h(
          "p",
          { class: "lead" },
          description,
          STEP_DOCS[step.id] && " ",
          STEP_DOCS[step.id] &&
            h(
              "a",
              { href: `${DOCS}${STEP_DOCS[step.id]}`, target: "_blank", rel: "noreferrer" },
              "Learn more"
            )
        ),
      this._baseErrorNode,
      this._cards(step)
    );
    if (this._baseError) {
      this._baseErrorNode.hidden = false;
      this._baseErrorNode.textContent = this._baseError;
    }
    return page;
  }

  _cards(step) {
    const groups = CARDS[step.id] || [];
    const listed = new Set(groups.flatMap((group) => group.fields));
    const rest = step.fields.filter((field) => !listed.has(field.name));
    const all = [
      ...groups,
      ...(rest.length ? [{ title: "More", icon: "mdi:dots-horizontal", fields: rest.map((f) => f.name) }] : []),
    ];
    return all
      .map((group) => {
        const fields = group.fields
          .map((name) => step.fields.find((field) => field.name === name))
          .filter(Boolean);
        if (!fields.length) return null;
        return h(
          "section",
          { class: "card" },
          group.title &&
            h("div", { class: "card-header" }, icon(group.icon), h("h3", {}, group.title)),
          fields.map((field) => {
            const row = new SettingRow(this, step.id, field);
            this._rows.set(field.name, row);
            return row.node;
          })
        );
      })
      .filter(Boolean);
  }

  // ---- Audit log ----

  _auditPage() {
    this._auditListNode = h("div", { class: "audit-list" });
    this._auditCountNode = h("span", { class: "count-badge" });
    const page = h(
      "div",
      { class: "page" },
      h(
        "div",
        { class: "page-head" },
        h("h1", {}, "Audit log"),
        h(
          "button",
          { type: "button", class: "button small", onclick: () => this._loadAudit() },
          icon("mdi:refresh", "small"),
          "Read again"
        )
      ),
      h(
        "p",
        { class: "lead" },
        "Every tool call of clients, newest first: what it changed, the reason given, and who made it. The text comes from clients, so read it as such. It is left out of diagnostics, as those are often shared."
      ),
      h(
        "section",
        { class: "card" },
        h(
          "div",
          { class: "card-header audit-tools" },
          h(
            "div",
            { class: "filters", role: "tablist" },
            AUDIT_FILTERS.map((filter) =>
              h(
                "button",
                {
                  type: "button",
                  role: "tab",
                  class: `nav-chip small${filter.id === this._auditFilter ? " active" : ""}`,
                  "aria-selected": String(filter.id === this._auditFilter),
                  "data-filter": filter.id,
                  onclick: (event) => {
                    this._auditFilter = filter.id;
                    for (const chip of event.currentTarget.parentNode.children) {
                      const active = chip.dataset.filter === filter.id;
                      chip.classList.toggle("active", active);
                      chip.setAttribute("aria-selected", String(active));
                    }
                    this._renderAudit();
                  },
                },
                filter.title
              )
            )
          ),
          h("input", {
            type: "search",
            class: "search",
            placeholder: "Search tool, change, reason or user…",
            "aria-label": "Search the audit log",
            value: this._auditQuery,
            oninput: (event) => {
              this._auditQuery = event.currentTarget.value;
              this._renderAudit();
            },
          }),
          this._auditCountNode
        ),
        this._auditListNode
      )
    );
    this._renderAudit();
    return page;
  }

  _renderAudit() {
    if (!this._auditListNode) return;
    const audit = this._audit;
    const query = this._auditQuery.trim().toLowerCase();
    const shown = ((audit && audit.entries) || []).filter((entry) => {
      if (this._auditFilter === "changes" && !entry.changes.length) return false;
      if (this._auditFilter === "reads" && entry.changes.length) return false;
      if (this._auditFilter === "failed" && entry.success) return false;
      if (!query) return true;
      return [
        entry.tool,
        this._toolLabel(entry.tool),
        entry.reason,
        entry.user,
        ...entry.changes.map((change) => change.summary),
      ].some((text) => text && text.toLowerCase().includes(query));
    });
    this._auditCountNode.textContent = String(shown.length);
    this._auditListNode.replaceChildren(
      ...(shown.length
        ? [
            ...shown.slice(0, MAX_AUDIT_ROWS).map((entry) => this._auditRow(entry)),
            ...(shown.length > MAX_AUDIT_ROWS
              ? [
                  h(
                    "div",
                    { class: "empty padded" },
                    `${shown.length - MAX_AUDIT_ROWS} more. Search or filter to find them.`
                  ),
                ]
              : []),
          ]
        : [
            h(
              "div",
              { class: "empty padded" },
              audit && !audit.loaded
                ? "Nothing to show while LLM Admin Tools is not running."
                : (audit && audit.entries.length)
                  ? "Nothing matches."
                  : "No client has called a tool yet."
            ),
          ])
    );
  }

  _toolLabel(tool) {
    // Tools that change things have no label of their own, as they are not chosen.
    return this.text(`selector.tool.options.${tool}`, capitalize(tool.split("_").join(" ")));
  }

  _auditRow(entry) {
    const changed = entry.changes.length > 0;
    return h(
      "div",
      { class: "record" },
      h(
        "span",
        {
          class: `outcome ${entry.success ? "ok" : "failed"}`,
          title: entry.success ? "Done" : "Failed",
        },
        icon(entry.success ? "mdi:check" : "mdi:close", "tiny")
      ),
      h(
        "div",
        { class: "record-text" },
        changed
          ? entry.changes.map((change) =>
              h(
                "div",
                { class: `record-title${change.success ? "" : " failed-text"}` },
                change.summary
              )
            )
          : h("div", { class: "record-title" }, this._toolLabel(entry.tool)),
        entry.reason && h("div", { class: "record-reason" }, entry.reason),
        h(
          "div",
          { class: "record-meta" },
          changed && h("span", { class: "kind-badge" }, "Change"),
          this._time(entry.timestamp),
          " · ",
          h("span", { class: "mono" }, entry.tool),
          entry.user ? ` · ${entry.user}` : "",
          entry.success ? "" : " · failed"
        )
      )
    );
  }

  _time(timestamp) {
    const date = new Date(timestamp);
    if (Number.isNaN(date.getTime())) return String(timestamp);
    const locale = (this._hass.locale && this._hass.locale.language) || this._hass.language;
    try {
      return date.toLocaleString(locale, { dateStyle: "medium", timeStyle: "short" });
    } catch (err) {
      return date.toLocaleString();
    }
  }

  // ---- Toast ----

  _toast(text, kind) {
    const node = this._toastNode;
    if (!node) return;
    clearTimeout(this._toastTimer);
    node.className = `toast ${kind}`;
    node.textContent = text;
    node.hidden = false;
    if (kind === "done") {
      this._toastTimer = setTimeout(() => {
        node.hidden = true;
      }, SAVED_TOAST_MS);
    } else if (kind === "error" || kind === "done-long") {
      this._toastTimer = setTimeout(() => {
        node.hidden = true;
      }, SAVED_TOAST_MS * 3);
    }
  }
}

const STYLES = `
:host {
  --lat-accent: var(--primary-color, #03a9f4);
  --lat-card: var(--card-background-color, var(--ha-card-background, #fff));
  --lat-text: var(--primary-text-color, #212121);
  --lat-muted: var(--secondary-text-color, #727272);
  --lat-divider: var(--divider-color, rgba(0, 0, 0, 0.12));
  --lat-warning: var(--warning-color, #ffa600);
  --lat-error: var(--error-color, #db4437);
  --lat-success: var(--success-color, #43a047);
  --lat-radius: var(--ha-card-border-radius, 12px);
  --lat-soft: color-mix(in srgb, var(--lat-text) 5%, transparent);
  display: block;
  height: 100%;
  overflow-y: auto;
  background: var(--primary-background-color, #fafafa);
  color: var(--lat-text);
  font-family: var(--ha-font-family-body, Roboto, "Noto Sans", sans-serif);
  -webkit-font-smoothing: antialiased;
}
* { box-sizing: border-box; }
button { font: inherit; color: inherit; }
.icon { --mdc-icon-size: 22px; display: inline-flex; flex: none; }
.icon.small { --mdc-icon-size: 18px; }
.icon.tiny { --mdc-icon-size: 14px; }
.mono { font-family: var(--ha-font-family-code, ui-monospace, "Roboto Mono", monospace); }
.muted, .secondary { color: var(--lat-muted); }
.secondary { font-size: 0.85em; }

.toolbar {
  position: sticky;
  top: 0;
  z-index: 3;
  display: flex;
  align-items: center;
  gap: 8px;
  height: var(--header-height, 56px);
  padding: 0 12px;
  background: var(--app-header-background-color, var(--primary-background-color));
  color: var(--app-header-text-color, var(--lat-text));
  border-bottom: 1px solid var(--app-header-border-bottom, transparent);
}
.toolbar-title { flex: 1; font-size: 20px; font-weight: 400; padding-left: 8px; }
.menu-button, .icon-button {
  border: none;
  background: none;
  cursor: pointer;
  border-radius: 50%;
  width: 40px;
  height: 40px;
  align-items: center;
  justify-content: center;
  display: inline-flex;
}
:host(:not([narrow])) .menu-button { display: none; }
.menu-button:hover, .icon-button:hover { background: var(--lat-soft); }

.content { max-width: 1120px; margin: 0 auto; padding: 16px 24px 96px; }
:host([narrow]) .content { padding: 12px 12px 96px; }

.pills {
  display: inline-flex;
  gap: 4px;
  padding: 4px;
  border-radius: 999px;
  background: var(--lat-soft);
  margin-bottom: 20px;
  max-width: 100%;
  overflow-x: auto;
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: none;
  background: none;
  padding: 8px 16px;
  border-radius: 999px;
  cursor: pointer;
  color: var(--lat-muted);
  white-space: nowrap;
}
.pill:hover { color: var(--lat-text); }
.pill.active { background: var(--lat-accent); color: var(--text-primary-color, #fff); }

.page { display: flex; flex-direction: column; gap: 16px; }
h1 { font-size: 28px; font-weight: 500; margin: 4px 0 0; line-height: 1.25; }
h2 { font-size: 20px; font-weight: 500; margin: 0; }
h3 { font-size: 17px; font-weight: 500; margin: 0; }
.lead { margin: 0; color: var(--lat-muted); line-height: 1.5; max-width: 860px; }
.section-title { margin-top: 8px; }
.page-head { display: flex; align-items: center; gap: 12px; justify-content: space-between; }

.card {
  background: var(--lat-card);
  border: 1px solid var(--lat-divider);
  border-radius: var(--lat-radius);
  box-shadow: var(--ha-card-box-shadow, none);
}
.card.padded, .padded { padding: 16px 20px; }
.card-header {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 14px 20px;
  border-bottom: 1px solid var(--lat-divider);
  flex-wrap: wrap;
}
.card-header .icon { color: var(--lat-accent); }
.header-note { font-size: 14px; }
.push { margin-left: auto; }

.button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 8px 16px;
  border-radius: 999px;
  border: 1px solid var(--lat-divider);
  background: var(--lat-card);
  cursor: pointer;
  white-space: nowrap;
}
.button:hover { border-color: var(--lat-accent); }
.button.primary { background: var(--lat-accent); border-color: var(--lat-accent); color: var(--text-primary-color, #fff); }
.button.small { padding: 4px 12px; font-size: 14px; }

.banner {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  padding: 14px 18px;
  margin-bottom: 16px;
  border-radius: var(--lat-radius);
  background: color-mix(in srgb, var(--lat-warning) 16%, var(--lat-card));
  border: 1px solid color-mix(in srgb, var(--lat-warning) 50%, transparent);
  line-height: 1.5;
}
.banner .icon { color: var(--lat-warning); }

.hero {
  display: flex;
  gap: 32px;
  align-items: center;
  padding: 32px;
  border-radius: calc(var(--lat-radius) + 6px);
  background: linear-gradient(
    120deg,
    color-mix(in srgb, var(--hero-color) 10%, var(--lat-card)),
    color-mix(in srgb, var(--hero-color) 32%, var(--lat-card))
  );
  border: 1px solid color-mix(in srgb, var(--hero-color) 30%, transparent);
}
.hero.read { --hero-color: var(--lat-success); }
.hero.change { --hero-color: var(--lat-accent); }
.hero.warning { --hero-color: var(--lat-warning); }
.hero-ring {
  flex: none;
  width: 148px;
  height: 148px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 10px solid color-mix(in srgb, var(--hero-color) 70%, var(--lat-text));
  background: color-mix(in srgb, var(--hero-color) 12%, var(--lat-card));
}
.hero-icon { --mdc-icon-size: 72px; color: color-mix(in srgb, var(--hero-color) 75%, var(--lat-text)); }
.hero-text { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.eyebrow { font-size: 18px; font-weight: 500; color: color-mix(in srgb, var(--hero-color) 60%, var(--lat-text)); }
.hero h1 { font-size: 32px; }
.hero .lead { color: var(--lat-text); font-size: 17px; }
.hero-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 4px; }
.meta { display: flex; gap: 20px; flex-wrap: wrap; font-size: 14px; color: var(--lat-muted); }
.tags { display: flex; gap: 6px; flex-wrap: wrap; }
.tag {
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 13px;
  background: color-mix(in srgb, var(--lat-card) 70%, transparent);
  border: 1px solid var(--lat-divider);
}
:host([narrow]) .hero { flex-direction: column; align-items: flex-start; padding: 20px; gap: 16px; }
:host([narrow]) .hero-ring { width: 96px; height: 96px; border-width: 7px; }
:host([narrow]) .hero-icon { --mdc-icon-size: 48px; }
:host([narrow]) .hero h1 { font-size: 24px; }

.notice {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 20px;
  border-top: 1px solid var(--lat-divider);
}
.card-header + .notice { border-top: none; }
.notice-text { flex: 1; line-height: 1.45; }
.notice.warning .icon { color: var(--lat-warning); }
.notice.info .icon { color: var(--lat-accent); }
.notice.calm .icon { color: var(--lat-success); }

.tiles { display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); }
.tile {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 16px;
  text-align: left;
  cursor: pointer;
  background: var(--lat-card);
  border: 1px solid var(--lat-divider);
  border-radius: var(--lat-radius);
}
.tile:hover { border-color: var(--lat-accent); }
.tile-icon {
  width: 48px;
  height: 48px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  color: var(--lat-accent);
  background: color-mix(in srgb, var(--lat-accent) 12%, transparent);
}
.tile-text { display: flex; flex-direction: column; gap: 2px; flex: 1; min-width: 0; }
.tile-title { font-weight: 500; font-size: 16px; }
.tile-summary { color: var(--lat-muted); font-size: 14px; }
.chevron { color: var(--lat-muted); }

.chips-nav { display: flex; gap: 8px; flex-wrap: wrap; margin: 4px 0; }
.nav-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 14px;
  border-radius: 10px;
  border: 1px solid var(--lat-divider);
  background: var(--lat-card);
  cursor: pointer;
}
.nav-chip:hover { border-color: var(--lat-accent); }
.nav-chip.active {
  border-color: var(--lat-accent);
  background: color-mix(in srgb, var(--lat-accent) 14%, var(--lat-card));
  color: color-mix(in srgb, var(--lat-accent) 70%, var(--lat-text));
}
.step-title { margin-top: 12px; font-size: 24px; }
.base-error, .row-error {
  color: var(--lat-error);
  background: color-mix(in srgb, var(--lat-error) 9%, transparent);
  border-radius: 8px;
  padding: 8px 12px;
  line-height: 1.45;
}

.row {
  padding: 16px 20px;
  border-top: 1px solid var(--lat-divider);
  transition: background-color 0.6s;
}
.card-header + .row, .card > .row:first-child { border-top: none; }
.row.inline { display: grid; grid-template-columns: 1fr auto; gap: 8px 24px; align-items: start; }
.row.inline .row-error { grid-column: 1 / -1; }
.row.stacked { display: flex; flex-direction: column; gap: 12px; }
.row.flash { animation: flash 2.4s ease-out; }
@keyframes flash {
  0%, 30% { background: color-mix(in srgb, var(--lat-accent) 18%, transparent); }
  100% { background: transparent; }
}
.row-text { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.row-title { font-size: 16px; font-weight: 500; }
.row-title .count { color: var(--lat-muted); font-weight: 400; font-size: 14px; }
.row-description { color: var(--lat-muted); line-height: 1.5; font-size: 14.5px; max-width: 820px; }
.row-description.warning { display: flex; gap: 6px; align-items: flex-start; }
.row-description.warning .icon { color: var(--lat-warning); margin-top: 2px; }
.row-control { display: flex; align-items: center; gap: 10px; padding-top: 2px; }
.switch-state { color: var(--lat-muted); font-size: 14px; min-width: 22px; text-align: right; }
.row-unknown { color: var(--lat-muted); font-style: italic; }
:host([narrow]) .row.inline { grid-template-columns: 1fr; }
:host([narrow]) .row-control { justify-content: flex-end; }

.switch {
  position: relative;
  width: 46px;
  height: 26px;
  flex: none;
  border-radius: 999px;
  border: none;
  padding: 0;
  cursor: pointer;
  background: color-mix(in srgb, var(--lat-text) 25%, transparent);
  transition: background-color 0.15s;
}
.switch .knob {
  position: absolute;
  top: 3px;
  left: 3px;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.3);
  transition: transform 0.15s;
}
.switch[aria-checked="true"] { background: var(--lat-accent); }
.switch[aria-checked="true"] .knob { transform: translateX(20px); }
.switch:focus-visible, .button:focus-visible, .pill:focus-visible, .nav-chip:focus-visible, .tile:focus-visible {
  outline: 2px solid var(--lat-accent);
  outline-offset: 2px;
}

.toggles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 0 24px;
}
.toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 0;
  border-bottom: 1px dashed var(--lat-divider);
}
.toggle-text { display: flex; flex-direction: column; min-width: 0; line-height: 1.35; }
.toggle-text .secondary { overflow-wrap: anywhere; }

.chips-field {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px;
  border: 1px solid var(--lat-divider);
  border-radius: 10px;
  background: color-mix(in srgb, var(--lat-text) 2%, var(--lat-card));
}
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chips:empty { display: none; }
.chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 3px 4px 3px 10px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--lat-accent) 13%, var(--lat-card));
  border: 1px solid color-mix(in srgb, var(--lat-accent) 30%, transparent);
  font-size: 14px;
}
.chip-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chip-value { color: var(--lat-muted); font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chip-remove {
  border: none;
  background: none;
  cursor: pointer;
  border-radius: 50%;
  width: 22px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--lat-muted);
  flex: none;
}
.chip-remove:hover { background: var(--lat-soft); color: var(--lat-text); }
.picker { position: relative; display: flex; gap: 6px; align-items: center; }
.chip-input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  color: var(--lat-text);
  font: inherit;
  padding: 6px 4px;
}
.chip-input::placeholder { color: var(--lat-muted); }
.add-button {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 1px solid var(--lat-divider);
  background: var(--lat-card);
  border-radius: 999px;
  padding: 3px 10px;
  cursor: pointer;
  font-size: 14px;
}
.add-button[hidden] { display: none; }
.suggestions {
  position: absolute;
  top: calc(100% + 6px);
  left: -8px;
  right: -8px;
  z-index: 5;
  max-height: 300px;
  overflow-y: auto;
  background: var(--lat-card);
  border: 1px solid var(--lat-divider);
  border-radius: 10px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.16);
  padding: 4px;
}
.suggestions[hidden] { display: none; }
.suggestion {
  display: flex;
  flex-direction: column;
  padding: 8px 10px;
  border-radius: 6px;
  cursor: pointer;
  line-height: 1.3;
}
.suggestion.highlighted, .suggestion:hover { background: color-mix(in srgb, var(--lat-accent) 12%, transparent); }
.suggestion.empty { cursor: default; color: var(--lat-muted); background: none; }

.record { display: flex; gap: 12px; padding: 12px 20px; border-top: 1px solid var(--lat-divider); }
.card-header + .record { border-top: none; }
.outcome {
  flex: none;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin-top: 1px;
}
.outcome.ok { color: var(--lat-success); background: color-mix(in srgb, var(--lat-success) 14%, transparent); }
.outcome.failed { color: var(--lat-error); background: color-mix(in srgb, var(--lat-error) 14%, transparent); }
.record-text { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.record-title { overflow-wrap: anywhere; }
.record-reason { color: var(--lat-muted); white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.45; }
.record-meta { color: var(--lat-muted); font-size: 13px; }
.count-badge {
  margin-left: auto;
  min-width: 28px;
  text-align: center;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--lat-soft);
  font-size: 13px;
}

.empty { color: var(--lat-muted); }
a { color: var(--lat-accent); }
.audit-tools { gap: 12px; }
.filters { display: flex; gap: 6px; flex-wrap: wrap; }
.nav-chip.small { padding: 4px 12px; font-size: 14px; }
.search {
  flex: 1;
  min-width: 200px;
  padding: 7px 12px;
  border-radius: 999px;
  border: 1px solid var(--lat-divider);
  background: var(--lat-card);
  color: var(--lat-text);
  font: inherit;
  font-size: 14px;
}
.search:focus { outline: 2px solid var(--lat-accent); outline-offset: 1px; }
.audit-tools .count-badge { margin-left: 0; }
.kind-badge {
  display: inline-block;
  margin-right: 8px;
  padding: 0 8px;
  border-radius: 999px;
  font-size: 12px;
  color: var(--lat-accent);
  background: color-mix(in srgb, var(--lat-accent) 12%, transparent);
}
.failed-text { color: var(--lat-error); }
.toast.done-long { max-width: min(90vw, 640px); border-radius: 14px; text-align: center; }
.loading { padding: 48px; text-align: center; color: var(--lat-muted); }
.failure { display: flex; flex-direction: column; gap: 12px; align-items: flex-start; }

.toast {
  position: fixed;
  left: 50%;
  bottom: 24px;
  transform: translateX(-50%);
  z-index: 10;
  padding: 10px 18px;
  border-radius: 999px;
  background: var(--lat-text);
  color: var(--lat-card);
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.25);
  font-size: 14px;
}
.toast[hidden] { display: none; }
.toast.error { background: var(--lat-error); color: #fff; }
[hidden] { display: none !important; }
`;

if (!customElements.get("llm-admin-tools-panel")) {
  customElements.define("llm-admin-tools-panel", LlmAdminToolsPanel);
}
