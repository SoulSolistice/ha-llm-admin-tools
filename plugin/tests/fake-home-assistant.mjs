// Stands in for the MCP server of Home Assistant: one POST, one JSON answer, no session.

import { createServer } from "node:http";

export const TOKEN = "test-token-that-must-not-leak";

export const tool = (name, more = {}) => ({
  name,
  description: `What ${name} does`,
  inputSchema: { type: "object", properties: {} },
  annotations: { readOnlyHint: true },
  ...more,
});

export async function startHomeAssistant(t) {
  const ha = {
    tools: [tool("get_capabilities"), tool("list_entities")],
    // Every request that came in, as [path, method, params].
    requests: [],
    // Set to answer something else than usual.
    respond: undefined,
    onCall: ({ name }) => ({ content: [{ type: "text", text: `${name} answered` }] }),
    count: (method) => ha.requests.filter(([, called]) => called === method).length,
  };
  const server = createServer(async (request, response) => {
    let body = "";
    for await (const chunk of request) body += chunk;
    const { id, method, params } = JSON.parse(body);
    ha.requests.push([request.url, method, params]);
    if (ha.respond) return ha.respond(response);
    if (request.headers.authorization !== `Bearer ${TOKEN}`) {
      return response.writeHead(401).end("401: Unauthorized");
    }
    const result = method === "tools/list" ? { tools: ha.tools } : ha.onCall(params);
    response.setHeader("Content-Type", "application/json");
    return response.end(JSON.stringify({ jsonrpc: "2.0", id, result }));
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  ha.url = `http://127.0.0.1:${port}`;
  ha.stop = () =>
    new Promise((resolve) => {
      server.close(resolve);
      server.closeAllConnections();
    });
  ha.start = () => new Promise((resolve) => server.listen(port, "127.0.0.1", resolve));
  t.after(() => ha.stop());
  return ha;
}
