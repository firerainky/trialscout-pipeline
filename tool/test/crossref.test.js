import assert from "node:assert/strict";
import test from "node:test";
import {
  crossrefWorkToPublication,
  findCrossrefPublicationByTitle,
  normalizePublicationTitle,
  stripCrossrefMarkup,
} from "../src/discovery/publication/crossref.js";
import { parseSerperResults } from "../src/discovery/publication/strategies/google-scholar.js";
import {
  publicationIdentifier,
  removeDuplicatePublications,
} from "../src/utils/utils.js";

const WORK = {
  DOI: "10.1000/demo-two",
  title: [
    "A fictional study of printed reminders: a randomized trial",
  ],
  author: [
    { given: "Alex E.", family: "Example" },
    { given: "Sam I.", family: "Sample" },
  ],
  abstract: "<jats:p>Background: <b>Trial abstract.</b></jats:p>",
  published: { "date-parts": [[2021, 1, 28]] },
  "container-title": ["Example Journal"],
  URL: "https://doi.org/10.1000/demo-two",
};

test("normalizes titles and strips Crossref JATS markup", () => {
  assert.equal(
    normalizePublicationTitle("A Trial: Results!"),
    "a trial results"
  );
  assert.equal(
    stripCrossrefMarkup("<jats:p>Background: <b>Trial abstract.</b></jats:p>"),
    "Background: Trial abstract."
  );
});

test("maps a Crossref work to a DOI-only publication", () => {
  assert.deepEqual(crossrefWorkToPublication(WORK), {
    pmid: null,
    doi: "10.1000/demo-two",
    title:
      "A fictional study of printed reminders: a randomized trial",
    abstract: "Background: Trial abstract.",
    authors: "Alex E. Example, Sam I. Sample",
    journal: "Example Journal",
    publicationDate: "2021-01-28",
    url: "https://doi.org/10.1000/demo-two",
  });
});

test("Crossref title lookup accepts only an exact normalized title", async () => {
  const fetchImpl = async () =>
    new Response(
      JSON.stringify({
        message: {
          items: [
            { ...WORK, title: ["An unrelated trial"] },
            WORK,
          ],
        },
      }),
      { headers: { "content-type": "application/json" } }
    );

  const publication = await findCrossrefPublicationByTitle(WORK.title[0], {
    fetchImpl,
  });
  assert.equal(publication.doi, WORK.DOI);
});

test("preserves Scholar metadata needed for DOI-only fallback", () => {
  assert.deepEqual(
    parseSerperResults({
      organic: [
        {
          title: "A trial",
          link: "https://example.test/article",
          snippet: "Trial summary",
          publicationInfo: "A Author - Journal, 2021",
          year: 2021,
          clusterId: "123",
        },
      ],
    }),
    [
      {
        title: "A trial",
        url: "https://example.test/article",
        snippet: "Trial summary",
        publicationInfo: "A Author - Journal, 2021",
        publicationYear: 2021,
        scholarId: "123",
      },
    ]
  );
});

test("deduplicates DOI-only publications", () => {
  const publications = removeDuplicatePublications([
    { doi: WORK.DOI, sources: ["google_scholar"] },
    { doi: WORK.DOI.toUpperCase(), sources: ["crossref"] },
  ]);

  assert.equal(publicationIdentifier(publications[0]), `doi:${WORK.DOI}`);
  assert.deepEqual(publications[0].sources, ["crossref", "google_scholar"]);
});
