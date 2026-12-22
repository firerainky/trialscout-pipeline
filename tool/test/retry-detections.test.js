import assert from "node:assert/strict";
import test from "node:test";
import {
  buildSummary,
  parseArgs,
} from "../src/runner/retry-detections.js";

test("parses candidate retry options", () => {
  const options = parseArgs([
    "--batch",
    "./batch",
    "--attempts",
    "4",
    "--timeout",
    "240",
    "--concurrency",
    "2",
  ]);
  assert.equal(options.attempts, 4);
  assert.equal(options.timeoutSeconds, 240);
  assert.equal(options.concurrency, 2);
  assert.equal(options.dryRun, false);
});

test("rebuilds trial summary after failed detections recover", () => {
  const names = ["LLM_PROVIDER", "LLM_MODEL"];
  const originals = Object.fromEntries(
    names.map((name) => [name, process.env[name]])
  );
  process.env.LLM_PROVIDER = "bailian";
  process.env.LLM_MODEL = "qwen3.8-flash";
  try {
    const summary = buildSummary({
      trial_id: "NCT00000001",
      publicationErrors: [],
      detectionResults: [
        {
          publicationId: "pmid:1",
          pmid: "1",
          publicationDate: "2024-01-02",
          sources: ["pubmed"],
          hasResults: true,
          success: true,
        },
        {
          publicationId: "local:paper-1",
          sources: ["user_corpus"],
          hasResults: false,
          success: true,
        },
      ],
    });
    assert.equal(summary.has_error, false);
    assert.equal(summary.tool_results, true);
    assert.equal(summary.tool_result_pmids, "1");
    assert.equal(summary.failed_result_discoveries, "");
    assert.equal(summary.earliest_result_publication, "pmid:1");
    assert.equal(summary.llm_provider, "bailian");
  } finally {
    for (const name of names) {
      if (originals[name] === undefined) delete process.env[name];
      else process.env[name] = originals[name];
    }
  }
});

test("keeps unresolved detections in the summary error fields", () => {
  const summary = buildSummary({
    trial_id: "NCT00000002",
    publicationErrors: [],
    detectionResults: [
      {
        publicationId: "pmid:2",
        hasResults: false,
        success: false,
      },
    ],
  });
  assert.equal(summary.has_error, true);
  assert.equal(summary.failed_result_discoveries, "pmid:2");
});
