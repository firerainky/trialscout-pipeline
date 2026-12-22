#!/usr/bin/env node

import { safeError } from "../utils/safe-error.js";
import "dotenv/config";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import { stringify } from "csv-stringify/sync";
import { resultsDiscovery } from "../discovery/results.js";
import {
  getLlmCacheNamespace,
  getLlmModel,
  getLlmProvider,
} from "../utils/llm.js";

const __filename = fileURLToPath(import.meta.url);

export const SUMMARY_HEADERS = [
  "nct_id",
  "trial_id",
  "llm_provider",
  "llm_model",
  "tool_results",
  "has_error",
  "tool_prompted_pmids",
  "tool_result_pmids",
  "tool_prompted_publication_ids",
  "tool_result_publication_ids",
  "tool_ident_steps",
  "earliest_result_publication",
  "earliest_result_publication_date",
  "failed_publication_discoveries",
  "failed_result_discoveries",
];

export const PUBLICATION_HEADERS = [
  "trial_id",
  "llm_provider",
  "llm_model",
  "publication_id",
  "source_type",
  "title",
  "is_trial_results",
  "detection_success",
  "detection_reason",
  "pmid",
  "doi",
  "local_paper_key",
  "local_pdf_path",
  "corpus_score",
  "corpus_direct_registry_match",
];

function usage() {
  console.log(`Usage: node ${path.relative(process.cwd(), __filename)} --batch <dir> [options]

Options:
  --batch <dir>       Existing live batch directory
  --attempts <n>      Maximum attempts per failed detection (default: 3)
  --timeout <seconds> Timeout for each model request (default: 180)
  --concurrency <n>  Concurrent retry requests (default: 3)
  --dry-run          Report failed detections without calling the model
  --help             Show this message
`);
}

function positiveInteger(value, flag) {
  const parsed = Number.parseInt(value, 10);
  if (!Number.isInteger(parsed) || parsed < 1) {
    throw new Error(`${flag} must be a positive integer`);
  }
  return parsed;
}

export function parseArgs(argv) {
  const options = {
    batchDir: null,
    attempts: 3,
    timeoutSeconds: 180,
    concurrency: 3,
    dryRun: false,
  };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    switch (arg) {
      case "--batch":
        options.batchDir = argv[++index];
        break;
      case "--attempts":
        options.attempts = positiveInteger(argv[++index], arg);
        break;
      case "--timeout":
        options.timeoutSeconds = positiveInteger(argv[++index], arg);
        break;
      case "--concurrency":
        options.concurrency = positiveInteger(argv[++index], arg);
        break;
      case "--dry-run":
        options.dryRun = true;
        break;
      case "--help":
        usage();
        process.exit(0);
        break;
      default:
        throw new Error(`Unknown argument: ${arg}`);
    }
  }
  if (!options.batchDir) throw new Error("--batch is required");
  options.batchDir = path.resolve(options.batchDir);
  return options;
}

const isFailedDetection = (detection) => detection?.success !== true;

function unique(values) {
  return [...new Set(values.filter(Boolean))];
}

export function buildSummary(payload) {
  const trialId = payload.trial_id;
  const detections = payload.detectionResults || [];
  const positives = detections.filter((item) => item.hasResults === true);
  const dated = positives
    .filter((item) => item.publicationId && item.publicationDate)
    .sort((left, right) =>
      String(left.publicationDate).localeCompare(String(right.publicationDate))
    );
  const failedResults = detections
    .filter(isFailedDetection)
    .map((item) => item.publicationId)
    .filter(Boolean);
  const failedPublications = (payload.publicationErrors || [])
    .map((error) => error.fn || "unknown")
    .filter(Boolean);

  return {
    nct_id: trialId,
    trial_id: trialId,
    llm_provider: getLlmProvider(),
    llm_model: getLlmModel(),
    tool_results: positives.length > 0,
    has_error: failedPublications.length > 0 || failedResults.length > 0,
    tool_prompted_pmids: detections
      .map((item) => item.pmid)
      .filter(Boolean)
      .join(","),
    tool_result_pmids: positives
      .map((item) => item.pmid)
      .filter(Boolean)
      .join(","),
    tool_prompted_publication_ids: detections
      .map((item) => item.publicationId)
      .filter(Boolean)
      .join(","),
    tool_result_publication_ids: positives
      .map((item) => item.publicationId)
      .filter(Boolean)
      .join(","),
    tool_ident_steps: unique(positives.flatMap((item) => item.sources || [])).join(","),
    earliest_result_publication: dated[0]?.publicationId || "",
    earliest_result_publication_date: dated[0]?.publicationDate || "",
    failed_publication_discoveries: failedPublications.join(","),
    failed_result_discoveries: failedResults.join(","),
  };
}

function summaryRow(summary) {
  return SUMMARY_HEADERS.map((header) => {
    const value = summary[header];
    if (typeof value === "boolean") return value ? "TRUE" : "FALSE";
    return value ?? "";
  });
}

function publicationRow(payload, detection) {
  const publication = detection.publication || {};
  const sources = detection.sources || [];
  return [
    payload.trial_id,
    getLlmProvider(),
    getLlmModel(),
    detection.publicationId || "",
    sources.includes("user_corpus") ? "user_corpus" : "external",
    publication.title || "",
    detection.hasResults === true ? "TRUE" : "FALSE",
    detection.success === true ? "TRUE" : "FALSE",
    detection.result?.reason || detection.reason || detection.error || "",
    detection.pmid || "",
    detection.doi || "",
    detection.localPaperKey || "",
    publication.localPdfRelativePath || "",
    publication.corpusScore ?? "",
    publication.corpusDirectRegistryMatch === true ? "TRUE" : "FALSE",
  ];
}

function atomicWrite(filePath, content) {
  const temporary = `${filePath}.tmp-${process.pid}`;
  fs.writeFileSync(temporary, content);
  fs.renameSync(temporary, filePath);
}

function timestampKey() {
  return new Date().toISOString().replace(/[:.]/g, "-");
}

function loadPayloads(batchDir) {
  const jsonDir = path.join(batchDir, "json");
  if (!fs.statSync(jsonDir, { throwIfNoEntry: false })?.isDirectory()) {
    throw new Error(`Batch JSON directory does not exist: ${jsonDir}`);
  }
  return fs
    .readdirSync(jsonDir)
    .filter((name) => name.endsWith(".json") && !name.endsWith("_error.json"))
    .map((name) => {
      const filePath = path.join(jsonDir, name);
      return { filePath, payload: JSON.parse(fs.readFileSync(filePath, "utf8")) };
    })
    .filter((entry) => Array.isArray(entry.payload.detectionResults))
    .sort((left, right) => left.payload.rowIndex - right.payload.rowIndex);
}

function validateModel(payloads) {
  const current = getLlmCacheNamespace();
  const mismatched = payloads.filter(
    ({ payload }) => payload.llm?.cacheNamespace && payload.llm.cacheNamespace !== current
  );
  if (mismatched.length > 0) {
    throw new Error(
      `Current model namespace ${current} does not match batch namespace ${mismatched[0].payload.llm.cacheNamespace}`
    );
  }
}

function createBackup(batchDir) {
  const backupDir = path.join(batchDir, "retry-backups", timestampKey());
  fs.mkdirSync(backupDir, { recursive: true });
  for (const name of ["results.csv", "trial_publications.csv", "progress.json"]) {
    const source = path.join(batchDir, name);
    if (fs.existsSync(source)) fs.copyFileSync(source, path.join(backupDir, name));
  }
  fs.cpSync(path.join(batchDir, "json"), path.join(backupDir, "json"), {
    recursive: true,
  });
  return backupDir;
}

const wait = (milliseconds) =>
  new Promise((resolve) => setTimeout(resolve, milliseconds));

async function retryDetection(task, options) {
  let lastError;
  for (let attempt = 1; attempt <= options.attempts; attempt += 1) {
    try {
      const response = await resultsDiscovery(
        task.payload.trial_id,
        task.detection.publicationId,
        { timeoutMs: options.timeoutSeconds * 1000 }
      );
      if (response?.success !== true || !response.content) {
        throw new Error("Model returned no structured detection result");
      }
      Object.assign(task.detection, {
        result: response.content,
        hasResults: response.content.hasResults === true,
        tokens: response.tokens ?? null,
        success: true,
      });
      delete task.detection.error;
      delete task.detection.reason;
      return { success: true, attempts: attempt };
    } catch (error) {
      lastError = error;
      if (attempt < options.attempts) {
        await wait(Math.min(1000 * 2 ** (attempt - 1), 10_000));
      }
    }
  }
  task.detection.success = false;
  task.detection.error = safeError(lastError);
  return { success: false, attempts: options.attempts, error: task.detection.error };
}

async function runWorkers(tasks, options) {
  const results = new Array(tasks.length);
  let nextIndex = 0;
  const worker = async () => {
    while (true) {
      const index = nextIndex++;
      if (index >= tasks.length) return;
      const task = tasks[index];
      console.log(
        `[${index + 1}/${tasks.length}] Retrying ${task.payload.trial_id} / ${task.detection.publicationId}`
      );
      results[index] = await retryDetection(task, options);
      console.log(
        `  ${results[index].success ? "✓" : "✗"} ${results[index].success ? "success" : results[index].error}`
      );
    }
  };
  const count = Math.min(options.concurrency, tasks.length);
  await Promise.all(Array.from({ length: count }, () => worker()));
  return results;
}

function rebuildOutputs(batchDir, payloads) {
  const summaryRows = payloads.map(({ payload }) => summaryRow(payload.summary));
  const publicationRows = payloads.flatMap(({ payload }) =>
    payload.detectionResults.map((detection) => publicationRow(payload, detection))
  );
  atomicWrite(
    path.join(batchDir, "results.csv"),
    stringify([SUMMARY_HEADERS, ...summaryRows])
  );
  atomicWrite(
    path.join(batchDir, "trial_publications.csv"),
    stringify([PUBLICATION_HEADERS, ...publicationRows])
  );
}

export async function retryFailedDetections(options) {
  const payloads = loadPayloads(options.batchDir);
  validateModel(payloads);
  const tasks = payloads.flatMap(({ payload }) =>
    payload.detectionResults
      .filter(isFailedDetection)
      .map((detection) => ({ payload, detection }))
  );
  const before = tasks.length;
  if (options.dryRun || before === 0) {
    return { failedBefore: before, retried: 0, recovered: 0, failedAfter: before };
  }

  const backupDir = createBackup(options.batchDir);
  const retryResults = await runWorkers(tasks, options);
  const retriedAt = new Date().toISOString();
  for (const entry of payloads) {
    const failed = entry.payload.detectionResults.filter(isFailedDetection);
    entry.payload.failedResultDiscoveries = failed
      .map((item) => item.publicationId)
      .filter(Boolean);
    entry.payload.summary = buildSummary(entry.payload);
    entry.payload.llm = {
      provider: getLlmProvider(),
      model: getLlmModel(),
      cacheNamespace: getLlmCacheNamespace(),
    };
    entry.payload.retryProcessedAt = retriedAt;
    atomicWrite(entry.filePath, JSON.stringify(entry.payload, null, 2));
  }
  rebuildOutputs(options.batchDir, payloads);

  const failedAfter = payloads.reduce(
    (total, { payload }) =>
      total + payload.detectionResults.filter(isFailedDetection).length,
    0
  );
  const report = {
    provider: getLlmProvider(),
    model: getLlmModel(),
    failedBefore: before,
    retried: retryResults.length,
    recovered: retryResults.filter((result) => result.success).length,
    failedAfter,
    backupDir,
    completedAt: retriedAt,
  };
  fs.appendFileSync(
    path.join(options.batchDir, "retry_history.jsonl"),
    `${JSON.stringify(report)}\n`
  );
  atomicWrite(
    path.join(options.batchDir, "retry_report.json"),
    JSON.stringify(report, null, 2)
  );
  return report;
}

async function main() {
  const options = parseArgs(process.argv.slice(2));
  const report = await retryFailedDetections(options);
  console.log(JSON.stringify(report, null, 2));
}

if (path.resolve(process.argv[1] || "") === __filename) {
  main().catch((error) => {
    console.error(`Fatal error: ${safeError(error)}`);
    process.exit(1);
  });
}
