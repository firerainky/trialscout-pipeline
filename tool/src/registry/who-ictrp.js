import { safeError } from "../utils/safe-error.js";
/**
 * Read clinical-trial registrations from the WHO ICTRP Search Portal.
 *
 * WHO ICTRP is an aggregator rather than a primary registry. This module
 * therefore keeps the source registry name alongside the common registration
 * shape used by the rest of TrialScout.
 *
 * The public portal supports single-record detail pages and manual XML/CSV
 * exports. For bulk work, prefer parsing a downloaded snapshot instead of
 * repeatedly requesting the portal.
 */

import * as cheerio from "cheerio";
import fs from "fs/promises";
import path from "path";
import { fileURLToPath } from "url";
import { log } from "../utils/utils.js";

const WHO_ICTRP_BASE_URL = "https://trialsearch.who.int";
const DEFAULT_TIMEOUT_MS = 30_000;
const WHO_ICTRP_SOURCE = "who-ictrp";

const REQUEST_HEADERS = {
  Accept: "text/html,application/xhtml+xml",
  "Accept-Language": "en-US,en;q=0.9",
  "User-Agent":
    "TrialScout/1.0 (+https://trialsearch.who.int/; research use)",
};

const clean = (value) => {
  const normalized = String(value ?? "")
    .replace(/\u00a0/g, " ")
    // Some legacy ICTRP records contain punctuation that was decoded twice.
    .replace(/([A-Za-z])â\?\?([A-Za-z])/g, "$1’$2")
    .replace(/\s*â\?\?\s*/g, " – ")
    .replace(/â€™/g, "’")
    .replace(/â€“/g, "–")
    .replace(/â€”/g, "—")
    .replace(/\s+/g, " ")
    .trim();
  return normalized || null;
};

const unique = (values) => [...new Set(values.map(clean).filter(Boolean))];

const splitValues = (value) =>
  unique(
    String(value || "")
      .split(/[;\n]+/)
      .map((item) => item.replace(/^[,\s]+|[,\s]+$/g, ""))
  );

const normalizeFieldName = (value) =>
  String(value || "")
    .toLowerCase()
    .replace(/[^a-z0-9]/g, "");

const parseEnrollmentCount = (targetSize) => {
  const value = String(targetSize || "");
  if (!value) return null;

  const groups = value
    .split(/[;\n]+/)
    .map((part) => part.match(/:\s*(\d[\d,]*)\b/)?.[1])
    .filter(Boolean)
    .map((count) => Number(count.replaceAll(",", "")));
  if (groups.length > 1 && groups.every(Number.isFinite)) {
    return groups.reduce((sum, count) => sum + count, 0);
  }

  const first = value.match(/\d[\d,]*/)?.[0];
  return first ? Number(first.replaceAll(",", "")) : null;
};

const parseInterventionGroups = (interventionText) =>
  splitValues(interventionText).map((item, index) => {
    const separator = item.indexOf(":");
    if (separator < 0) {
      return { label: `Arm ${index + 1}`, description: item };
    }
    return {
      label: clean(item.slice(0, separator)) || `Arm ${index + 1}`,
      description: clean(item.slice(separator + 1)) || item,
    };
  });

const buildOutcome = (measure, timeFrame = null) => ({
  measure: clean(measure),
  timeFrame: clean(timeFrame) || "",
});

const containsTrialId = (values, trialId) =>
  values.some(
    (value) => clean(value)?.toLowerCase() === clean(trialId)?.toLowerCase()
  );

export const isValidTrialId = (trialId) =>
  /^[A-Za-z0-9][A-Za-z0-9._\/-]{2,127}$/.test(
    String(trialId || "").trim()
  );

export const buildTrialUrl = (
  trialId,
  baseUrl = WHO_ICTRP_BASE_URL
) => {
  const normalizedTrialId = String(trialId || "").trim();
  if (!isValidTrialId(normalizedTrialId)) {
    throw new Error(`Invalid clinical trial registration number: ${trialId}`);
  }

  const url = new URL("/Trial2.aspx", baseUrl);
  url.searchParams.set("TrialID", normalizedTrialId);
  return url;
};

const buildCommonRegistration = (data, expectedTrialId = null) => {
  const trialId = clean(data.trialId);
  if (!trialId) {
    throw new Error("Invalid WHO ICTRP record: missing Main ID");
  }

  const secondaryIds = unique(data.secondaryIds || []);
  if (
    expectedTrialId &&
    !containsTrialId([trialId, ...secondaryIds], expectedTrialId)
  ) {
    throw new Error(
      `WHO ICTRP registration number mismatch: expected ${expectedTrialId}, got ${trialId}`
    );
  }

  const interventionGroups = parseInterventionGroups(data.interventionText);
  const enrollmentCount = parseEnrollmentCount(data.targetSize);
  const results = {
    available: /^(yes|true|1)$/i.test(clean(data.results?.available) || ""),
    url: clean(data.results?.url),
    protocolUrl: clean(data.results?.protocolUrl),
    datePosted: clean(data.results?.datePosted),
    completionDate: clean(data.results?.completionDate),
    firstPublicationDate: clean(data.results?.firstPublicationDate),
    summary: clean(data.results?.summary),
    baselineCharacteristics: clean(data.results?.baselineCharacteristics),
    adverseEvents: clean(data.results?.adverseEvents),
    outcomeMeasures: clean(data.results?.outcomeMeasures),
    ipdPlan: clean(data.results?.ipdPlan),
    ipdDescription: clean(data.results?.ipdDescription),
  };
  const hasResults =
    results.available ||
    Boolean(
      results.url ||
        results.datePosted ||
        results.firstPublicationDate ||
        results.summary ||
        results.baselineCharacteristics ||
        results.adverseEvents ||
        results.outcomeMeasures
    );

  const conditions = unique(
    (data.conditions || [])
      .flatMap((value) => splitValues(value))
      .map((value) =>
        value.replace(/^Health Condition \d+:\s*(?:null)?\s*-?\s*/i, "")
      )
  );
  const primaryOutcomes = (data.primaryOutcomes || [])
    .map((outcome) => buildOutcome(outcome.measure, outcome.timeFrame))
    .filter((outcome) => outcome.measure);
  const secondaryOutcomes = (data.secondaryOutcomes || [])
    .map((outcome) => buildOutcome(outcome.measure, outcome.timeFrame))
    .filter((outcome) => outcome.measure);

  const briefSummary = [
    conditions.length ? `Conditions: ${conditions.join("; ")}` : null,
    data.interventionText
      ? `Interventions: ${clean(data.interventionText)}`
      : null,
  ]
    .filter(Boolean)
    .join("\n");
  const detailedDescription = [
    data.studyDesign ? `Study design: ${clean(data.studyDesign)}` : null,
    data.allocation ? `Allocation: ${clean(data.allocation)}` : null,
    data.assignment ? `Assignment: ${clean(data.assignment)}` : null,
    data.phase ? `Phase: ${clean(data.phase)}` : null,
    data.eligibilityCriteria
      ? `Eligibility criteria: ${clean(data.eligibilityCriteria)}`
      : null,
  ]
    .filter(Boolean)
    .join("\n");

  return {
    source: WHO_ICTRP_SOURCE,
    dataSource: "WHO ICTRP",
    trialId,
    nctId: trialId,
    registryType: WHO_ICTRP_SOURCE,
    registryName: clean(data.registerName),
    sourceRegistry: clean(data.registerName),
    sourceRegistryUrl: clean(data.registryUrl),
    lastRefreshed: clean(data.lastRefreshed),
    registrationDate: clean(data.registrationDate),
    prospectiveRegistration: clean(data.prospectiveRegistration),
    hasResults,
    briefTitle: clean(data.publicTitle),
    officialTitle: clean(data.scientificTitle) || clean(data.publicTitle),
    acronym: clean(data.acronym),
    organization: {
      fullName: clean(data.primarySponsor) || "Unknown Sponsor",
      country: clean(data.countries?.[0]),
    },
    leadSponsorName: clean(data.primarySponsor),
    collaboratorNames: unique(data.secondarySponsors || []),
    studyType: clean(data.studyType),
    enrollmentInfo: enrollmentCount
      ? { count: enrollmentCount, type: "Anticipated" }
      : null,
    briefSummary,
    detailedDescription,
    overallStatus: clean(data.recruitmentStatus) || "Unknown",
    startDate: clean(data.startDate),
    completionDate: results.completionDate,
    investigatorFullName: clean(data.investigatorName),
    investigatorType: data.investigatorName ? "Scientific contact" : null,
    references: [],
    linkedPubmedIds: [],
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
    conditions,
    keywords: [],
    eligibilityCriteria: clean(data.eligibilityCriteria),
    healthyVolunteers: null,
    minimumAge: clean(data.minimumAge),
    maximumAge: clean(data.maximumAge),
    sex: clean(data.sex),
    primaryOutcomes,
    secondaryOutcomes,
    principalInvestigators: unique([data.investigatorName]),
    countries: unique(data.countries || []),
    fundingSources: unique(data.fundingSources || []),
    secondaryIds: secondaryIds.map((id) => ({
      id,
      issuingAuthority: null,
    })),
    phase: clean(data.phase),
    design: {
      description: clean(data.studyDesign),
      allocation: clean(data.allocation),
      assignment: clean(data.assignment),
    },
    ethicsReviews: (data.ethicsReviews || []).map((review) => ({
      status: clean(review.status),
      approvalDate: clean(review.approvalDate),
    })),
    results,
    registrySpecific: {
      targetSize: clean(data.targetSize),
      prospectiveRegistration: clean(data.prospectiveRegistration),
    },
  };
};

const parseOutcomeTable = ($, tableSelector, measureSuffix, timeSuffix) => {
  const outcomes = [];
  $(`${tableSelector} tr`).each((_, row) => {
    const measure = clean($(row).find(`[id$="${measureSuffix}"]`).text());
    const timeFrame = clean($(row).find(`[id$="${timeSuffix}"]`).text());
    if (measure) outcomes.push({ measure, timeFrame });
  });
  return outcomes;
};

/** Parse a WHO ICTRP single-record detail page into the common shape. */
export const parseHtmlRegistration = (rawHtml, expectedTrialId = null) => {
  if (!rawHtml || typeof rawHtml !== "string") {
    throw new Error("Cannot parse empty WHO ICTRP HTML");
  }

  const $ = cheerio.load(rawHtml);
  const textSuffix = (suffix, root = $.root()) =>
    clean(root.find(`[id$="${suffix}"]`).first().text());
  const textsSuffix = (suffix, root = $.root()) =>
    root
      .find(`[id$="${suffix}"]`)
      .map((_, element) => clean($(element).text()))
      .get()
      .filter(Boolean);
  const hrefSuffix = (suffix, root = $.root()) => {
    const element = root.find(`[id$="${suffix}"]`).first();
    return clean(element.attr("href") || element.text());
  };

  const contacts = [];
  $("#DataList4 > tbody > tr, #DataList4 > tr").each((_, row) => {
    const root = $(row);
    const type = textSuffix("_Label2000", root);
    const name = unique([
      textSuffix("_FirstnameLabel", root),
      textSuffix("_MiddlenameLabel", root),
      textSuffix("_LastnameLabel", root),
    ]).join(" ");
    const affiliation = textSuffix("_AffiliationLabel", root);
    if (type || name || affiliation) contacts.push({ type, name, affiliation });
  });
  const scientificContact =
    contacts.find((contact) => /scientific/i.test(contact.type || "")) ||
    contacts[0] ||
    null;

  const ethicsReviews = [];
  $("#DataList5 > tbody > tr, #DataList5 > tr").each((_, row) => {
    const root = $(row);
    const status = textSuffix("_Label2001", root);
    const approvalDate = textSuffix("_Label2002", root);
    if (status || approvalDate) ethicsReviews.push({ status, approvalDate });
  });

  const eligibilityCriteria = clean(
    [
      ...textsSuffix("_Inclusion_criteriaLabel", $("#DataList6")),
      ...textsSuffix("_Exclusion_criteriaLabel", $("#DataList6")),
    ].join("\n")
  );

  return buildCommonRegistration(
    {
      trialId: textSuffix("_TrialIDLabel", $("#DataList3")),
      registerName: textSuffix("_DescriptionLabel", $("#DataList3")),
      lastRefreshed: textSuffix("_Last_updatedLabel", $("#DataList3")),
      registrationDate: textSuffix(
        "_Date_registrationLabel",
        $("#DataList3")
      ),
      prospectiveRegistration: textSuffix("_Label1", $("#DataList3")),
      primarySponsor: textSuffix("_Primary_sponsorLabel", $("#DataList3")),
      publicTitle: textSuffix("_Public_titleLabel", $("#DataList3")),
      scientificTitle: textSuffix("_Scientific_titleLabel", $("#DataList3")),
      acronym: textSuffix("_AcronymLabel", $("#DataList3")),
      startDate: textSuffix("_Date_enrollementLabel", $("#DataList3")),
      targetSize: textSuffix("_Target_sizeLabel", $("#DataList3")),
      recruitmentStatus: textSuffix(
        "_Recruitment_statusLabel",
        $("#DataList3")
      ),
      registryUrl: hrefSuffix("_HyperLink12", $("#DataList3")),
      studyType: textSuffix("_Study_typeLabel", $("#DataList3")),
      studyDesign: textSuffix("_Study_designLabel", $("#DataList3")),
      allocation: textSuffix("_AllocationLabel", $("#DataList3")),
      assignment: textSuffix("_AssignementLabel", $("#DataList3")),
      phase: textSuffix("_PhaseLabel", $("#DataList3")),
      countries: textsSuffix("_Country_Label", $("#DataList2")),
      investigatorName: scientificContact?.name || null,
      eligibilityCriteria,
      minimumAge: textSuffix("_Label8", $("#DataList6")),
      maximumAge: textSuffix("_Label11", $("#DataList6")),
      sex: textSuffix("_Label12", $("#DataList6")),
      conditions: textsSuffix("_Condition_FreeTextLabel", $("#DataList8")),
      interventionText: clean($("#DataList10").find("td").last().text()),
      primaryOutcomes: parseOutcomeTable(
        $,
        "#DataList12",
        "_Outcome_NameLabel",
        "_Time_Frame1Label"
      ),
      secondaryOutcomes: parseOutcomeTable(
        $,
        "#DataList14",
        "_Outcome_NameLabel",
        "_Time_Frame2Label"
      ),
      secondaryIds: textsSuffix("_SecondaryIDLabel", $("#DataList16")),
      fundingSources: textsSuffix("_Source_NameLabel", $("#DataList18")),
      secondarySponsors: textsSuffix(
        "_Secondary_SponsorLabel",
        $("#DataList20")
      ),
      ethicsReviews,
      results: {
        available: textSuffix("_lblResultsYesNo", $("#DataListResults")),
        url: hrefSuffix("_HyperLink12", $("#DataListResults")),
        protocolUrl: hrefSuffix("_HyperLink1", $("#DataListResults")),
        datePosted: textSuffix(
          "_lblResultsDatePosted",
          $("#DataListResults")
        ),
        completionDate: textSuffix(
          "_lblResultDateCompleted",
          $("#DataListResults")
        ),
        firstPublicationDate: textSuffix("_Label2", $("#DataListResults")),
        summary: textSuffix("_Label3", $("#DataListResults")),
        baselineCharacteristics: textSuffix(
          "_Label5",
          $("#DataListResults")
        ),
        adverseEvents: textSuffix("_Label6", $("#DataListResults")),
        outcomeMeasures: textSuffix("_Label10", $("#DataListResults")),
        ipdPlan: textSuffix("_Label14", $("#DataListResults")),
        ipdDescription: textSuffix("_Label15", $("#DataListResults")),
      },
    },
    expectedTrialId
  );
};

const xmlValues = ($, root, names) => {
  const wanted = new Set(names.map(normalizeFieldName));
  return root
    .find("*")
    .addBack()
    .filter((_, element) => wanted.has(normalizeFieldName(element.tagName)))
    .map((_, element) => clean($(element).text()))
    .get()
    .filter(Boolean);
};

/**
 * Parse one record from a WHO ICTRP XML export. Field-name matching is
 * intentionally tolerant because historical exports used several tag styles.
 */
export const parseXmlRegistration = (rawXml, expectedTrialId = null) => {
  if (!rawXml || typeof rawXml !== "string") {
    throw new Error("Cannot parse empty WHO ICTRP XML");
  }
  const $ = cheerio.load(rawXml, { xmlMode: true });
  const candidates = $("trial, Trial, record, Record").toArray();
  let root = $.root();
  if (candidates.length > 0) {
    const matching = expectedTrialId
      ? candidates.find((element) =>
          $(element).text().toLowerCase().includes(expectedTrialId.toLowerCase())
        )
      : candidates[0];
    root = $(matching || candidates[0]);
  }

  const first = (...names) => xmlValues($, root, names)[0] || null;
  const all = (...names) => xmlValues($, root, names);

  return buildCommonRegistration(
    {
      trialId: first("TrialID", "MainID", "Main_ID"),
      registerName: first("Register", "RegisterName", "SourceRegister"),
      lastRefreshed: first("LastRefreshed", "Last_updated"),
      registrationDate: first("DateRegistration", "Date_of_registration"),
      prospectiveRegistration: first(
        "ProspectiveRegistration",
        "Prospective_registration"
      ),
      primarySponsor: first("PrimarySponsor", "Primary_sponsor"),
      publicTitle: first("PublicTitle", "Public_title"),
      scientificTitle: first("ScientificTitle", "Scientific_title"),
      acronym: first("Acronym"),
      startDate: first("DateFirstEnrollment", "Date_enrolment"),
      targetSize: first("TargetSampleSize", "Target_size"),
      recruitmentStatus: first("RecruitmentStatus", "Recruitment_status"),
      registryUrl: first("URL", "RegistryURL"),
      studyType: first("StudyType", "Study_type"),
      studyDesign: first("StudyDesign", "Study_design"),
      allocation: first("Allocation"),
      assignment: first("Assignment", "Assignement"),
      phase: first("Phase"),
      countries: all("Country", "CountriesOfRecruitment"),
      investigatorName: first("ScientificContactName", "InvestigatorName"),
      eligibilityCriteria: first(
        "EligibilityCriteria",
        "InclusionExclusionCriteria"
      ),
      minimumAge: first("MinimumAge", "AgeMin"),
      maximumAge: first("MaximumAge", "AgeMax"),
      sex: first("Gender", "Sex"),
      conditions: all("Condition", "HealthCondition", "ConditionFreeText"),
      interventionText: first("Intervention", "InterventionFreeText"),
      primaryOutcomes: all("PrimaryOutcome", "PrimaryOutcomeName").map(
        (measure) => ({ measure })
      ),
      secondaryOutcomes: all(
        "SecondaryOutcome",
        "SecondaryOutcomeName"
      ).map((measure) => ({ measure })),
      secondaryIds: all("SecondaryID", "SecondaryTrialID"),
      fundingSources: all("MonetarySupport", "FundingSource"),
      secondarySponsors: all("SecondarySponsor"),
      ethicsReviews: [
        {
          status: first("EthicsStatus"),
          approvalDate: first("EthicsApprovalDate"),
        },
      ].filter((review) => review.status || review.approvalDate),
      results: {
        available: first("ResultsAvailable"),
        url: first("ResultsURL"),
        protocolUrl: first("ProtocolURL", "ResultsURLProtocol"),
        datePosted: first("ResultsDatePosted"),
        completionDate: first("ResultsDateCompleted", "CompletionDate"),
        firstPublicationDate: first("ResultsDateFirstPublication"),
        summary: first("ResultsSummary"),
        baselineCharacteristics: first("ResultsBaselineCharacteristics"),
        adverseEvents: first("ResultsAdverseEvents"),
        outcomeMeasures: first("ResultsOutcomeMeasures"),
        ipdPlan: first("IPDSharingPlan"),
        ipdDescription: first("IPDSharingDescription"),
      },
    },
    expectedTrialId
  );
};

/** Parse a WHO ICTRP detail page or XML export record. */
export const parseRegistration = (raw, expectedTrialId = null) => {
  const trimmed = String(raw || "").replace(/^\uFEFF/, "").trimStart();
  if (!trimmed) throw new Error("Cannot parse empty WHO ICTRP registration");
  if (/^<\?xml\b/i.test(trimmed)) {
    return parseXmlRegistration(trimmed, expectedTrialId);
  }
  return parseHtmlRegistration(trimmed, expectedTrialId);
};

/** Fetch a single WHO ICTRP detail page. Do not use this as a bulk crawler. */
export const fetchRegistration = async (
  trialId,
  {
    fetchImpl = globalThis.fetch,
    baseUrl = WHO_ICTRP_BASE_URL,
    timeoutMs = DEFAULT_TIMEOUT_MS,
    userAgent = REQUEST_HEADERS["User-Agent"],
  } = {}
) => {
  if (typeof fetchImpl !== "function") {
    throw new Error("A Fetch API implementation is required");
  }
  const normalizedTrialId = String(trialId || "").trim();
  const url = buildTrialUrl(normalizedTrialId, baseUrl);
  log(`Fetching WHO ICTRP registration for ${normalizedTrialId}`);
  const response = await fetchImpl(url, {
    method: "GET",
    redirect: "follow",
    signal: AbortSignal.timeout(timeoutMs),
    headers: { ...REQUEST_HEADERS, "User-Agent": userAgent },
  });
  const body = await response.text();
  if (!response.ok) {
    throw new Error(
      `WHO ICTRP request failed: ${response.status} ${response.statusText}`
    );
  }
  if (/NoAccess\.aspx|temporarly unavailable|there has been an error/i.test(body)) {
    throw new Error(`WHO ICTRP did not return a trial record for ${trialId}`);
  }
  return body;
};

export const discoverRegistration = async (trialId, options = {}) => {
  const raw = await fetchRegistration(trialId, options);
  return parseHtmlRegistration(raw, trialId);
};

/** Download one raw WHO detail page for later local parsing. */
export const downloadRegistrationHtml = async (
  trialId,
  outputPath = path.join("out", "who-ictrp", `${encodeURIComponent(trialId)}.html`),
  options = {}
) => {
  const html = await fetchRegistration(trialId, options);
  const absoluteOutputPath = path.resolve(outputPath);
  await fs.mkdir(path.dirname(absoluteOutputPath), { recursive: true });
  await fs.writeFile(absoluteOutputPath, html, "utf8");
  return absoluteOutputPath;
};

/** Fetch, parse, and save a contact-filtered registration JSON document. */
export const downloadRegistrationJson = async (
  trialId,
  outputPath = path.join(
    "out",
    "who-ictrp",
    `${encodeURIComponent(trialId)}.json`
  ),
  options = {}
) => {
  const registration = await discoverRegistration(trialId, options);
  const absoluteOutputPath = path.resolve(outputPath);
  await fs.mkdir(path.dirname(absoluteOutputPath), { recursive: true });
  await fs.writeFile(
    absoluteOutputPath,
    `${JSON.stringify(registration, null, 2)}\n`,
    "utf8"
  );
  return absoluteOutputPath;
};

const isDirectExecution =
  process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (isDirectExecution) {
  const [, , trialId, outputPath] = process.argv;
  if (!trialId) {
    console.error(
      "Usage: node src/registry/who-ictrp.js <registration number> [output.json]"
    );
    process.exitCode = 1;
  } else {
    downloadRegistrationJson(trialId, outputPath).then(
      (savedPath) => console.log(`Saved WHO ICTRP registration to ${savedPath}`),
      (error) => {
        console.error(safeError(error));
        process.exitCode = 1;
      }
    );
  }
}
