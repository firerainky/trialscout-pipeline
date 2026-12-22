import { safeError } from "../utils/safe-error.js";
/**
 * Fetch registration data from the Chinese Clinical Trial Registry (ChiCTR).
 *
 * It prefers the original XML export and can parse the public detail HTML when
 * the XML endpoint is unavailable behind ChiCTR's browser challenge.
 */

import * as cheerio from "cheerio";
import fsSync from "fs";
import fs from "fs/promises";
import path from "path";
import { fileURLToPath } from "url";
import { log } from "../utils/utils.js";
import { REGISTRY_TYPES } from "./utils.js";

const CHCTR_BASE_URL = "https://www.chictr.org.cn";
const DEFAULT_TIMEOUT_MS = 30_000;
const BROWSER_CHALLENGE_TIMEOUT_MS = 20_000;

const BROWSER_HEADERS = {
  "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
  "Cache-Control": "no-cache",
  Pragma: "no-cache",
  "User-Agent":
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) " +
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36",
};

const SEARCH_FIELDS = [
  "title",
  "officialname",
  "subjectid",
  "regstatus",
  "regno",
  "secondaryid",
  "applier",
  "studyleader",
  "createyear",
  "sponsor",
  "secsponsor",
  "sourceofspends",
  "studyailment",
  "studyailmentcode",
  "studytype",
  "studystage",
  "studydesign",
  "recruitmentstatus",
  "gender",
  "agreetosign",
  "measure",
  "country",
  "province",
  "city",
  "institution",
  "institutionlevel",
  "intercode",
  "ethicalcommitteesanction",
  "whetherpublic",
  "minstudyexecutetime",
  "maxstudyexecutetime",
];

class CookieJar {
  constructor(initialCookie = "") {
    this.cookies = new Map();
    for (const part of initialCookie.split(";")) {
      const separator = part.indexOf("=");
      if (separator < 1) continue;
      this.cookies.set(
        part.slice(0, separator).trim(),
        part.slice(separator + 1).trim()
      );
    }
  }

  update(headers) {
    const values =
      typeof headers.getSetCookie === "function"
        ? headers.getSetCookie()
        : [headers.get("set-cookie")].filter(Boolean);

    for (const value of values) {
      // A Cookie header only needs the first name=value part of Set-Cookie.
      const match = value.match(/(?:^|,\s*)([^=;,\s]+)=([^;,]*)/);
      if (match) this.cookies.set(match[1], match[2]);
    }
  }

  toString() {
    return [...this.cookies.entries()]
      .map(([name, value]) => `${name}=${value}`)
      .join("; ");
  }
}

export const isValidTrialId = (trialId) =>
  /^ChiCTR(?:-[A-Z0-9]+)*-?\d{8,10}$/i.test(String(trialId || "").trim());

export const buildSearchUrl = (trialId, baseUrl = CHCTR_BASE_URL) => {
  const normalizedTrialId = String(trialId || "").trim();
  if (!isValidTrialId(normalizedTrialId)) {
    throw new Error(`Invalid ChiCTR registration number: ${trialId}`);
  }

  const url = new URL("/searchproj.html", baseUrl);
  for (const field of SEARCH_FIELDS) {
    url.searchParams.set(field, field === "regno" ? normalizedTrialId : "");
  }
  url.searchParams.set("btngo", "btn");
  return url;
};

const isWafResponse = (status, body) =>
  status === 405 ||
  /访问被阻断|potential threats to the server|CF_APP_WAF|verifying your browser|aliyunwaf_|acw_sc__v2/i.test(
    body
  );

class WafChallengeError extends Error {
  constructor(status, url, body) {
    super(
      `ChiCTR blocked the automated request (${status}). ` +
        "The site is protected by a browser/WAF challenge."
    );
    this.name = "WafChallengeError";
    this.status = status;
    this.url = url;
    this.body = body;
  }
}

const requestText = async (
  url,
  {
    accept,
    referer,
    cookieJar,
    fetchImpl,
    userAgent = BROWSER_HEADERS["User-Agent"],
    timeoutMs = DEFAULT_TIMEOUT_MS,
  }
) => {
  const cookie = cookieJar.toString();
  const response = await fetchImpl(url, {
    method: "GET",
    redirect: "follow",
    signal: AbortSignal.timeout(timeoutMs),
    headers: {
      ...BROWSER_HEADERS,
      "User-Agent": userAgent,
      Accept: accept,
      ...(referer ? { Referer: referer } : {}),
      ...(cookie ? { Cookie: cookie } : {}),
    },
  });

  cookieJar.update(response.headers);
  const body = await response.text();

  if (isWafResponse(response.status, body)) {
    throw new WafChallengeError(response.status, response.url || String(url), body);
  }

  if (!response.ok) {
    throw new Error(
      `ChiCTR request failed: ${response.status} ${response.statusText} (${url})`
    );
  }

  return {
    body,
    contentType: response.headers.get("content-type") || "",
    url: response.url || String(url),
  };
};

const absoluteUrl = (candidate, pageUrl) => {
  if (!candidate || /^javascript:/i.test(candidate)) return null;
  try {
    return new URL(candidate.replaceAll("&amp;", "&"), pageUrl).toString();
  } catch {
    return null;
  }
};

/** Extract all likely trial detail URLs from a ChiCTR search response. */
export const extractDetailUrls = (html, pageUrl, trialId) => {
  const $ = cheerio.load(html);
  const ranked = [];

  $("a, [onclick]").each((_, element) => {
    const node = $(element);
    const source = `${node.attr("href") || ""} ${node.attr("onclick") || ""}`;
    const matches = source.match(/(?:https?:\/\/[^'"\s]+)?\/?showproj(?:EN)?\.html\?proj=\d+/gi) || [];

    for (const match of matches) {
      const url = absoluteUrl(match, pageUrl);
      if (!url) continue;
      const surroundingText = node.closest("tr").text() || node.parent().text();
      ranked.push({ url, exact: surroundingText.includes(trialId) });
    }
  });

  // Also cover links embedded in inline scripts rather than element attributes.
  const inlineMatches =
    html.match(/(?:https?:\/\/[^'"\s]+)?\/?showproj(?:EN)?\.html\?proj=\d+/gi) || [];
  for (const match of inlineMatches) {
    const url = absoluteUrl(match, pageUrl);
    if (url) ranked.push({ url, exact: false });
  }

  return [
    ...new Set(
      ranked
        .sort((left, right) => Number(right.exact) - Number(left.exact))
        .map(({ url }) => url)
    ),
  ];
};

/** Extract the XML download URL from a ChiCTR trial detail page. */
export const extractXmlUrl = (html, pageUrl) => {
  const $ = cheerio.load(html);
  const attributes = ["href", "onclick", "data-href", "data-url", "action"];
  const candidates = [];

  $("a, button, form, [onclick], [data-href], [data-url]").each((_, element) => {
    const node = $(element);
    const text = node.text().replace(/\s+/g, " ").trim();
    for (const attribute of attributes) {
      const value = node.attr(attribute);
      if (!value) continue;
      if (/xml/i.test(text) || /xml/i.test(value)) candidates.push(value);
    }
  });

  for (const candidate of candidates) {
    const embeddedUrl = candidate.match(
      /(?:https?:\/\/[^'"\s)]+|\/?[^'"\s()]*xml[^'"\s()]*)/i
    )?.[0];
    const url = absoluteUrl(embeddedUrl || candidate, pageUrl);
    if (url) return url;
  }

  // Final fallback for a URL emitted inside an inline script.
  const inlineUrl = html.match(
    /(?:https?:\/\/[^'"\s<]+|\/?[^'"\s<]*xml[^'"\s<]*)/i
  )?.[0];
  return absoluteUrl(inlineUrl, pageUrl);
};

const looksLikeXml = (body, contentType) => {
  const trimmed = body.replace(/^\uFEFF/, "").trimStart();
  return (
    /(?:application|text)\/xml|\+xml/i.test(contentType) ||
    /^<\?xml\s/i.test(trimmed)
  );
};

const splitValues = (value, pattern = /[;,\n]+/) =>
  String(value || "")
    .split(pattern)
    .map((item) => item.trim())
    .filter(Boolean);

const unique = (values) => [...new Set(values.filter(Boolean))];

const parseEnrollmentCount = (targetSize) => {
  const counts = String(targetSize || "").match(/\d+/g)?.map(Number) || [];
  return counts.length > 0 ? counts.reduce((sum, count) => sum + count, 0) : null;
};

const parseInterventionGroups = (interventionText) =>
  splitValues(interventionText, /[;\n]+/).map((item, index) => {
    const separator = item.indexOf(":");
    if (separator < 0) {
      return { label: `Arm ${index + 1}`, description: item };
    }
    return {
      label: item.slice(0, separator).trim() || `Arm ${index + 1}`,
      description: item.slice(separator + 1).trim(),
    };
  });

const buildOutcomes = (value) =>
  splitValues(value, /[;\n]+/).map((measure) => ({ measure, timeFrame: "" }));

const browserExecutableCandidates = () => {
  if (process.env.CHCTR_BROWSER_PATH) {
    return [process.env.CHCTR_BROWSER_PATH];
  }
  if (process.platform === "darwin") {
    return [
      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
      "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ];
  }
  if (process.platform === "win32") {
    return [
      `${process.env.PROGRAMFILES || "C:\\Program Files"}\\Google\\Chrome\\Application\\chrome.exe`,
      `${process.env["PROGRAMFILES(X86)"] || "C:\\Program Files (x86)"}\\Google\\Chrome\\Application\\chrome.exe`,
    ];
  }
  return [
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
  ];
};

const findBrowserExecutable = () =>
  browserExecutableCandidates().find((candidate) => fsSync.existsSync(candidate));

const cookieHeaderToBrowserCookies = (cookieHeader) =>
  String(cookieHeader || "")
    .split(";")
    .map((part) => part.trim())
    .filter((part) => part && part.includes("="))
    .map((part) => {
      const separator = part.indexOf("=");
      return {
        name: part.slice(0, separator).trim(),
        value: part.slice(separator + 1).trim(),
        domain: ".chictr.org.cn",
        path: "/",
      };
    });

const waitForBrowserPage = async (page, url, { referer, timeoutMs }) => {
  const response = await page.goto(url, {
    referer,
    waitUntil: "domcontentloaded",
    timeout: timeoutMs,
  });
  try {
    await page.waitForFunction(
      () =>
        !/访问被阻断|potential threats to the server|CF_APP_WAF|verifying your browser|aliyunwaf_|acw_sc__v2/i.test(
          document.documentElement?.outerHTML || ""
        ),
      undefined,
      { timeout: BROWSER_CHALLENGE_TIMEOUT_MS }
    );
  } catch {
    const body = await page.content();
    if (isWafResponse(response?.status() || 200, body)) {
      throw new WafChallengeError(response?.status() || 200, page.url() || url, body);
    }
    throw new Error(`Timed out while loading ChiCTR page: ${url}`);
  }
  const body = await page.content();
  if (isWafResponse(response?.status() || 200, body)) {
    throw new WafChallengeError(response?.status() || 200, page.url() || url, body);
  }
  return {
    body,
    contentType: response?.headers()["content-type"] || "",
    url: page.url() || url,
  };
};

const fetchRegistrationInBrowser = async (
  trialId,
  { baseUrl, cookie, userAgent, timeoutMs }
) => {
  const executablePath = findBrowserExecutable();
  if (!executablePath) {
    throw new Error(
      "ChiCTR requires a browser WAF challenge, but no Chrome/Chromium executable " +
        "was found. Set CHCTR_BROWSER_PATH to a browser executable."
    );
  }

  let playwright;
  try {
    playwright = await import("playwright-core");
  } catch (error) {
    throw new Error(
      "ChiCTR requires browser fallback, but playwright-core is unavailable. " +
        "Run npm install in the tool directory.",
      { cause: error }
    );
  }

  const browser = await playwright.chromium.launch({
    executablePath,
    headless: true,
  });
  try {
    const normalizedTrialId = String(trialId || "").trim();
    const newPage = async () => {
      const context = await browser.newContext({ userAgent });
      if (cookie) {
        await context.addCookies(cookieHeaderToBrowserCookies(cookie));
      }
      return { context, page: await context.newPage() };
    };

    const searchSession = await newPage();
    let search;
    try {
      search = await waitForBrowserPage(
        searchSession.page,
        buildSearchUrl(normalizedTrialId, baseUrl).toString(),
        {
          timeoutMs,
        }
      );
      await searchSession.page.waitForFunction(
        () =>
          /showproj(?:EN)?\.html\?proj=\d+/i.test(
            document.documentElement?.outerHTML || ""
          ),
        undefined,
        { timeout: BROWSER_CHALLENGE_TIMEOUT_MS }
      );
      search.body = await searchSession.page.content();
    } finally {
      await searchSession.context.close();
    }

    const detailUrls = extractDetailUrls(search.body, search.url, normalizedTrialId);
    if (detailUrls.length === 0) {
      throw new Error(`No ChiCTR registration found for ${normalizedTrialId}`);
    }

    let detail = null;
    for (const detailUrl of detailUrls) {
      const detailSession = await newPage();
      try {
        const candidate = await waitForBrowserPage(detailSession.page, detailUrl, {
          timeoutMs,
        });
        await detailSession.page.waitForFunction(
          (expectedTrialId) =>
            (document.documentElement?.innerText || "")
              .toLowerCase()
              .includes(expectedTrialId.toLowerCase()),
          normalizedTrialId,
          { timeout: BROWSER_CHALLENGE_TIMEOUT_MS }
        );
        candidate.body = await detailSession.page.content();
        if (candidate.body.toLowerCase().includes(normalizedTrialId.toLowerCase())) {
          detail = candidate;
          break;
        }
      } finally {
        await detailSession.context.close();
      }
    }
    if (!detail) {
      throw new Error(
        `ChiCTR search results did not contain a detail page for ${normalizedTrialId}`
      );
    }
    log(`Loaded ChiCTR detail page for ${normalizedTrialId}`);
    return detail.body;
  } finally {
    await browser.close();
  }
};

/**
 * Parse raw ChiCTR XML into the project's common registration object.
 * ChiCTR-specific information that is useful but absent from the current
 * common convention is retained in additional top-level fields.
 */
const parseXmlRegistration = (rawXml, expectedTrialId = null) => {
  if (!rawXml || typeof rawXml !== "string") {
    throw new Error("Cannot parse empty ChiCTR registration XML");
  }

  const $ = cheerio.load(rawXml, { xmlMode: true });
  const trial = $("trials > trial").first();
  if (trial.length === 0) {
    throw new Error("Invalid ChiCTR XML: missing trials > trial element");
  }

  const text = (selector, root = trial) => root.find(selector).first().text().trim();
  const texts = (selector, root = trial) =>
    root
      .find(selector)
      .map((_, element) => $(element).text().trim())
      .get()
      .filter(Boolean);

  const trialId = text("main > trial_id");
  if (!trialId) {
    throw new Error("Invalid ChiCTR XML: missing trial_id");
  }
  if (expectedTrialId && trialId.toLowerCase() !== expectedTrialId.toLowerCase()) {
    throw new Error(
      `ChiCTR XML registration number mismatch: expected ${expectedTrialId}, got ${trialId}`
    );
  }

  const contacts = trial
    .find("contacts > contact")
    .map((_, element) => {
      const contact = $(element);
      const contactText = (selector) => text(selector, contact);
      const name = [
        contactText("firstname"),
        contactText("middlename"),
        contactText("lastname"),
      ]
        .filter(Boolean)
        .join(" ");
      return {
        type: contactText("type") || null,
        name: name || null,
        firstName: contactText("firstname") || null,
        middleName: contactText("middlename") || null,
        lastName: contactText("lastname") || null,
        address: contactText("address") || null,
        city: contactText("city") || null,
        country: contactText("country1") || null,
        postalCode: contactText("zip") || null,
        telephone: contactText("telephone") || null,
        email: contactText("email") || null,
        affiliation: contactText("affiliation") || null,
      };
    })
    .get();

  const scientificContact =
    contacts.find((contact) => contact.type?.toLowerCase() === "scientific") ||
    contacts[0] ||
    null;
  const principalInvestigators = unique(contacts.map((contact) => contact.name));

  const country = text("countries > country2") || null;
  const primarySponsor = text("main > primary_sponsor") || null;
  const secondarySponsors = texts("secondary_sponsor > sponsor_name");
  const conditionText = text("main > hc_freetext");
  const interventionText = text("main > i_freetext");
  const interventionGroups = parseInterventionGroups(interventionText);
  const typeEnrollment = text("main > type_enrolment") || null;
  const targetSize = text("main > target_size");
  const enrollmentCount = parseEnrollmentCount(targetSize);
  const inclusionCriteria = text("criteria > inclusion_criteria");
  const exclusionCriteria = text("criteria > exclusion_criteria");

  const eligibilityCriteria = [
    inclusionCriteria ? `Inclusion Criteria:\n${inclusionCriteria}` : null,
    exclusionCriteria ? `Exclusion Criteria:\n${exclusionCriteria}` : null,
  ]
    .filter(Boolean)
    .join("\n\n");

  const results = {
    actualEnrollment: text("main > results_actual_enrolment") || null,
    completionDate: text("main > results_date_completed") || null,
    url: text("main > results_url_link") || null,
    summary: text("main > results_summary") || null,
    datePosted: text("main > results_date_posted") || null,
    firstPublicationDate:
      text("main > results_date_first_publication") || null,
    baselineCharacteristics: text("main > results_baseline_char") || null,
    participantFlow: text("main > results_participant_flow") || null,
    adverseEvents: text("main > results_adverse_events") || null,
    outcomeMeasures: text("main > results_outcome_measures") || null,
    protocolUrl: text("main > results_url_protocol") || null,
    ipdPlan: text("main > results_IPD_plan") || null,
    ipdDescription: text("main > results_IPD_description") || null,
  };
  const hasResults = Object.entries(results).some(
    ([key, value]) => !["ipdPlan", "ipdDescription"].includes(key) && Boolean(value)
  );

  const ethicsReviews = trial
    .find("ethics_reviews > ethics_review")
    .map((_, element) => {
      const review = $(element);
      const reviewText = (selector) => text(selector, review);
      return {
        status: reviewText("status") || null,
        approvalDate: reviewText("approval_date") || null,
        contactName: reviewText("contact_name") || null,
        contactAddress: reviewText("contact_address") || null,
        contactPhone: reviewText("contact_phone") || null,
        contactEmail: reviewText("contact_email") || null,
      };
    })
    .get();

  const secondaryIds = trial
    .find("secondary_ids > secondary_id")
    .map((_, element) => {
      const secondaryId = $(element);
      return {
        id: text("sec_id", secondaryId) || null,
        issuingAuthority: text("issuing_authority", secondaryId) || null,
      };
    })
    .get()
    .filter((item) => item.id || item.issuingAuthority);

  const healthConditionKeywords = texts(
    "health_condition_keyword > hc_keyword"
  ).flatMap((value) => splitValues(value));
  const interventionKeywords = texts(
    "intervention_keyword > i_keyword"
  ).flatMap((value) => splitValues(value));

  return {
    // Common registration fields used by CTGov/EUCTR/DRKS flows.
    trialId,
    registryType: REGISTRY_TYPES.CHCTR,
    hasResults,
    briefTitle: text("main > public_title") || null,
    officialTitle: text("main > scientific_title") || null,
    organization: {
      fullName: primarySponsor || "Unknown Sponsor",
      country,
    },
    studyType: text("main > study_type") || null,
    enrollmentInfo: enrollmentCount
      ? { count: enrollmentCount, type: typeEnrollment || "Anticipated" }
      : null,
    briefSummary: "",
    detailedDescription: "",
    overallStatus: text("main > recruitment_status") || "Unknown",
    startDate: text("main > date_enrolment") || null,
    completionDate: results.completionDate,
    investigatorFullName: scientificContact?.name || null,
    investigatorType: null,
    leadSponsorName: primarySponsor,
    collaboratorNames: secondarySponsors,
    references: [],
    interventions: interventionGroups.map((group) => ({
      type: "Other",
      name: group.description,
      description: group.description,
      armLabels: [group.label],
    })),
    arms: interventionGroups.map((group) => ({
      label: group.label,
      description: group.description,
      interventionNames: group.description ? [group.description] : [],
    })),
    conditions: splitValues(conditionText),
    keywords: unique([...healthConditionKeywords, ...interventionKeywords]),
    eligibilityCriteria: eligibilityCriteria || null,
    healthyVolunteers: null,
    minimumAge: text("criteria > agemin") || null,
    maximumAge: text("criteria > agemax") || null,
    sex: text("criteria > gender") || null,
    primaryOutcomes: buildOutcomes(text("primary_outcome > prim_outcome")),
    secondaryOutcomes: buildOutcomes(
      text("secondary_outcome > sec_outcome")
    ),
    principalInvestigators,

    // Useful ChiCTR fields not present in the original CTGov convention.
    registryUrl: text("main > url") || null,
    registrationDate: text("main > date_registration") || null,
    utrn: text("main > utrn") || null,
    acronym: text("main > acronym") || null,
    scientificAcronym: text("main > scientific_acronym") || null,
    phase: text("main > phase") || null,
    design: {
      description: text("main > study_design") || null,
    },
    contacts,
    fundingSources: texts("source_support > source_name"),
    ethicsReviews,
    secondaryIds,
    results,
    registrySpecific: {
      registerName: text("main > reg_name") || null,
      targetSize: targetSize || null,
      enrollmentType: typeEnrollment,
      healthConditionCodes: texts("health_condition_code > hc_code"),
      interventionCodes: texts("intervention_code > i_code").flatMap((value) =>
        splitValues(value)
      ),
    },
  };
};

const cleanHtmlText = (value) =>
  String(value || "")
    .replace(/\u00a0/g, " ")
    .replace(/\s+/g, " ")
    .trim();

const normalizeHtmlLabel = (value) =>
  cleanHtmlText(value)
    .toLowerCase()
    .replace(/[：:”“"'’()\s]/g, "");

const htmlRows = ($) => {
  const rows = [];
  $("tr").each((_, row) => {
    const cells = $(row)
      .children("td")
      .map((__, cell) => {
        const clone = $(cell).clone();
        clone.children("table").remove();
        return cleanHtmlText(clone.text());
      })
      .get();
    if (cells.length > 0) rows.push(cells);
  });
  return rows;
};

const htmlField = (rows, ...labels) => {
  const normalizedLabels = labels.map(normalizeHtmlLabel);
  for (const cells of rows) {
    for (let index = 0; index < cells.length - 1; index += 1) {
      const label = normalizeHtmlLabel(cells[index]);
      if (normalizedLabels.some((candidate) => label.includes(candidate))) {
        return cleanHtmlText(cells[index + 1]) || null;
      }
    }
  }
  return null;
};

const htmlDate = (value, position = 0) =>
  cleanHtmlText(value).match(/\d{4}-\d{2}-\d{2}/g)?.[position] || null;

const htmlOutcomes = (rows) => {
  const outcomes = [];
  for (const cells of rows) {
    if (
      normalizeHtmlLabel(cells[0]) !== "outcome" ||
      normalizeHtmlLabel(cells[2]) !== "type"
    ) {
      continue;
    }
    const measure = cleanHtmlText(cells[1]);
    if (!measure) continue;
    const type = cleanHtmlText(cells[3]);
    outcomes.push({
      measure,
      timeFrame: "",
      role: /secondary/i.test(type) ? "SECONDARY" : "PRIMARY",
    });
  }
  return outcomes;
};

const htmlInterventionGroups = (rows) => {
  const groups = [];
  let current = null;
  for (const cells of rows) {
    const first = normalizeHtmlLabel(cells[0]);
    if (first === "group") {
      current = {
        label: cleanHtmlText(cells[1]) || `Arm ${groups.length + 1}`,
        description: "",
      };
      groups.push(current);
    } else if (first === "intervention" && current) {
      current.description = cleanHtmlText(cells[1]);
    }
  }
  return groups;
};

/** Parse the public ChiCTR detail HTML when its XML download is WAF-blocked. */
export const parseHtmlRegistration = (rawHtml, expectedTrialId = null) => {
  if (!rawHtml || typeof rawHtml !== "string") {
    throw new Error("Cannot parse empty ChiCTR registration HTML");
  }
  const $ = cheerio.load(rawHtml);
  const rows = htmlRows($);
  const trialId = htmlField(rows, "Registration number");
  if (!trialId) {
    throw new Error("Invalid ChiCTR HTML: missing registration number");
  }
  if (expectedTrialId && trialId.toLowerCase() !== expectedTrialId.toLowerCase()) {
    throw new Error(
      `ChiCTR HTML registration number mismatch: expected ${expectedTrialId}, got ${trialId}`
    );
  }

  const publicTitle = htmlField(rows, "Public title");
  const scientificTitle = htmlField(rows, "Scientific title");
  const primarySponsor = htmlField(rows, "Primary sponsor");
  const country = htmlField(rows, "Country");
  const studyExecuteTime = htmlField(rows, "Study execute time");
  const recruitingTime = htmlField(rows, "Recruiting time");
  const inclusionCriteria = htmlField(rows, "Inclusion criteria");
  const exclusionCriteria = htmlField(rows, "Exclusion criteria");
  const interventionGroups = htmlInterventionGroups(rows);
  const studyLeader = htmlField(rows, "Study leader");
  const leaderAffiliation = htmlField(rows, "Affiliation of the Leader");
  const funding = htmlField(rows, "Source(s) of funding");
  const uploadedResultLink = $("a[href*='DownloadTest']")
    .map((_, element) => $(element).attr("href") || "")
    .get()
    .find((href) => /[?&]path=.+/i.test(href));

  const eligibilityCriteria = [
    inclusionCriteria ? `Inclusion Criteria:\n${inclusionCriteria}` : null,
    exclusionCriteria ? `Exclusion Criteria:\n${exclusionCriteria}` : null,
  ]
    .filter(Boolean)
    .join("\n\n");

  const enrollmentCount = Number(
    htmlField(rows, "Sample size", "样本量")?.match(/\d+/)?.[0] || 0
  );
  const overallStatus =
    htmlField(rows, "Recruiting status")?.split("/").at(-1)?.trim() || null;

  return {
    trialId,
    registryType: REGISTRY_TYPES.CHCTR,
    hasResults: Boolean(uploadedResultLink),
    briefTitle: publicTitle || scientificTitle,
    officialTitle: scientificTitle || publicTitle,
    organization: {
      fullName: primarySponsor || "Unknown Sponsor",
      country,
    },
    studyType: htmlField(rows, "Study type"),
    enrollmentInfo: enrollmentCount
      ? { count: enrollmentCount, type: "Anticipated" }
      : null,
    briefSummary: htmlField(rows, "Objectives of Study") || "",
    detailedDescription:
      htmlField(rows, "Description for medicine or protocol of treatment in detail") ||
      "",
    overallStatus,
    startDate: htmlDate(recruitingTime),
    completionDate: htmlDate(studyExecuteTime, 1),
    investigatorFullName: studyLeader,
    investigatorType: "Study leader",
    leadSponsorName: primarySponsor,
    collaboratorNames: [],
    references: [],
    interventions: interventionGroups.map((group) => ({
      type: "Other",
      name: group.description,
      description: group.description,
      armLabels: [group.label],
    })),
    arms: interventionGroups.map((group) => ({
      label: group.label,
      description: group.description,
      interventionNames: group.description ? [group.description] : [],
    })),
    conditions: splitValues(htmlField(rows, "Target disease")),
    keywords: [],
    eligibilityCriteria: eligibilityCriteria || null,
    healthyVolunteers: null,
    minimumAge: htmlField(rows, "Min age"),
    maximumAge: htmlField(rows, "Max age"),
    sex: htmlField(rows, "Gender"),
    primaryOutcomes: htmlOutcomes(rows)
      .filter((outcome) => outcome.role === "PRIMARY")
      .map(({ role: _, ...outcome }) => outcome),
    secondaryOutcomes: htmlOutcomes(rows)
      .filter((outcome) => outcome.role === "SECONDARY")
      .map(({ role: _, ...outcome }) => outcome),
    principalInvestigators: studyLeader ? [studyLeader] : [],
    registryUrl: null,
    registrationDate: htmlDate(htmlField(rows, "Date of Registration")),
    lastRefreshed: htmlDate(htmlField(rows, "Date of Last Refreshed on")),
    acronym: htmlField(rows, "English Acronym"),
    phase: htmlField(rows, "Study phase"),
    design: {
      description: htmlField(rows, "Study design"),
    },
    contacts: studyLeader
      ? [
          {
            type: "Scientific",
            name: studyLeader,
            affiliation: leaderAffiliation,
          },
        ]
      : [],
    fundingSources: funding ? [funding] : [],
    ethicsReviews: [
      {
        status: htmlField(rows, "Approved by ethic committee"),
        approvalDate: htmlDate(
          htmlField(rows, "Date of approved by ethic committee")
        ),
        name: htmlField(rows, "Name of the ethic committee"),
      },
    ].filter((review) => review.status || review.approvalDate || review.name),
    secondaryIds: [],
    results: {
      url: uploadedResultLink
        ? new URL(uploadedResultLink, CHCTR_BASE_URL).toString()
        : null,
    },
    registrySpecific: {
      registrationStatus: htmlField(rows, "Registration Status"),
      publicResultsAccess: htmlField(
        rows,
        "Calculated Results after the Study Completed public access"
      ),
      ipdSharing: htmlField(
        rows,
        "The way of sharing IPD"
      ),
    },
  };
};

/** Parse either the ChiCTR XML export or its public detail HTML. */
export const parseRegistration = (raw, expectedTrialId = null) => {
  const trimmed = String(raw || "").replace(/^\uFEFF/, "").trimStart();
  if (!trimmed) throw new Error("Cannot parse empty ChiCTR registration");
  if (/^<!doctype\s+html|^<html\b/i.test(trimmed)) {
    return parseHtmlRegistration(trimmed, expectedTrialId);
  }
  return parseXmlRegistration(trimmed, expectedTrialId);
};

/**
 * Fetch and return the ChiCTR XML export or public detail HTML as a string.
 *
 * Optional dependencies are injectable so the HTML discovery flow can be
 * tested without contacting the live registry.
 */
export const fetchRegistration = async (
  trialId,
  {
    fetchImpl = globalThis.fetch,
    baseUrl = CHCTR_BASE_URL,
    timeoutMs = DEFAULT_TIMEOUT_MS,
    cookie = process.env.CHCTR_COOKIE || "",
    userAgent =
      process.env.CHCTR_USER_AGENT || BROWSER_HEADERS["User-Agent"],
    browserFallback = true,
    browserFetchRegistration = null,
  } = {}
) => {
  if (typeof fetchImpl !== "function") {
    throw new Error("A Fetch API implementation is required");
  }

  const normalizedTrialId = String(trialId || "").trim();
  try {
    const searchUrl = buildSearchUrl(normalizedTrialId, baseUrl);
    const cookieJar = new CookieJar(cookie);

    // Establish a session first when the caller did not supply a browser
    // session. Do not refresh acw_tc when a matching browser cookie was passed.
    if (!cookie) {
      await requestText(new URL("/", baseUrl), {
        accept: "text/html,application/xhtml+xml",
        cookieJar,
        fetchImpl,
        userAgent,
        timeoutMs,
      });
    }

    log(`Searching ChiCTR for ${normalizedTrialId}`);
    const search = await requestText(searchUrl, {
      accept: "text/html,application/xhtml+xml",
      referer: new URL("/searchproj.html", baseUrl).toString(),
      cookieJar,
      fetchImpl,
      userAgent,
      timeoutMs,
    });

    const detailUrls = extractDetailUrls(search.body, search.url, normalizedTrialId);
    if (detailUrls.length === 0) {
      throw new Error(`No ChiCTR registration found for ${normalizedTrialId}`);
    }

    let detail = null;
    for (const detailUrl of detailUrls) {
      const candidate = await requestText(detailUrl, {
        accept: "text/html,application/xhtml+xml",
        referer: search.url,
        cookieJar,
        fetchImpl,
        userAgent,
        timeoutMs,
      });
      if (candidate.body.toLowerCase().includes(normalizedTrialId.toLowerCase())) {
        detail = candidate;
        break;
      }
    }

    if (!detail) {
      throw new Error(
        `ChiCTR search results did not contain a detail page for ${normalizedTrialId}`
      );
    }

    const xmlUrl = extractXmlUrl(detail.body, detail.url);
    if (!xmlUrl) {
      throw new Error(`No XML download link found for ${normalizedTrialId}`);
    }

    log(`Downloading ChiCTR XML for ${normalizedTrialId} from ${xmlUrl}`);
    const xml = await requestText(xmlUrl, {
      accept: "application/xml,text/xml;q=0.9,*/*;q=0.8",
      referer: detail.url,
      cookieJar,
      fetchImpl,
      userAgent,
      timeoutMs,
    });

    if (!looksLikeXml(xml.body, xml.contentType)) {
      throw new Error(
        `ChiCTR XML download returned non-XML content for ${normalizedTrialId}`
      );
    }

    return xml.body;
  } catch (error) {
    if (!browserFallback || !(error instanceof WafChallengeError)) {
      throw error;
    }
    log("ChiCTR WAF challenge detected; retrying in a browser context");
    if (browserFetchRegistration) {
      return browserFetchRegistration(normalizedTrialId, {
        baseUrl,
        cookie,
        userAgent,
        timeoutMs,
      });
    }
    return fetchRegistrationInBrowser(normalizedTrialId, {
      baseUrl,
      cookie,
      userAgent,
      timeoutMs,
    });
  }
};

/** Fetch and parse a registration from the ChiCTR primary registry. */
export const discoverRegistration = async (trialId, options = {}) => {
  const raw = await fetchRegistration(trialId, options);
  return parseRegistration(raw, trialId);
};

/** Download the raw XML to disk and return its absolute path. */
export const downloadRegistrationXml = async (
  trialId,
  outputPath = path.join("out", "chctr", `${trialId}.xml`),
  options = {}
) => {
  const xml = await fetchRegistration(trialId, options);
  if (!looksLikeXml(xml, "")) {
    throw new Error(
      "ChiCTR XML download remains unavailable; the primary detail HTML was fetched successfully"
    );
  }
  const absoluteOutputPath = path.resolve(outputPath);
  await fs.mkdir(path.dirname(absoluteOutputPath), { recursive: true });
  await fs.writeFile(absoluteOutputPath, xml, "utf8");
  return absoluteOutputPath;
};

const isDirectExecution =
  process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isDirectExecution) {
  const [, , trialId, outputPath] = process.argv;
  if (!trialId) {
    console.error(
      "Usage: node src/registry/chctr.js <ChiCTR registration number> [output.xml]"
    );
    process.exitCode = 1;
  } else {
    downloadRegistrationXml(trialId, outputPath).then(
      (savedPath) => console.log(`Saved ChiCTR XML to ${savedPath}`),
      (error) => {
        console.error(safeError(error));
        process.exitCode = 1;
      }
    );
  }
}
