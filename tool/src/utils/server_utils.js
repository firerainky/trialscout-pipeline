import { safeError } from "./safe-error.js";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "fs";
import { publicationIdentifier } from "./utils.js";

const CACHE_DIRS = [
  "./request_cache/registrations",
  "./request_cache/publications",
  "./request_cache/results",
];

const cacheKey = (value) => encodeURIComponent(String(value));

for (const dir of CACHE_DIRS) {
  if (!existsSync(dir)) {
    mkdirSync(dir, { recursive: true });
  }
}

export const fetchRegistrationLiveCache = (trialId) => {
  try {
    const path = `./request_cache/registrations/${cacheKey(trialId)}.json`;
    const file = readFileSync(path);
    return JSON.parse(file);
  } catch (err) {
    console.error("Failed to fetch registration from cache");
    console.error(safeError(err));
    return null;
  }
};

export const writeRegistrationLiveCache = (trialId, registration) => {
  try {
    const path = `./request_cache/registrations/${cacheKey(trialId)}.json`;
    writeFileSync(path, JSON.stringify(registration));
    return true;
  } catch (err) {
    console.error("Failed to write registration to cache");
    console.error(safeError(err));
    return false;
  }
};

export const writePublicationsLiveCache = (publications) => {
  const statuses = publications.map((pub) => {
    try {
      const identifier = publicationIdentifier(pub);
      if (!identifier) {
        throw new Error("publication requires a PMID, DOI, or local paper key");
      }
      const path = `./request_cache/publications/${cacheKey(identifier)}.json`;
      writeFileSync(path, JSON.stringify(pub));
      return true;
    } catch (err) {
      console.error("Failed to write publication to cache");
      console.error(safeError(err));
      return false;
    }
  });

  return statuses.every(Boolean);
};

export const fetchPublicationLiveCache = (identifier) => {
  try {
    const path = `./request_cache/publications/${cacheKey(identifier)}.json`;
    const file = readFileSync(path);
    return JSON.parse(file);
  } catch (err) {
    console.error("Failed to read publication from cache");
    console.error(safeError(err));
    return null;
  }
};

const resultCacheDirectory = (trialId, namespace) =>
  namespace
    ? `./request_cache/results/${cacheKey(namespace)}/${cacheKey(trialId)}`
    : `./request_cache/results/${cacheKey(trialId)}`;

export const fetchResultsLiveCache = (trialId, pmid, namespace = null) => {
  try {
    const path = `${resultCacheDirectory(trialId, namespace)}/${cacheKey(pmid)}.json`;
    const file = readFileSync(path);
    return JSON.parse(file);
  } catch (err) {
    console.log("Failed to read results from cache");
    return null;
  }
};

export const writeResultsLiveCache = (
  trialId,
  pmid,
  results,
  namespace = null
) => {
  try {
    const trialDir = resultCacheDirectory(trialId, namespace);
    if (!existsSync(trialDir)) {
      mkdirSync(trialDir, { recursive: true });
    }
    const path = `${trialDir}/${cacheKey(pmid)}.json`;
    writeFileSync(path, JSON.stringify(results));
    return true;
  } catch (err) {
    console.error("Failed to write results to cache");
    console.error(safeError(err));
    return false;
  }
};
