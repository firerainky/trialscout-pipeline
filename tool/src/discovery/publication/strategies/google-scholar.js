import {
  log,
  retryAsync,
  rateLimitedPubmedCall,
} from "../../../utils/utils.js";
import { cacheResultToFile } from "../../../utils/cache.js";
import { citationMatch } from "../../../utils/pubmed_utils.js";
import axios from "axios";
import ncbi from "node-ncbi";
import Fuse from "fuse.js";
import { findCrossrefPublicationByTitle } from "../crossref.js";

const SERPER_API_KEY = process.env.SERPER_API_KEY;

const fuseOptions = {
  keys: ["title"],
};

const externalErrorSummary = (error) => {
  const status = error?.response?.status;
  const code = error?.code;
  return [error?.message || "Unknown external request error", status && `HTTP ${status}`, code]
    .filter(Boolean)
    .join("; ");
};

const serperSearch = async (trialId) => {
  const config = {
    method: "post",
    maxBodyLength: Infinity,
    url: "https://google.serper.dev/scholar",
    timeout: 10000,
    headers: {
      "X-API-KEY": SERPER_API_KEY,
      "Content-Type": "application/json",
    },

    data: JSON.stringify({
      q: trialId,
      autocorrect: false,
    }),
  };
  const response = await axios.request(config);
  return response.data;
};

export const parseSerperResults = (response) =>
  response?.organic
    ?.filter((item) => item?.title)
    .map((item) => ({
      title: item.title,
      url: item.link || null,
      snippet: item.snippet || null,
      publicationInfo: item.publicationInfo || null,
      publicationYear: item.year || null,
      scholarId: item.clusterId || item.id || null,
    })) || [];

/**
 * Find publication by title using multiple methods
 * @param {object} scholarResult - Google Scholar metadata for one result
 */
export const findWithTitle = async (
  scholarResult,
  { crossrefLookup = findCrossrefPublicationByTitle } = {}
) => {
  const title = scholarResult.title;
  try {
    console.log("Searching for article with title ", title);

    const citationPmids = await rateLimitedPubmedCall(
      () => citationMatch(title),
      `citationMatch: "${title.slice(0, 40)}..."`
    );
    if (citationPmids && citationPmids.length > 0) {
      console.log("Found article in citation match with title ", title);
      return citationPmids.map((pmid) => {
        return {
          pmid: pmid + "",
        };
      });
    }

    const searchHits = await retryAsync(
      () =>
        rateLimitedPubmedCall(
          () => ncbi.pubmed.search(title, undefined, 100),
          `title search: "${title.slice(0, 40)}..."`
        ),
      { retries: 3, minTimeout: 1000, label: `PubMed title search` }
    );
    if (searchHits?.papers && searchHits?.papers.length > 0) {
      const papers = searchHits.papers;

      // Fuzzy search of pubmed results
      const fuse = new Fuse(papers, fuseOptions);
      const results = fuse.search(title);
      const bestMatch = results[0]?.item;

      console.log("Found article in pubmed with title ", title);
      if (bestMatch) {
        return [
          {
            pmid: bestMatch.pmid + "",
          },
        ];
      }
    }
    const crossrefPublication = await crossrefLookup(title);
    if (crossrefPublication) {
      console.log("Found DOI-only article in Crossref with title ", title);
      return [
        {
          ...crossrefPublication,
          scholarUrl: scholarResult.url,
          scholarId: scholarResult.scholarId,
        },
      ];
    }

    console.log("No PubMed or Crossref article found with title ", title);
    return null;
  } catch (error) {
    console.error(
      `Failed to search for article with title ${title}: ${externalErrorSummary(
        error
      )}`
    );
    return null;
  }
};

export const searchGoogleScholar = async (registration) => {
  log(`Attempting google scholar search for ${registration.trialId}`);

  const response = await cacheResultToFile(
    () =>
      retryAsync(() => serperSearch(registration.trialId), {
        retries: 3,
        minTimeout: 1000,
        label: `Serper Scholar: ${registration.trialId}`,
      }),
    `serper-${registration?.trialId}`,
    "google_scholar"
  );

  const scholarResults = parseSerperResults(response);

  if (scholarResults.length === 0) {
    return { results: [] };
  }

  const promises = scholarResults.map((result) => findWithTitle(result));
  const pubs = await Promise.all(promises);

  return {
    results: pubs.filter(Boolean).flat(),
  };
};

export const searchGoogleScholarCached = async (registration) => {
  return await cacheResultToFile(
    () => searchGoogleScholar(registration),
    `google-scholar-no-scrape-v2-${registration?.trialId}`,
    "google_scholar"
  );
};
