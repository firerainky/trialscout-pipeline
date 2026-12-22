import assert from "node:assert/strict";
import test from "node:test";
import {
  extractTrialIdFromCsvRow,
  registrationFromCsvRow,
} from "../src/runner/csv-registration.js";

const row = {
  "Trial ID": "DEMO01",
  "Registry ID(s)": "ChiCTR9900000001",
  Registry: "ChiCTR",
  Country: "China",
  Title: "Efficacy and safety of example cards",
  "Primary modality": "Blood-derived product",
  Intervention: "Example cards",
  "Co-intervention": "None",
  "Study design": "Randomised controlled trial",
  "Randomised design": "Yes",
  Blinding: "Not reported",
  Comparator: "Standard care",
  Sites: "Single-centre",
  "Planned sample size, n": "30",
  "Registration date": "2019-02-25",
  "First enrolment date": "2019-02-24",
  Status: "Completed",
  "Completion date": "2020-01-01",
  "Registered primary outcome(s)": "Task score",
  "Publication ID(s)": "Not yet linked",
};

test("extracts registry IDs from the supplied trials.csv heading", () => {
  assert.equal(extractTrialIdFromCsvRow(row), "ChiCTR9900000001");
  assert.equal(
    extractTrialIdFromCsvRow({ trial_id: "NCT00000001" }),
    "NCT00000001"
  );
});

test("builds publication-discovery registration data from a CSV row", () => {
  const registration = registrationFromCsvRow(row);

  assert.equal(registration.source, "csv");
  assert.equal(registration.trialId, "ChiCTR9900000001");
  assert.equal(registration.briefTitle, row.Title);
  assert.equal(registration.startDate, "2019-02-24");
  assert.equal(registration.studyType, "Randomised controlled trial");
  assert.match(registration.briefSummary, /Example cards/);
  assert.match(registration.detailedDescription, /Task score/);
  assert.deepEqual(registration.linkedPubmedIds, []);
  assert.deepEqual(registration.references, []);
});

test("falls back to registration date when enrolment date is unavailable", () => {
  const registration = registrationFromCsvRow({
    ...row,
    "Registry ID(s)": "CTRI/2099/01/000001",
    "First enrolment date": "Not reported",
  });

  assert.equal(registration.startDate, "2019-02-25");
});
