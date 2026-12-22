import assert from "node:assert/strict";
import test from "node:test";
import { normalizePubmedApiKey } from "../src/utils/pubmed_config.js";

test("treats empty and template PubMed API keys as unconfigured", () => {
  assert.equal(normalizePubmedApiKey(undefined), null);
  assert.equal(normalizePubmedApiKey(""), null);
  assert.equal(normalizePubmedApiKey("your_pubmed_api_key_here"), null);
  assert.equal(normalizePubmedApiKey("your_ncbi_api_key_here"), null);
});

test("retains a configured PubMed API key", () => {
  assert.equal(normalizePubmedApiKey("  actual-key-123  "), "actual-key-123");
});
