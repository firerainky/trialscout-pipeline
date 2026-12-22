import assert from "node:assert/strict";
import test from "node:test";
import { z } from "zod";
import {
  createLlmResponse,
  extractResponseText,
  getLlmCacheNamespace,
  getLlmModel,
  getLlmProvider,
  zodResponseFormat,
} from "../src/utils/llm.js";
import { sanitizeRegistrationForLlm } from "../src/utils/registration_privacy.js";

test("extracts text from a Responses API message", () => {
  assert.equal(
    extractResponseText({
      output: [
        { type: "reasoning", content: [] },
        {
          type: "message",
          content: [{ type: "output_text", text: '{"ok":true}' }],
        },
      ],
    }),
    '{"ok":true}'
  );
});

test("converts Zod schemas to Responses API JSON schema formats", () => {
  const format = zodResponseFormat(
    z.object({ search_string: z.string() }),
    "pubmed_search"
  );
  assert.equal(format.type, "json_schema");
  assert.equal(format.name, "pubmed_search");
  assert.deepEqual(format.schema.required, ["search_string"]);
});

test("calls the configured Bailian Responses endpoint and model", async () => {
  const names = ["LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "LLM_PROVIDER"];
  const originals = Object.fromEntries(names.map((name) => [name, process.env[name]]));
  process.env.LLM_API_KEY = "test-key";
  process.env.LLM_BASE_URL =
    "https://workspace.cn-beijing.maas.aliyuncs.com/compatible-mode/v1";
  process.env.LLM_MODEL = "qwen3.7-plus";
  process.env.LLM_PROVIDER = "bailian";

  let request;
  try {
    const response = await createLlmResponse(
      { input: "test" },
      {
        fetchImpl: async (url, options) => {
          request = { url, options };
          return new Response(
            JSON.stringify({
              model: "qwen3.7-plus",
              output: [
                {
                  type: "message",
                  content: [{ type: "output_text", text: "done" }],
                },
              ],
            })
          );
        },
      }
    );

    assert.equal(
      request.url,
      "https://workspace.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/responses"
    );
    assert.equal(request.options.headers.Authorization, "Bearer test-key");
    assert.equal(JSON.parse(request.options.body).model, "qwen3.7-plus");
    assert.equal(response.output_text, "done");
    assert.equal(getLlmProvider(), "bailian");
    assert.equal(getLlmModel(), "qwen3.7-plus");
    assert.equal(getLlmCacheNamespace(), "bailian__qwen3.7-plus");
  } finally {
    for (const name of names) {
      if (originals[name] === undefined) delete process.env[name];
      else process.env[name] = originals[name];
    }
  }
});

test("accepts text content emitted by compatible Responses providers", () => {
  assert.equal(
    extractResponseText({
      output: [{ type: "message", content: [{ type: "text", text: "done" }] }],
    }),
    "done"
  );
});

test("removes contact details while retaining investigator search signals", () => {
  const sanitized = sanitizeRegistrationForLlm({
    trialId: "ChiCTR9900000001",
    investigatorFullName: "Taylor Example",
    contacts: [{ name: "Taylor Example", email: "person@example.com" }],
    organization: {
      fullName: "Example Hospital",
      phone: "+86 123",
      postalAddress: "Private address",
    },
  });

  assert.deepEqual(sanitized, {
    trialId: "ChiCTR9900000001",
    investigatorFullName: "Taylor Example",
    organization: { fullName: "Example Hospital" },
  });
});
