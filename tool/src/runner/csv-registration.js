const MISSING_VALUES = new Set(["", "not reported", "not yet linked", "n/a"]);

const clean = (value) => {
  if (value === undefined || value === null) return null;
  const normalized = String(value).trim();
  return MISSING_VALUES.has(normalized.toLowerCase()) ? null : normalized;
};

const firstValue = (row, names) => {
  for (const name of names) {
    const value = clean(row[name]);
    if (value) return value;
  }
  return null;
};

const describeFields = (row, fields) =>
  fields
    .map(([label, column]) => {
      const value = clean(row[column]);
      return value ? `${label}: ${value}` : null;
    })
    .filter(Boolean)
    .join("\n");

export const extractTrialIdFromCsvRow = (row) => {
  const normalizedKeys = new Map(
    Object.keys(row).map((key) => [key.trim().toLowerCase(), key])
  );
  const acceptedNames = [
    "registry id(s)",
    "registry id",
    "nct_id",
    "nctid",
    "trial_id",
    "trialid",
  ];

  for (const name of acceptedNames) {
    const key = normalizedKeys.get(name);
    const value = key ? clean(row[key]) : null;
    if (value) return value;
  }
  return "";
};

/**
 * Convert one trials.csv row into the common registration shape consumed by
 * publication discovery. This intentionally does not contact a registry.
 */
export const registrationFromCsvRow = (row) => {
  const trialId = extractTrialIdFromCsvRow(row);
  if (!trialId) {
    throw new Error(
      "CSV row is missing Registry ID(s), registry ID, nct_id, or trial_id"
    );
  }

  const title = firstValue(row, ["Title", "title"]);
  if (!title) {
    throw new Error(`CSV row for ${trialId} is missing Title`);
  }

  const startDate = firstValue(row, [
    "First enrolment date",
    "start_date",
    "startDate",
    "Registration date",
  ]);

  const briefSummary = describeFields(row, [
    ["Primary modality", "Primary modality"],
    ["Intervention", "Intervention"],
    ["Co-intervention", "Co-intervention"],
    ["Comparator", "Comparator"],
  ]);

  const detailedDescription = describeFields(row, [
    ["Study design", "Study design"],
    ["Randomised design", "Randomised design"],
    ["Blinding", "Blinding"],
    ["Sites", "Sites"],
    ["Planned sample size", "Planned sample size, n"],
    ["Registration date", "Registration date"],
    ["First enrolment date", "First enrolment date"],
    ["Completion date", "Completion date"],
    ["Status", "Status"],
    ["Primary outcomes", "Registered primary outcome(s)"],
  ]);

  return {
    source: "csv",
    trialId,
    nctId: trialId,
    registryType: clean(row.Registry)?.toLowerCase() || null,
    registryName: clean(row.Registry),
    country: clean(row.Country),
    briefTitle: title,
    officialTitle: title,
    startDate,
    registrationDate: clean(row["Registration date"]),
    completionDate: clean(row["Completion date"]),
    studyType: clean(row["Study design"]),
    briefSummary,
    detailedDescription,
    investigatorFullName: null,
    organization: null,
    linkedPubmedIds: [],
    references: [],
    hasResults: false,
    csvFields: { ...row },
  };
};
