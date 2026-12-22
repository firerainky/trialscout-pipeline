import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { searchUserCorpus } from "../src/discovery/publication/strategies/user-corpus.js";
import {
  publicationIdentifier,
  removeDuplicatePublications,
} from "../src/utils/utils.js";

const makeCorpus = () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "trialscout-corpus-"));
  const papers = [
    {
      paper_key: "direct-paper",
      title: "PRF treatment of intrauterine adhesions",
      text: "Registered trial number 9900000001. Platelet rich fibrin results.",
    },
    {
      paper_key: "other-paper",
      title: "Unrelated amnion study",
      text: "Amnion and balloon treatment.",
    },
  ];
  for (const paper of papers) {
    const directory = path.join(root, "papers", paper.paper_key);
    fs.mkdirSync(directory, { recursive: true });
    const fulltextPath = path.join(directory, "fulltext.json");
    fs.writeFileSync(
      fulltextPath,
      JSON.stringify({ pages: [{ page_number: 1, text: paper.text, status: "OK" }] })
    );
    paper.fulltext_relative_path = path.relative(root, fulltextPath);
    paper.paper_relative_path = path.relative(
      root,
      path.join(directory, "paper.pdf")
    );
  }
  fs.writeFileSync(path.join(root, "manifest.json"), JSON.stringify({ papers }));
  return root;
};

test("discovers local papers from one trial registration", async (t) => {
  const root = makeCorpus();
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));

  const { results } = await searchUserCorpus(
    {
      trialId: "ChiCTR9900000001",
      briefTitle: "PRF for intrauterine adhesions",
      briefSummary: "Intervention: intrauterine PRF",
      csvFields: { "Planned sample size, n": "30" },
    },
    { userCorpusPath: root, userCorpusTopK: 5 }
  );

  assert.equal(results[0].localPaperKey, "direct-paper");
  assert.equal(results[0].corpusDirectRegistryMatch, true);
  assert.match(results[0].abstract, /9900000001/);
  assert.equal(publicationIdentifier(results[0]), "local:direct-paper");
  assert.equal(
    results[0].localPdfRelativePath,
    path.join("papers", "direct-paper", "paper.pdf")
  );
});

test("deduplicates local publication candidates", () => {
  const publications = removeDuplicatePublications([
    { localPaperKey: "paper-1", sources: ["user_corpus"] },
    { localPaperKey: "paper-1", sources: ["another_local_source"] },
  ]);
  assert.equal(publications.length, 1);
  assert.deepEqual(publications[0].sources, [
    "another_local_source",
    "user_corpus",
  ]);
});
