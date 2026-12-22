import assert from "node:assert/strict";
import test from "node:test";
import {
  buildSearchUrl,
  extractDetailUrls,
  extractXmlUrl,
  fetchRegistration,
  isValidTrialId,
  parseHtmlRegistration,
  parseRegistration,
} from "../src/registry/chctr.js";

test("validates current and legacy ChiCTR registration numbers", () => {
  assert.equal(isValidTrialId("ChiCTR9900000001"), true);
  assert.equal(isValidTrialId("ChiCTR-TRC-99000002"), true);
  assert.equal(isValidTrialId("NCT99000005"), false);
});

test("builds the public ChiCTR search URL", () => {
  const url = buildSearchUrl("ChiCTR9900000001");
  assert.equal(url.pathname, "/searchproj.html");
  assert.equal(url.searchParams.get("regno"), "ChiCTR9900000001");
  assert.equal(url.searchParams.get("btngo"), "btn");
  assert.equal(url.searchParams.get("title"), "");
});

test("extracts and ranks the matching detail page", () => {
  const html = `
    <table>
      <tr><td><a href="/showproj.html?proj=1">ChiCTR0000000000</a></td></tr>
      <tr><td><a href="/showproj.html?proj=2">ChiCTR9900000001</a></td></tr>
    </table>`;
  assert.deepEqual(
    extractDetailUrls(
      html,
      "https://www.chictr.org.cn/searchproj.html",
      "ChiCTR9900000001"
    ),
    [
      "https://www.chictr.org.cn/showproj.html?proj=2",
      "https://www.chictr.org.cn/showproj.html?proj=1",
    ]
  );
});

test("extracts the XML link from the detail page", () => {
  const html = `<a href="/export/xml?proj=2">下载XML文档</a>`;
  assert.equal(
    extractXmlUrl(html, "https://www.chictr.org.cn/showproj.html?proj=2"),
    "https://www.chictr.org.cn/export/xml?proj=2"
  );
});

test("follows search, detail, and XML requests while preserving cookies", async () => {
  const calls = [];
  const responses = [
    new Response("<html>home</html>", {
      headers: { "content-type": "text/html", "set-cookie": "sid=abc; Path=/" },
    }),
    new Response(
      '<a href="/showproj.html?proj=2">ChiCTR9900000001</a>',
      { headers: { "content-type": "text/html" } }
    ),
    new Response(
      'ChiCTR9900000001 <a href="/export/xml?proj=2">下载XML文档</a>',
      { headers: { "content-type": "text/html" } }
    ),
    new Response('<?xml version="1.0"?><Trial id="ChiCTR9900000001"/>', {
      headers: { "content-type": "application/xml" },
    }),
  ];

  const fetchImpl = async (url, options) => {
    calls.push({ url: String(url), options });
    const response = responses.shift();
    Object.defineProperty(response, "url", { value: String(url) });
    return response;
  };

  const xml = await fetchRegistration("ChiCTR9900000001", { fetchImpl });
  assert.match(xml, /ChiCTR9900000001/);
  assert.equal(calls.length, 4);
  assert.match(calls[1].options.headers.Cookie, /sid=abc/);
  assert.equal(calls[3].url, "https://www.chictr.org.cn/export/xml?proj=2");
});

test("reports a successful-status Aliyun browser challenge as a WAF error", async () => {
  const responses = [
    new Response("<html>home</html>", {
      headers: { "content-type": "text/html" },
    }),
    new Response(
      "<script>var arg1='abc'; document.cookie='acw_sc__v2=';</script>",
      { headers: { "content-type": "text/html" } }
    ),
  ];
  const fetchImpl = async () => responses.shift();

  await assert.rejects(
    fetchRegistration("ChiCTR9900000001", { fetchImpl, browserFallback: false }),
    /browser\/WAF challenge/
  );
});

test("falls back to a browser session after an HTTP 200 WAF challenge", async () => {
  const responses = [
    new Response("<html>home</html>", {
      headers: { "content-type": "text/html" },
    }),
    new Response(
      "<script>document.cookie='acw_sc__v2=challenge';</script>",
      { headers: { "content-type": "text/html" } }
    ),
  ];
  const fetchImpl = async () => responses.shift();
  const browserCalls = [];

  const xml = await fetchRegistration("ChiCTR9900000001", {
    fetchImpl,
    browserFetchRegistration: async (trialId, options) => {
      browserCalls.push({ trialId, options });
      return '<?xml version="1.0"?><Trial id="ChiCTR9900000001"/>';
    },
  });

  assert.match(xml, /ChiCTR9900000001/);
  assert.deepEqual(browserCalls, [
    {
      trialId: "ChiCTR9900000001",
      options: {
        baseUrl: "https://www.chictr.org.cn",
        cookie: "",
        userAgent:
          "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) " +
          "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36",
        timeoutMs: 30_000,
      },
    },
  ]);
});

test("uses a supplied browser session without refreshing it on the home page", async () => {
  const calls = [];
  const responses = [
    new Response(
      '<a href="/showproj.html?proj=2">ChiCTR9900000001</a>',
      { headers: { "content-type": "text/html" } }
    ),
    new Response(
      'ChiCTR9900000001 <a href="/export/xml?proj=2">下载XML文档</a>',
      { headers: { "content-type": "text/html" } }
    ),
    new Response('<?xml version="1.0"?><Trial/>', {
      headers: { "content-type": "application/xml" },
    }),
  ];
  const fetchImpl = async (url, options) => {
    calls.push({ url: String(url), options });
    const response = responses.shift();
    Object.defineProperty(response, "url", { value: String(url) });
    return response;
  };

  await fetchRegistration("ChiCTR9900000001", {
    fetchImpl,
    cookie: "acw_tc=one; acw_sc__v2=two",
    userAgent: "Matching Browser UA",
  });

  assert.equal(calls.length, 3);
  assert.match(calls[0].url, /searchproj\.html/);
  assert.equal(calls[0].options.headers.Cookie, "acw_tc=one; acw_sc__v2=two");
  assert.equal(calls[0].options.headers["User-Agent"], "Matching Browser UA");
});

test("parses the public ChiCTR detail HTML into structured fields", () => {
  const html = `<!doctype html><html><body>
    <table>
      <tr><td>Registration number：</td><td>ChiCTR9900000001</td></tr>
      <tr><td>Date of Last Refreshed on：</td><td>2026-09-21</td></tr>
      <tr><td>Date of Registration：</td><td>2019-02-25</td></tr>
      <tr><td>Public title：</td><td>Public trial title</td></tr>
      <tr><td>Scientific title：</td><td>Scientific trial title</td></tr>
      <tr><td>Primary sponsor：</td><td>Example Hospital</td></tr>
      <tr><td>Country：</td><td>China</td></tr>
      <tr><td>Study type：</td><td>Interventional study</td></tr>
      <tr><td>Study phase：</td><td>Phase 2</td></tr>
      <tr><td>Study design：</td><td>Parallel</td></tr>
      <tr><td>Objectives of Study：</td><td>Test the treatment.</td></tr>
      <tr><td>Inclusion criteria：</td><td>Eligible adults.</td></tr>
      <tr><td>Exclusion criteria：</td><td>Exclude malignancy.</td></tr>
      <tr><td>Study execute time：</td><td>From 2019-03-01 To 2020-03-01</td>
          <td>Recruiting time：</td><td>From 2019-03-01 To 2019-12-01</td></tr>
      <tr><td>Group：</td><td>Experimental</td><td>Sample size：</td><td>30</td></tr>
      <tr><td>Intervention：</td><td>Example therapy</td></tr>
      <tr><td>Outcome：</td><td>Primary measure</td><td>Type：</td><td>Primary indicator</td></tr>
      <tr><td>Outcome：</td><td>Secondary measure</td><td>Type：</td><td>Secondary indicator</td></tr>
      <tr><td>Min age</td><td>18</td><td>years</td></tr>
      <tr><td>Max age</td><td>65</td><td>years</td></tr>
      <tr><td>Gender：</td><td>All</td></tr>
      <tr><td>Recruiting status：</td><td>Recruiting</td></tr>
      <tr><td>Study leader：</td><td>Example Investigator</td></tr>
      <tr><td>Affiliation of the Leader：</td><td>Example Hospital</td></tr>
      <tr><td>Source(s) of funding：</td><td>Example Fund</td></tr>
    </table>
  </body></html>`;

  const registration = parseHtmlRegistration(html, "ChiCTR9900000001");
  assert.equal(registration.registryType, "chctr");
  assert.equal(registration.briefTitle, "Public trial title");
  assert.equal(registration.organization.fullName, "Example Hospital");
  assert.equal(registration.enrollmentInfo.count, 30);
  assert.equal(registration.startDate, "2019-03-01");
  assert.equal(registration.completionDate, "2020-03-01");
  assert.equal(registration.interventions[0].name, "Example therapy");
  assert.equal(registration.primaryOutcomes[0].measure, "Primary measure");
  assert.equal(registration.secondaryOutcomes[0].measure, "Secondary measure");
  assert.match(registration.eligibilityCriteria, /Exclude malignancy/);
});

test("parses ChiCTR XML into common and ChiCTR-specific fields", () => {
  const xml = `<?xml version="1.0"?>
    <trials><trial>
      <main>
        <trial_id>ChiCTR9900000001</trial_id>
        <reg_name>ChiCTR</reg_name>
        <date_registration>2019-02-25</date_registration>
        <primary_sponsor>Example Hospital</primary_sponsor>
        <public_title>Public title</public_title>
        <scientific_title>Scientific title</scientific_title>
        <date_enrolment>2019-02-24</date_enrolment>
        <target_size>Experimental group:15;Control group:15;</target_size>
        <recruitment_status>Pending</recruitment_status>
        <url>https://www.chictr.org.cn/showproj.html?proj=36338</url>
        <study_type>Interventional study</study_type>
        <study_design>Parallel</study_design>
        <phase>0</phase>
        <hc_freetext>intrauterine adhesions,</hc_freetext>
        <i_freetext>Experimental group:PRF;Control group:Nothing;</i_freetext>
        <results_summary />
      </main>
      <contacts><contact>
        <type>Scientific</type><firstname>Taylor Example</firstname>
        <email>person@example.com</email><affiliation>Example Hospital</affiliation>
      </contact></contacts>
      <countries><country2>China</country2></countries>
      <criteria>
        <inclusion_criteria>Eligible participants</inclusion_criteria>
        <exclusion_criteria>Excluded participants</exclusion_criteria>
        <agemin>21</agemin><agemax>45</agemax><gender>Female</gender>
      </criteria>
      <primary_outcome><prim_outcome>Primary A;</prim_outcome></primary_outcome>
      <secondary_outcome><sec_outcome>Secondary A, with detail;Secondary B;</sec_outcome></secondary_outcome>
      <source_support><source_name>Hospital fund</source_name></source_support>
      <ethics_reviews><ethics_review>
        <status>Approved</status><approval_date>2018-10-29</approval_date>
      </ethics_review></ethics_reviews>
    </trial></trials>`;

  const registration = parseRegistration(xml, "ChiCTR9900000001");
  assert.equal(registration.registryType, "chctr");
  assert.equal(registration.organization.fullName, "Example Hospital");
  assert.equal(registration.enrollmentInfo.count, 30);
  assert.equal(registration.investigatorFullName, "Taylor Example");
  assert.equal(registration.arms.length, 2);
  assert.deepEqual(registration.conditions, ["intrauterine adhesions"]);
  assert.equal(registration.maximumAge, "45");
  assert.equal(registration.secondaryOutcomes.length, 2);
  assert.equal(registration.design.description, "Parallel");
  assert.equal(registration.contacts[0].email, "person@example.com");
  assert.deepEqual(registration.fundingSources, ["Hospital fund"]);
  assert.equal(registration.ethicsReviews[0].status, "Approved");
  assert.equal(registration.hasResults, false);
});
