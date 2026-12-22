import {
  log,
  retryAsync,
  rateLimitedPubmedCall,
} from "../../../utils/utils.js";
import { cacheResultToFile } from "../../../utils/cache.js";
import { z } from "zod";
import {
  createStructuredLlmResponse,
  getLlmCacheNamespace,
  getLlmModel,
  getLlmProvider,
} from "../../../utils/llm.js";
import { sanitizeRegistrationForLlm } from "../../../utils/registration_privacy.js";
import fs from "fs";
import config from "config";
import ncbi from "node-ncbi";
import { parsePubDate } from "./utils.js";

const ENHANCED_SEARCH_LIMIT = 5;

export const PubmedGptQueryOutput = z.object({
  search_string: z
    .string()
    .describe(
      "Your generated search string. This is the string that we will use to search for publications in PubMed relating to the trial registration."
    ),
});

const systemPromptPubmedSearchGeneration = fs
  .readFileSync(config.get("live.systemPromptQueriesV1"))
  .toString();

export const searchPubmedGptQuery = async (registration, overrides = {}) => {
  log(`Attempting ${getLlmProvider()} query generation for ${registration.trialId}`);

  // Remove fields that could bias query generation.
  const filteredRegistration = sanitizeRegistrationForLlm(registration);
  delete filteredRegistration.hasResults;
  delete filteredRegistration.publicationPmid;

  const modelV1 = overrides.model || getLlmModel();
  const reasoningEffort =
    overrides.reasoning || config.get("live.reasoningEffortQueryV1");
  const res = await createStructuredLlmResponse({
    schema: PubmedGptQueryOutput,
    schemaName: "pubmed_search_format",
    model: modelV1,
    reasoning: { effort: reasoningEffort },
    input: [
      {
        role: "developer",
        content: systemPromptPubmedSearchGeneration,
      },
      {
        role: "user",
        content: JSON.stringify(filteredRegistration),
      },
    ],
  });

  log(
    `${getLlmProvider()} generated pubmed search string for ${registration?.trialId}`
  );

  const tokens = res?.usage?.total_tokens || 0;
  global.pubmedTokens = (global.pubmedTokens || 0) + tokens;

  const searchString = res.output_parsed.search_string;
  const pubmedRes = await retryAsync(
    () =>
      rateLimitedPubmedCall(
        () =>
          ncbi.pubmed.search(searchString, undefined, ENHANCED_SEARCH_LIMIT),
          `LLM-enhanced search: ${registration.trialId}`
      ),
    { retries: 3, minTimeout: 1000, label: `PubMed enhanced search` }
  );
  const papers = pubmedRes?.papers || [];

  return {
    results: papers.map((paper) => {
      return {
        pmid: paper.pmid + "",
        publicationDate: parsePubDate(paper.pubDate),
      };
    }),
  };
};

export const searchPubmedGptQueryCached = async (
  registration,
  overrides = {}
) => {
  if (overrides.model || overrides.reasoning) {
    return await searchPubmedGptQuery(registration, overrides);
  }
  return await cacheResultToFile(
    () => searchPubmedGptQuery(registration),
    `gpt-pubmed-${getLlmCacheNamespace()}-${registration?.trialId}`,
    "gpt_queries"
  );
};
