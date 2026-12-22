import assert from "node:assert/strict";
import test from "node:test";
import {
  buildTrialUrl,
  fetchRegistration,
  isValidTrialId,
  parseRegistration,
} from "../src/registry/who-ictrp.js";

const detailHtml = `<!doctype html><html><body>
  <table id="DataList3"><tr><td>
    <span id="DataList3_ctl01_DescriptionLabel">ChiCTR</span>
    <span id="DataList3_ctl01_Last_updatedLabel">21 September 2026</span>
    <span id="DataList3_ctl01_TrialIDLabel">ChiCTR9900000001</span>
    <span id="DataList3_ctl01_Date_registrationLabel">2019-02-25</span>
    <span id="DataList3_ctl01_Label1">No</span>
    <span id="DataList3_ctl01_Primary_sponsorLabel">Example Hospital</span>
    <span id="DataList3_ctl01_Public_titleLabel">Ashermanâ??s syndrome â?? a pilot study</span>
    <span id="DataList3_ctl01_Scientific_titleLabel">Scientific title</span>
    <span id="DataList3_ctl01_Date_enrollementLabel">2019-02-24</span>
    <span id="DataList3_ctl01_Target_sizeLabel">Experimental group:15;Control group:15;</span>
    <span id="DataList3_ctl01_Recruitment_statusLabel">Completed</span>
    <a id="DataList3_ctl01_HyperLink12" href="https://example.test/trial">source</a>
    <span id="DataList3_ctl01_Study_typeLabel">Interventional study</span>
    <span id="DataList3_ctl01_Study_designLabel">Parallel</span>
    <span id="DataList3_ctl01_PhaseLabel">0</span>
  </td></tr></table>
  <table id="DataList2"><tr><td><span id="DataList2_ctl01_Country_Label">China</span></td></tr></table>
  <table id="DataList4"><tr><td>
    <span id="DataList4_ctl01_Label2000">Scientific</span>
    <span id="DataList4_ctl01_FirstnameLabel">Taylor Example</span>
    <span id="DataList4_ctl01_EmailLabel">hidden@example.test</span>
    <span id="DataList4_ctl01_TelephoneLabel">+86 123</span>
    <span id="DataList4_ctl01_AffiliationLabel">Example Hospital</span>
  </td></tr></table>
  <table id="DataList6"><tr><td>
    <span id="DataList6_ctl01_Inclusion_criteriaLabel">Eligible adults</span>
    <span id="DataList6_ctl01_Exclusion_criteriaLabel">Exclude malignancy</span>
    <span id="DataList6_ctl01_Label8">21 years</span>
    <span id="DataList6_ctl01_Label11">45 years</span>
    <span id="DataList6_ctl01_Label12">Female</span>
  </td></tr></table>
  <table id="DataList8"><tr><td><span id="DataList8_ctl01_Condition_FreeTextLabel">intrauterine adhesions</span></td></tr></table>
  <table id="DataList10"><tr><td>Intervention(s)</td><td>Experimental group: PRF; Control group: Nothing;</td></tr></table>
  <table id="DataList12"><tr><td>
    <span id="DataList12_ctl01_Outcome_NameLabel">Task score</span>
    <span id="DataList12_ctl01_Time_Frame1Label">Three months</span>
  </td></tr></table>
  <table id="DataList14"><tr><td>
    <span id="DataList14_ctl01_Outcome_NameLabel">Pregnancy</span>
    <span id="DataList14_ctl01_Time_Frame2Label">One year</span>
  </td></tr></table>
  <table id="DataList16"><tr><td><span id="DataList16_ctl01_SecondaryIDLabel">NCT00000001</span></td></tr></table>
  <table id="DataList18"><tr><td><span id="DataList18_ctl01_Source_NameLabel">Hospital fund</span></td></tr></table>
  <table id="DataList20"><tr><td><span id="DataList20_ctl01_Secondary_SponsorLabel">University</span></td></tr></table>
  <table id="DataList5"><tr><td>
    <span id="DataList5_ctl01_Label2001">Approved</span>
    <span id="DataList5_ctl01_Label2002">2018-10-29</span>
    <span id="DataList5_ctl01_Label2003">Private ethics contact</span>
  </td></tr></table>
  <table id="DataListResults"><tr><td>
    <span id="DataListResults_ctl01_lblResultsYesNo">Yes</span>
    <a id="DataListResults_ctl01_HyperLink12" href="https://example.test/results">results</a>
    <span id="DataListResults_ctl01_lblResultsDatePosted">2021-07-22</span>
    <span id="DataListResults_ctl01_Label3">Result summary</span>
  </td></tr></table>
</body></html>`;

test("validates and builds WHO ICTRP single-record URLs", () => {
  assert.equal(isValidTrialId("ChiCTR9900000001"), true);
  assert.equal(isValidTrialId("CTRI/2099/01/000001"), true);
  assert.equal(isValidTrialId("bad?id"), false);
  const url = buildTrialUrl("CTRI/2099/01/000001");
  assert.equal(url.pathname, "/Trial2.aspx");
  assert.equal(url.searchParams.get("TrialID"), "CTRI/2099/01/000001");
});

test("parses WHO HTML without retaining email, telephone, or address", () => {
  const registration = parseRegistration(detailHtml, "ChiCTR9900000001");
  assert.equal(registration.source, "who-ictrp");
  assert.equal(registration.registryName, "ChiCTR");
  assert.equal(registration.organization.fullName, "Example Hospital");
  assert.equal(registration.briefTitle, "Asherman’s syndrome – a pilot study");
  assert.equal(registration.enrollmentInfo.count, 30);
  assert.equal(registration.investigatorFullName, "Taylor Example");
  assert.equal(registration.hasResults, true);
  assert.equal(registration.results.url, "https://example.test/results");
  assert.deepEqual(registration.conditions, ["intrauterine adhesions"]);
  assert.match(registration.eligibilityCriteria, /Exclude malignancy/);
  assert.equal(registration.primaryOutcomes[0].measure, "Task score");
  assert.equal(registration.secondaryIds[0].id, "NCT00000001");
  const serialized = JSON.stringify(registration);
  assert.doesNotMatch(serialized, /hidden@example\.test|\+86 123|Private ethics contact/);
});

test("parses a tolerant WHO XML export record", () => {
  const xml = `<?xml version="1.0"?>
    <Trials><Trial>
      <Main_ID>IRCT20990101000001N1</Main_ID>
      <Register>IRCT</Register>
      <Public_title>PRP for Asherman syndrome</Public_title>
      <Scientific_title>Randomized PRP trial</Scientific_title>
      <Primary_sponsor>Example University</Primary_sponsor>
      <Date_enrolment>2019-01-01</Date_enrolment>
      <Target_size>60</Target_size>
      <Condition>Asherman syndrome</Condition>
      <Intervention>PRP; control</Intervention>
      <ResultsAvailable>No</ResultsAvailable>
    </Trial></Trials>`;
  const registration = parseRegistration(xml, "IRCT20990101000001N1");
  assert.equal(registration.trialId, "IRCT20990101000001N1");
  assert.equal(registration.registryName, "IRCT");
  assert.equal(registration.enrollmentInfo.count, 60);
  assert.equal(registration.hasResults, false);
});

test("fetches the direct detail page with an encoded registration number", async () => {
  const calls = [];
  const fetchImpl = async (url) => {
    calls.push(String(url));
    return new Response(detailHtml, {
      status: 200,
      headers: { "content-type": "text/html" },
    });
  };
  const html = await fetchRegistration("CTRI/2099/01/000001", { fetchImpl });
  assert.match(html, /WHO|DataList3/);
  assert.equal(calls.length, 1);
  assert.match(calls[0], /TrialID=CTRI%2F2099%2F01%2F000001/);
});
