import assert from "node:assert/strict";
import { once } from "node:events";
import test from "node:test";
import { format } from "node:util";
import axios from "axios";
import { AbortError } from "p-retry";
import { discoverPublications } from "../src/discovery/publication/index.js";
import { startServer } from "../src/runner/server.js";
import { createLlmResponse } from "../src/utils/llm.js";
import { safeError } from "../src/utils/safe-error.js";

test("Scholar failure logs and persisted errors omit private request details", async (t) => {
  const marker = "fictional-private-marker";
  const error = new axios.AxiosError(marker, "ERR_BAD_REQUEST", {
    headers: { "X-API-KEY": marker },
    url: "https://example.invalid/?key=" + marker,
  });
  error.response = { status: 429, data: marker };
  const logs = [];
  for (const level of ["log", "error", "warn"]) {
    t.mock.method(console, level, (...args) => logs.push(format(...args)));
  }
  const request = t.mock.method(axios, "request", async () => {
    throw new AbortError(error);
  });
  const result = await discoverPublications({ trialId: "synthetic-log-test" }, ["google_scholar"]);
  assert.equal(request.mock.callCount(), 1);
  assert.equal(result.errors[0].error, "HTTP 429");
  assert.ok(!JSON.stringify({ logs, result }).includes(marker));
  assert.equal(safeError({ code: marker, message: marker }), "Operation failed");
});

test("model errors omit response text even when parsing fails", async (t) => {
  const previous = process.env.LLM_API_KEY;
  process.env.LLM_API_KEY = "fixture";
  t.after(() => {
    if (previous === undefined) delete process.env.LLM_API_KEY;
    else process.env.LLM_API_KEY = previous;
  });
  for (const status of [200, 401]) {
    await assert.rejects(createLlmResponse({}, {
      fetchImpl: async () => new Response("sensitive-response-text", { status }),
    }), (error) => {
      assert.doesNotMatch(error.message, /sensitive-response-text/);
      if (status === 401) assert.equal(safeError(error), "HTTP 401");
      return true;
    });
  }
});

test("development API binds only to loopback and refuses cross-origin requests", async (t) => {
  const server = startServer(0);
  t.after(() => server.close());
  await once(server, "listening");
  const { address, port } = server.address();
  assert.equal(address, "127.0.0.1");
  const url = `http://127.0.0.1:${port}`;
  for (const [headers, expected] of [
    [{}, 404],
    [{ Origin: url }, 404],
    [{ Origin: "https://example.invalid" }, 403],
    [{ "Sec-Fetch-Site": "cross-site" }, 403],
  ]) {
    const response = await fetch(url, { headers });
    assert.equal(response.status, expected);
    assert.equal(response.headers.has("access-control-allow-origin"), false);
    await response.text();
  }
});
