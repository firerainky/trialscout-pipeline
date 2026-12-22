#!/usr/bin/env node

import { safeError } from "../utils/safe-error.js";
import "dotenv/config";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import { parse as parseCsv } from "csv-parse/sync";
import { stringify } from "csv-stringify/sync";
import { registrationDiscovery } from "../discovery/registration.js";
import { publicationDiscovery } from "../discovery/publication/index.js";
import { resultsDiscovery } from "../discovery/results.js";
import {
  maxDateFilter,
  minDateFilter,
  publicationIdentifier,
} from "../utils/utils.js";
import { writeRegistrationLiveCache } from "../utils/server_utils.js";
import {
  getLlmCacheNamespace,
  getLlmModel,
  getLlmProvider,
} from "../utils/llm.js";
import {
  extractTrialIdFromCsvRow,
  registrationFromCsvRow,
} from "./csv-registration.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

function usage() {
  const script = path.relative(process.cwd(), __filename);
  console.log(`Usage: node ${script} --input <file> [options]

Options:
  --input <file>          CSV file containing trials (supports Registry ID(s), nct_id, or trial_id)
  --registration-source <csv|registry>
                          Build registration data from each CSV row without registry requests
                          (default: csv; use registry to restore the original behavior)
  --output-csv <file>     Where to append summary rows (default: <input>_progress.csv)
  --publications-csv <file>
                          One row per trial-publication candidate, including portable local PDF paths
  --json-dir <dir>        Directory for per-row JSON payloads (default: <input>_progress_json/)
  --progress <file>       JSON file tracking processed/failed rows (default: <input>_progress.json)
  --delimiter <char>      CSV delimiter for the input file (default: ,)
  --trial-id <id>         Process only the row with this registry ID
  --limit <number>        Process at most this many matching, pending rows
  --retry-errors          Re-run rows previously marked as errors
  --validation-run        Enable validation mode with dataset-based date filtering
  --user-corpus <path>    Add a deduplicated local corpus as a publication-discovery strategy
  --user-corpus-top-k <n> Maximum local-paper candidates per trial (default: 5)
  --help                  Show this message
`);
}

function parseArgs(argv) {
  const options = {
    input: null,
    outputCsv: null,
    publicationsCsv: null,
    jsonDir: null,
    progressFile: null,
    delimiter: ",",
    retryErrors: false,
    validationRun: false,
    registrationSource: "csv",
    trialId: null,
    limit: null,
    userCorpusPath: null,
    userCorpusTopK: 5,
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    switch (arg) {
      case "--input":
        options.input = argv[++i];
        break;
      case "--output-csv":
        options.outputCsv = argv[++i];
        break;
      case "--publications-csv":
        options.publicationsCsv = argv[++i];
        break;
      case "--json-dir":
        options.jsonDir = argv[++i];
        break;
      case "--progress":
        options.progressFile = argv[++i];
        break;
      case "--delimiter":
        options.delimiter = argv[++i];
        break;
      case "--trial-id":
        options.trialId = argv[++i]?.trim();
        break;
      case "--limit":
        options.limit = Number.parseInt(argv[++i], 10);
        break;
      case "--retry-errors":
        options.retryErrors = true;
        break;
      case "--validation-run":
        options.validationRun = true;
        break;
      case "--user-corpus":
        options.userCorpusPath = argv[++i];
        break;
      case "--user-corpus-top-k":
        options.userCorpusTopK = Number.parseInt(argv[++i], 10);
        break;
      case "--registration-source":
        options.registrationSource = argv[++i];
        break;
      case "--help":
        usage();
        process.exit(0);
        break;
      default:
        console.error(`Unknown argument: ${arg}`);
        usage();
        process.exit(1);
    }
  }

  if (!options.input) {
    console.error("Missing required --input flag.");
    usage();
    process.exit(1);
  }

  if (!["csv", "registry"].includes(options.registrationSource)) {
    console.error("--registration-source must be either csv or registry.");
    usage();
    process.exit(1);
  }

  if (options.trialId !== null && !options.trialId) {
    console.error("--trial-id requires a non-empty registry ID.");
    process.exit(1);
  }

  if (
    options.limit !== null &&
    (!Number.isInteger(options.limit) || options.limit < 1)
  ) {
    console.error("--limit must be a positive integer.");
    process.exit(1);
  }
  if (
    !Number.isInteger(options.userCorpusTopK) ||
    options.userCorpusTopK < 1
  ) {
    console.error("--user-corpus-top-k must be a positive integer.");
    process.exit(1);
  }
  if (options.userCorpusPath) {
    options.userCorpusPath = path.resolve(options.userCorpusPath);
    if (!fs.existsSync(options.userCorpusPath)) {
      console.error(`--user-corpus does not exist: ${options.userCorpusPath}`);
      process.exit(1);
    }
  }

  const resolvedInput = path.resolve(options.input);
  const inputBase = path.basename(resolvedInput, path.extname(resolvedInput));

  // Create run-specific folder in prototype/out directory
  const prototypeRoot = path.resolve(__dirname, "../..");
  const outDir = path.join(prototypeRoot, "out");
  const timestamp =
    new Date().toISOString().replace(/[:.]/g, "-").split("T")[0] +
    "_" +
    new Date().toTimeString().split(" ")[0].replace(/:/g, "-");
  const runFolder = path.join(outDir, `live_run_${inputBase}_${timestamp}`);

  const defaultOutputCsv = path.join(runFolder, `${inputBase}_results.csv`);
  const defaultPublicationsCsv = path.join(
    runFolder,
    `${inputBase}_trial_publications.csv`
  );
  const defaultProgressFile = path.join(
    runFolder,
    `${inputBase}_progress.json`
  );
  const defaultJsonDir = path.join(runFolder, `${inputBase}_json`);

  const resolvedOutputCsv = options.outputCsv
    ? path.resolve(options.outputCsv)
    : defaultOutputCsv;
  const resolvedProgressFile = options.progressFile
    ? path.resolve(options.progressFile)
    : defaultProgressFile;
  const resolvedJsonDir = options.jsonDir
    ? path.resolve(options.jsonDir)
    : defaultJsonDir;
  const resolvedPublicationsCsv = options.publicationsCsv
    ? path.resolve(options.publicationsCsv)
    : defaultPublicationsCsv;

  return {
    ...options,
    input: resolvedInput,
    outputCsv: resolvedOutputCsv,
    publicationsCsv: resolvedPublicationsCsv,
    jsonDir: resolvedJsonDir,
    progressFile: resolvedProgressFile,
    runFolder,
  };
}

function ensureDir(dirPath) {
  fs.mkdirSync(dirPath, { recursive: true });
}

function ensureOutputCsv(filePath) {
  if (fs.existsSync(filePath)) {
    return;
  }
  const header = [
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
  fs.writeFileSync(filePath, stringify([header]));
}

function ensurePublicationsCsv(filePath) {
  if (fs.existsSync(filePath)) return;
  const header = [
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
  fs.writeFileSync(filePath, stringify([header]));
}

function readInputRows(filePath, delimiter) {
  const content = fs.readFileSync(filePath, "utf8");
  return parseCsv(content, {
    columns: true,
    skip_empty_lines: true,
    bom: true,
    delimiter,
  });
}

function formatDuration(ms) {
  if (!Number.isFinite(ms)) {
    return "n/a";
  }
  const totalSeconds = Math.max(0, Math.round(ms / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  const parts = [];
  if (hours) parts.push(`${hours}h`);
  if (minutes || hours) parts.push(`${minutes}m`);
  parts.push(`${seconds}s`);
  return parts.join(" ");
}

function formatAvg(ms) {
  if (!Number.isFinite(ms)) return "n/a";
  return `${(ms / 1000).toFixed(1)}s`;
}

function normalizeProgress(progress) {
  Object.entries(progress.rows).forEach(([key, entry]) => {
    if (
      entry?.status === "processing" &&
      entry.jsonWritten &&
      entry.csvAppended
    ) {
      progress.rows[key] = {
        ...entry,
        status: "success",
        error: null,
      };
    }
  });
}

function loadProgress(progressFile, inputPath, llmNamespace) {
  if (!fs.existsSync(progressFile)) {
    return { input: inputPath, llmNamespace, rows: {}, durationsMs: [] };
  }

  let parsed;
  try {
    parsed = JSON.parse(fs.readFileSync(progressFile, "utf8"));
  } catch (error) {
    console.error("Failed to read progress file. Starting fresh.", safeError(error));
    return { input: inputPath, llmNamespace, rows: {}, durationsMs: [] };
  }
  if (parsed.input && parsed.input !== inputPath) {
    console.warn(
      `Progress file references ${parsed.input}, but current input is ${inputPath}. Starting fresh.`
    );
    return { input: inputPath, llmNamespace, rows: {}, durationsMs: [] };
  }
  const hasExistingRows = Object.keys(parsed.rows || {}).length > 0;
  const previousNamespace =
    parsed.llmNamespace || (hasExistingRows ? "deepseek__deepseek-flash" : null);
  if (previousNamespace && previousNamespace !== llmNamespace) {
    throw new Error(
      `Progress belongs to LLM ${previousNamespace}, but current LLM is ${llmNamespace}. ` +
        "Use a new output directory and progress file."
    );
  }
  const progress = {
    input: inputPath,
    llmNamespace,
    rows: parsed.rows || {},
    durationsMs: parsed.durationsMs || [],
  };
  normalizeProgress(progress);
  return progress;
}

function saveProgress(progressFile, progress) {
  const payload = {
    input: progress.input,
    llmNamespace: progress.llmNamespace,
    rows: progress.rows,
    durationsMs: progress.durationsMs || [],
  };
  fs.writeFileSync(progressFile, JSON.stringify(payload, null, 2));
}

function getRowStatus(progress, rowIndex) {
  const key = String(rowIndex);
  return progress.rows[key];
}

function recordRowStatus(progress, rowIndex, data) {
  const key = String(rowIndex);
  progress.rows[key] = {
    ...(progress.rows[key] || {}),
    ...data,
    updatedAt: new Date().toISOString(),
  };
}

function shouldProcessRow(progress, rowIndex, retryErrors) {
  const entry = getRowStatus(progress, rowIndex);
  if (!entry) {
    return true;
  }
  if (entry.status === "success") {
    return false;
  }
  if (entry.status === "error") {
    return retryErrors;
  }
  return true;
}

function extractTrialId(row) {
  return extractTrialIdFromCsvRow(row);
}

function appendSummaryRow(outputCsv, summary) {
  const row = [
    summary.nct_id,
    summary.trial_id,
    summary.llm_provider,
    summary.llm_model,
    summary.tool_results ? "TRUE" : "FALSE",
    summary.has_error ? "TRUE" : "FALSE",
    summary.tool_prompted_pmids,
    summary.tool_result_pmids,
    summary.tool_prompted_publication_ids,
    summary.tool_result_publication_ids,
    summary.tool_ident_steps,
    summary.earliest_result_publication,
    summary.earliest_result_publication_date,
    summary.failed_publication_discoveries,
    summary.failed_result_discoveries,
  ];
  fs.appendFileSync(outputCsv, stringify([row]));
}

function appendPublicationRows(publicationsCsv, trialId, detectionResults) {
  const rows = detectionResults.map((detection) => {
    const publication = detection.publication || {};
    const sources = detection.sources || [];
    return [
      trialId,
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
  });
  if (rows.length > 0) {
    fs.appendFileSync(publicationsCsv, stringify(rows));
  }
}

function buildSummary({
  trialId,
  publicationErrors,
  detectionResults,
  failedResultDiscoveries,
  rowError,
}) {
  const promptedPmids = detectionResults.map((res) => res.pmid).filter(Boolean);
  const promptedPublicationIds = detectionResults
    .map((res) => res.publicationId)
    .filter(Boolean);

  const positives = detectionResults.filter((res) => res.hasResults === true);

  const toolResultPmids = positives.map((res) => res.pmid).filter(Boolean);
  const toolResultPublicationIds = positives
    .map((res) => res.publicationId)
    .filter(Boolean);
  const toolIdentSteps = [
    ...new Set(positives.flatMap((res) => res.sources || [])),
  ].filter(Boolean);

  // Find the earliest result publication
  const positivesWithDates = positives.filter(
    (res) => res.publicationId && res.publicationDate
  );

  let earliestResultPublication = "";
  let earliestResultPublicationDate = "";

  if (positivesWithDates.length > 0) {
    // Sort by publicationDate (ascending) and take the first
    const sorted = [...positivesWithDates].sort((a, b) => {
      const dateA = a.publicationDate;
      const dateB = b.publicationDate;
      if (dateA < dateB) return -1;
      if (dateA > dateB) return 1;
      return 0;
    });

    const earliest = sorted[0];
    earliestResultPublication = earliest.publicationId;
    earliestResultPublicationDate = earliest.publicationDate;
  }

  // Extract failed publication discovery sources (function names that failed)
  const failedPubDiscoveries = (publicationErrors || [])
    .map((err) => err.fn || "unknown")
    .filter(Boolean);

  const hasError =
    Boolean(rowError) ||
    (publicationErrors?.length || 0) > 0 ||
    (failedResultDiscoveries?.length || 0) > 0;

  return {
    nct_id: trialId,
    trial_id: trialId,
    llm_provider: getLlmProvider(),
    llm_model: getLlmModel(),
    tool_results: positives.length > 0,
    has_error: hasError,
    tool_prompted_pmids: promptedPmids.join(","),
    tool_result_pmids: toolResultPmids.join(","),
    tool_prompted_publication_ids: promptedPublicationIds.join(","),
    tool_result_publication_ids: toolResultPublicationIds.join(","),
    tool_ident_steps: toolIdentSteps.join(","),
    earliest_result_publication: earliestResultPublication,
    earliest_result_publication_date: earliestResultPublicationDate,
    failed_publication_discoveries: failedPubDiscoveries.join(","),
    failed_result_discoveries: (failedResultDiscoveries || []).join(","),
  };
}

async function processRow({ row, rowIndex, totalRows, options, progress }) {
  const trialId = extractTrialId(row);
  if (!trialId) {
    throw new Error(`Row ${rowIndex + 1} is missing a trial_id column/value.`);
  }

  console.log(`\n[${rowIndex + 1}/${totalRows}] Processing ${trialId}...`);
  const startedAt = Date.now();

  recordRowStatus(progress, rowIndex, {
    trial_id: trialId,
    status: "processing",
  });
  saveProgress(options.progressFile, progress);

  let publicationErrors = [];
  let detectionResults = [];

  try {
    const trialData =
      options.registrationSource === "csv"
        ? registrationFromCsvRow(row)
        : await registrationDiscovery(trialId);
    if (trialData) {
      writeRegistrationLiveCache(trialId, trialData);
    }
    // Uses default live strategies from config
    const [publications = [], pubErrors = []] = await publicationDiscovery(
      trialId,
      undefined,
      {
        userCorpusPath: options.userCorpusPath,
        userCorpusTopK: options.userCorpusTopK,
      }
    );

    // Apply validation filtering if enabled
    let eligiblePublications = publications;
    if (options.validationRun) {
      const dataset = row.dataset || row.Dataset;
      const maxDate = dataset === "iv" ? "2020-11-17" : "2023-02-15";
      const { eligible } = maxDateFilter(publications, maxDate);
      eligiblePublications = eligible;
      console.log(
        `  → Validation filtering (dataset=${dataset}): ${publications.length} → ${eligiblePublications.length} publications`
      );
    }

    // Filter out publications before trial start date
    let publicationsBeforeStart = [];
    if (trialData?.startDate) {
      const beforeFilterCount = eligiblePublications.length;

      const { eligible, filtered } = minDateFilter(
        eligiblePublications,
        trialData.startDate
      );

      eligiblePublications = eligible;
      publicationsBeforeStart = filtered;

      console.log(
        `  → Start date filtering: ${beforeFilterCount} → ${eligiblePublications.length} publications (${publicationsBeforeStart.length} before start)`
      );
    }

    publicationErrors = pubErrors || [];

    const publicationsWithIdentifiers = (eligiblePublications || []).filter(
      (publication) => publicationIdentifier(publication)
    );

    // Track failed result discoveries separately
    const failedResultDiscoveries = [];

    detectionResults = await Promise.all(
      publicationsWithIdentifiers.map(async (pub) => {
        const identifier = publicationIdentifier(pub);
        try {
          const detection = await resultsDiscovery(trialId, identifier);
          const hasResults = detection?.content?.hasResults === true;
          return {
            publicationId: identifier,
            pmid: pub.pmid || null,
            doi: pub.doi || null,
            localPaperKey: pub.localPaperKey || null,
            publicationDate: pub.publicationDate || null,
            sources: Array.isArray(pub.sources) ? pub.sources : [],
            publication: {
              title: pub.title || null,
              doi: pub.doi || null,
              localPaperKey: pub.localPaperKey || null,
              localPdfRelativePath: pub.localPdfRelativePath || null,
              corpusScore: pub.corpusScore ?? null,
              corpusDirectRegistryMatch:
                pub.corpusDirectRegistryMatch ?? null,
            },
            result: detection?.content || null,
            hasResults,
            tokens: detection?.tokens ?? null,
            success: detection?.success ?? false,
          };
        } catch (error) {
          console.error(
            `    ⚠ Result discovery failed for ${identifier}: ${safeError(error)}`
          );
          failedResultDiscoveries.push(identifier);
          return {
            publicationId: identifier,
            pmid: pub.pmid || null,
            doi: pub.doi || null,
            localPaperKey: pub.localPaperKey || null,
            publicationDate: pub.publicationDate || null,
            sources: Array.isArray(pub.sources) ? pub.sources : [],
            publication: {
              title: pub.title || null,
              doi: pub.doi || null,
              localPaperKey: pub.localPaperKey || null,
              localPdfRelativePath: pub.localPdfRelativePath || null,
              corpusScore: pub.corpusScore ?? null,
              corpusDirectRegistryMatch:
                pub.corpusDirectRegistryMatch ?? null,
            },
            result: null,
            hasResults: false,
            tokens: null,
            success: false,
            error: safeError(error),
          };
        }
      })
    );

    const rowDurationMs = Date.now() - startedAt;
    const summary = buildSummary({
      trialId,
      publicationErrors,
      detectionResults,
      failedResultDiscoveries,
      rowError: null,
    });

    const payload = {
      rowIndex,
      trial_id: trialId,
      llm: {
        provider: getLlmProvider(),
        model: getLlmModel(),
        cacheNamespace: getLlmCacheNamespace(),
      },
      trial: trialData,
      publications: eligiblePublications,
      publicationsFilteredByStartDate: publicationsBeforeStart,
      publicationErrors,
      detectionResults,
      failedResultDiscoveries,
      summary,
      durationMs: rowDurationMs,
      processedAt: new Date().toISOString(),
    };

    const jsonPath = path.join(
      options.jsonDir,
      `${encodeURIComponent(trialId)}.json`
    );
    fs.writeFileSync(jsonPath, JSON.stringify(payload, null, 2));
    recordRowStatus(progress, rowIndex, { jsonWritten: true });
    saveProgress(options.progressFile, progress);

    appendSummaryRow(options.outputCsv, summary);
    appendPublicationRows(options.publicationsCsv, trialId, detectionResults);
    recordRowStatus(progress, rowIndex, { csvAppended: true });
    saveProgress(options.progressFile, progress);

    recordRowStatus(progress, rowIndex, {
      trial_id: trialId,
      llm: {
        provider: getLlmProvider(),
        model: getLlmModel(),
        cacheNamespace: getLlmCacheNamespace(),
      },
      status: "success",
      error: null,
      jsonWritten: true,
      csvAppended: true,
    });
    progress.durationsMs = progress.durationsMs || [];
    progress.durationsMs.push(rowDurationMs);
    saveProgress(options.progressFile, progress);

    console.log(
      `  ✓ Completed ${trialId} in ${formatAvg(rowDurationMs)} (publications: ${
        detectionResults.length
      })`
    );
  } catch (error) {
    console.error(`  ✗ Failed ${trialId}: ${safeError(error)}`);
    const errorPayload = {
      rowIndex,
      trial_id: trialId,
      error: safeError(error),
      publicationErrors,
      processedAt: new Date().toISOString(),
    };
    const fileSafe = trialId
      ? encodeURIComponent(trialId)
      : `row-${String(rowIndex + 1).padStart(4, "0")}`;
    const errorJsonPath = path.join(options.jsonDir, `${fileSafe}_error.json`);
    fs.writeFileSync(errorJsonPath, JSON.stringify(errorPayload, null, 2));

    recordRowStatus(progress, rowIndex, {
      trial_id: trialId,
      status: "error",
      error: safeError(error),
    });
    saveProgress(options.progressFile, progress);

    throw error;
  }
}

async function main() {
  const runStartedAt = Date.now();
  const options = parseArgs(process.argv.slice(2));

  // Ensure run folder exists (contains all outputs)
  if (options.runFolder) {
    ensureDir(options.runFolder);
  }
  ensureDir(path.dirname(options.outputCsv));
  ensureDir(path.dirname(options.publicationsCsv));
  ensureDir(options.jsonDir);
  ensureDir(path.dirname(options.progressFile));
  ensureOutputCsv(options.outputCsv);
  ensurePublicationsCsv(options.publicationsCsv);

  const rows = readInputRows(options.input, options.delimiter);
  if (rows.length === 0) {
    console.log("No rows found in the input CSV.");
    return;
  }

  // If validation run, check that dataset column exists
  if (options.validationRun) {
    if (rows.length > 0) {
      const firstRow = rows[0];
      const hasDatasetColumn = Object.keys(firstRow).some(
        (key) => key.toLowerCase() === "dataset"
      );
      if (!hasDatasetColumn) {
        console.error(
          "Error: --validation-run requires input CSV to have a 'dataset' column"
        );
        process.exit(1);
      }
    }
    console.log(
      `Validation mode enabled - will apply dataset-based date filtering`
    );
  }

  console.log(
    `\nOutput will be written to: ${
      options.runFolder || path.dirname(options.outputCsv)
    }\n`
  );
  console.log(
    options.registrationSource === "csv"
      ? "Registration source: CSV rows (registry websites will not be requested)."
      : "Registration source: registry websites."
  );

  const progress = loadProgress(
    options.progressFile,
    options.input,
    getLlmCacheNamespace()
  );

  const matchingRows = rows
    .map((row, index) => ({ row, rowIndex: index }))
    .filter(({ row }) => {
      if (!options.trialId) return true;
      return (
        extractTrialId(row).toLowerCase() === options.trialId.toLowerCase()
      );
    });

  if (matchingRows.length === 0) {
    console.log(`No row found for trial ID ${options.trialId}.`);
    return;
  }

  let plan = matchingRows
    .filter(({ rowIndex }) =>
      shouldProcessRow(progress, rowIndex, options.retryErrors)
    );

  if (options.limit !== null) {
    plan = plan.slice(0, options.limit);
  }

  if (plan.length === 0) {
    console.log(
      options.retryErrors
        ? "No errored rows left to retry."
        : "Everything in this input file is already processed."
    );
    return;
  }

  console.log(
    `Ready to process ${plan.length} of ${matchingRows.length} matching row(s)${
      options.retryErrors ? " (retrying errors only)" : ""
    }.`
  );

  let successCount = 0;
  let failureCount = 0;

  for (const item of plan) {
    try {
      await processRow({
        ...item,
        totalRows: rows.length,
        options,
        progress,
      });
      const durations = progress.durationsMs || [];
      const avgRowMs =
        durations.length > 0
          ? durations.reduce((sum, val) => sum + val, 0) / durations.length
          : 0;
      const completedThisRun = successCount + failureCount + 1;
      const remaining = Math.max(plan.length - completedThisRun, 0);
      const estRemainingMs = avgRowMs * remaining;
      const estTotalMs = avgRowMs * plan.length;
      console.log(
        `  ⏱ Avg row: ${formatAvg(avgRowMs)} | ETA remaining: ${formatDuration(
          estRemainingMs
        )} | Est. total runtime: ${formatDuration(estTotalMs)}`
      );
      successCount += 1;
    } catch {
      failureCount += 1;
    }
  }

  const entries = Object.values(progress.rows);
  const totalSuccess = entries.filter(
    (entry) => entry.status === "success"
  ).length;
  const totalErrors = entries.filter(
    (entry) => entry.status === "error"
  ).length;
  const pending = rows.length - totalSuccess - totalErrors;

  console.log("\nRun complete.");
  console.log(
    `  This run → Success: ${successCount}, Failures: ${failureCount}`
  );
  console.log(
    `  Overall   → Success: ${totalSuccess}, Failures: ${totalErrors}, Pending: ${pending}`
  );
  console.log(
    `\n  Run folder: ${options.runFolder || path.dirname(options.outputCsv)}`
  );
  console.log(`  Output CSV: ${options.outputCsv}`);
  console.log(`  JSON dir:   ${options.jsonDir}`);
  if ((progress.durationsMs || []).length) {
    const avgRowMs =
      progress.durationsMs.reduce((sum, val) => sum + val, 0) /
      progress.durationsMs.length;
    console.log(
      `  Avg row time: ${formatAvg(avgRowMs)} over ${
        progress.durationsMs.length
      } row(s)`
    );
  }
  console.log(
    `  Actual runtime this session: ${formatDuration(
      Date.now() - runStartedAt
    )}`
  );
  console.log(`  Progress:   ${options.progressFile}`);
}

main().catch((error) => {
  console.error("Fatal error:", safeError(error));
  process.exit(1);
});
