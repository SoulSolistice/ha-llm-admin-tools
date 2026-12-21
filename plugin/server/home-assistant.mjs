// Sending requests to the MCP server of Home Assistant over Streamable HTTP.
//
// That server keeps no session: each request is one POST that gets one JSON answer.

const PATH = "/api/mcp/llm_admin_tools";
// A new process can wait for its first connection until it times out, such as while a virus
// scanner looks at it. The next one then works.
const CONNECT_ATTEMPTS = 3;
const RECONFIGURE =
  "The user can set it with /plugin, or in a shell with `claude plugin configure`, " +
  "and then run /reload-plugins.";

// What went wrong, in words meant for the model and the user. Never holds the token.
export class HomeAssistantError extends Error {}

// Home Assistant answered with an error of the MCP protocol.
export class ProtocolError extends Error {
  constructor({ code, message, data }) {
    super(message);
    this.code = code;
    this.data = data;
  }
}

export class HomeAssistant {
  #endpoint;
  #token;
  #nextId = 1;
  // Why the token was refused. Home Assistant counts each refusal as a failed login: it
  // notifies the owner and may ban this computer. So it is not asked again by itself.
  #refused;

  constructor(url, token) {
    this.#token = token?.trim();
    try {
      // Always this endpoint: others offer tools that the owner's settings do not cover.
      this.#endpoint = new URL(PATH, url);
    } catch {
      this.#endpoint = undefined;
    }
  }

  // Try the token again, as the owner may have changed something in the meantime.
  forgetRefusal() {
    this.#refused = undefined;
  }

  async request(method, params = {}, signal) {
    this.#requireSetup();
    if (this.#refused) throw new HomeAssistantError(this.#refused);
    const response = await this.#post({
      body: JSON.stringify({ jsonrpc: "2.0", id: this.#nextId++, method, params }),
      signal,
    });
    if (response.status !== 200) {
      await response.body?.cancel();
      throw this.#refusal(response);
    }
    let answer;
    try {
      answer = await response.json();
    } catch (error) {
      if (signal?.aborted) throw error;
      throw new HomeAssistantError(
        `What answers at ${this.#endpoint.origin} is not the MCP server of Home ` +
          "Assistant, or the connection ended early. If this was to change something, " +
          "check whether it did before trying again.",
      );
    }
    if (answer.error) throw new ProtocolError(answer.error);
    return answer.result;
  }

  #requireSetup() {
    // Claude Code leaves the reference in place of an option that is not set.
    if (!this.#token || this.#token.startsWith("${")) {
      throw new HomeAssistantError(
        `The plugin has no access token for Home Assistant yet. ${RECONFIGURE}`,
      );
    }
    if (!/^https?:$/.test(this.#endpoint?.protocol)) {
      throw new HomeAssistantError(
        "The plugin has no valid address of Home Assistant yet, such as " +
          `http://homeassistant.local:8123. ${RECONFIGURE}`,
      );
    }
  }

  async #post({ body, signal }, attempt = 1) {
    try {
      return await fetch(this.#endpoint, {
        method: "POST",
        headers: {
          Accept: "application/json, text/event-stream",
          Authorization: `Bearer ${this.#token}`,
          "Content-Type": "application/json",
          "MCP-Protocol-Version": "2025-06-18",
        },
        body,
        // Following one would turn the POST into a GET.
        redirect: "manual",
        signal,
      });
    } catch (error) {
      if (signal?.aborted) throw error;
      // Only the code: the message of an error can quote a header, and so the token.
      const code = error.cause?.code ?? "no further details";
      const sent = !neverConnected(error.cause);
      if (!sent && code === "ETIMEDOUT" && attempt < CONNECT_ATTEMPTS) {
        return this.#post({ body, signal }, attempt + 1);
      }
      throw new HomeAssistantError(
        sent
          ? `The connection to ${this.#endpoint.origin} failed (${code}). If this was ` +
              "to change something, check whether it did before trying again."
          : `Home Assistant cannot be reached at ${this.#endpoint.origin} (${code}). ` +
              "It may be restarting. Nothing was sent.",
      );
    }
  }

  #refusal({ status, headers }) {
    if (status === 401 || status === 403) {
      this.#refused =
        (status === 401
          ? "Home Assistant refused the access token: it is wrong or was deleted, or " +
            `its user is not an administrator. ${RECONFIGURE}`
          : "Home Assistant refuses this computer (403), perhaps after too many " +
            "failed logins: see ip_bans.yaml in its configuration directory.") +
        " The plugin does not try again by itself. renew_connection does.";
      return new HomeAssistantError(this.#refused);
    }
    if (status === 404) {
      return new HomeAssistantError(
        "Home Assistant does not serve LLM Admin Tools right now (404). It may be " +
          "starting. Otherwise, check that the integrations LLM Admin Tools and Model " +
          "Context Protocol Server are both set up.",
      );
    }
    if (status >= 300 && status < 400) {
      const location = headers.get("location");
      const target = location && URL.parse?.(location, this.#endpoint)?.origin;
      return new HomeAssistantError(
        `Home Assistant redirects to another address${target ? `, ${target}` : ""}. ` +
          `Use that as its address in the plugin. ${RECONFIGURE}`,
      );
    }
    return new HomeAssistantError(
      `Home Assistant could not complete the request (${status}). It stops waiting ` +
        "for a tool after 60 seconds, but the tool may go on. If this was to change " +
        "something, check whether it did before trying again.",
    );
  }
}

// Whether it failed before there was a connection, so that nothing can have been sent.
// A name with several addresses gives one error for each.
function neverConnected(cause) {
  if (cause?.code === "UND_ERR_CONNECT_TIMEOUT") return true;
  const errors = cause?.errors ?? [cause];
  return (
    errors.length > 0 &&
    errors.every((error) => ["connect", "getaddrinfo"].includes(error?.syscall))
  );
}
