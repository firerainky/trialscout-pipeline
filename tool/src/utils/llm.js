import "dotenv/config";
import { z } from "zod";

const DEFAULT_BASE_URL = "https://api.deepseek.com";
const DEFAULT_MODEL = "deepseek-flash";
const DEFAULT_TIMEOUT_MS = 120_000;

const value = (name) => process.env[name]?.trim() || null;

export const getLlmApiKey = () => {
  const apiKey = value("LLM_API_KEY") || value("DEEPSEEK_API_KEY");
  if (!apiKey) throw new Error("LLM_API_KEY is required");
  return apiKey;
};

export const getLlmBaseUrl = () =>
  (value("LLM_BASE_URL") || value("DEEPSEEK_BASE_URL") || DEFAULT_BASE_URL)
    .replace(/\/+$/, "");

export const getLlmModel = () => value("LLM_MODEL") || DEFAULT_MODEL;

export const getLlmProvider = () => {
  const configured = value("LLM_PROVIDER");
  if (configured) return configured;
  try {
    const hostname = new URL(getLlmBaseUrl()).hostname.toLowerCase();
    if (hostname.includes("aliyuncs.com") || hostname.includes("dashscope")) {
      return "bailian";
    }
    if (hostname.includes("deepseek")) return "deepseek";
    return hostname;
  } catch {
    return "llm";
  }
};

export const getLlmCacheNamespace = () =>
  `${getLlmProvider()}__${getLlmModel()}`.replace(/[^a-zA-Z0-9._-]+/g, "_");

const getResponsesUrl = () => {
  const baseUrl = getLlmBaseUrl();
  return baseUrl.endsWith("/responses") ? baseUrl : `${baseUrl}/responses`;
};

export const extractResponseText = (response) => {
  if (typeof response?.output_text === "string") return response.output_text;
  return (response?.output || [])
    .filter((item) => item?.type === "message")
    .flatMap((item) => item?.content || [])
    .filter((content) => ["output_text", "text"].includes(content?.type))
    .map((content) => content.text || "")
    .join("");
};

export const zodResponseFormat = (schema, name) => ({
  type: "json_schema",
  name,
  schema: z.toJSONSchema(schema),
});

export const createLlmResponse = async (
  body,
  { fetchImpl = globalThis.fetch, timeoutMs = DEFAULT_TIMEOUT_MS } = {}
) => {
  if (typeof fetchImpl !== "function") {
    throw new Error("A Fetch API implementation is required");
  }
  const response = await fetchImpl(getResponsesUrl(), {
    method: "POST",
    headers: {
      Authorization: `Bearer ${getLlmApiKey()}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ...body, model: body?.model || getLlmModel() }),
    signal: AbortSignal.timeout(timeoutMs),
  });
  const rawBody = await response.text();
  let parsedBody;
  try {
    parsedBody = rawBody ? JSON.parse(rawBody) : {};
  } catch {
    throw new Error(
      `${getLlmProvider()} returned invalid JSON (${response.status}): ${rawBody.slice(0, 300)}`
    );
  }
  if (!response.ok) {
    const message =
      parsedBody?.error?.message ||
      parsedBody?.message ||
      `${getLlmProvider()} request failed with HTTP ${response.status}`;
    throw new Error(message);
  }
  return { ...parsedBody, output_text: extractResponseText(parsedBody) };
};

export const createStructuredLlmResponse = async ({
  schema,
  schemaName,
  timeoutMs,
  ...body
}) => {
  const response = await createLlmResponse(
    {
      ...body,
      text: {
        ...(body.text || {}),
        format: zodResponseFormat(schema, schemaName),
      },
    },
    { timeoutMs }
  );
  if (!response.output_text) {
    throw new Error(`${getLlmProvider()} response did not contain output text`);
  }
  let json;
  try {
    json = JSON.parse(response.output_text);
  } catch {
    throw new Error(`${getLlmProvider()} structured response was not valid JSON`);
  }
  return { ...response, output_parsed: schema.parse(json) };
};

export const executeLlmRequests = async (requests, { concurrency = 3 } = {}) => {
  const results = new Array(requests.length);
  let nextIndex = 0;
  const worker = async () => {
    while (true) {
      const index = nextIndex++;
      if (index >= requests.length) return;
      const request = requests[index];
      try {
        const body = await createLlmResponse(request.body);
        results[index] = {
          custom_id: request.custom_id,
          response: { status_code: 200, body },
        };
      } catch (error) {
        results[index] = {
          custom_id: request.custom_id,
          error: { message: error.message },
        };
      }
    }
  };
  const workerCount = Math.max(
    1,
    Math.min(Number(concurrency) || 1, requests.length || 1)
  );
  await Promise.all(Array.from({ length: workerCount }, () => worker()));
  return results;
};
