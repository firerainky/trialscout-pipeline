import fs from "node:fs";
import path from "node:path";

const CONCEPT_ALIASES = {
  amnion: ["羊膜", "amnion", "amniotic"],
  balloon: ["球囊", "balloon", "foley"],
  bfgf: ["成纤维细胞生长因子", "bfgf", "fibroblastgrowthfactor"],
  "bone-marrow": ["骨髓", "bonemarrow", "abmnc"],
  collagen: ["胶原", "collagen"],
  exosome: ["外泌体", "exosome"],
  "g-csf": ["粒细胞集落刺激因子", "gcsf", "granulocytecolony"],
  "growth-hormone": ["生长激素", "growthhormone"],
  hyaluronate: ["透明质酸", "玻璃酸", "hyaluron"],
  "menstrual-stem-cell": ["月经血", "mensc", "menstrualblood"],
  prf: ["富血小板纤维蛋白", "prf", "plateletrichfibrin"],
  prp: ["富血小板血浆", "prp", "plateletrichplasma"],
  scaffold: ["支架", "scaffold"],
  "stem-cell": ["干细胞", "stemcell", "stromalcell"],
  umbilical: ["脐带", "umbilical", "ucmsc"],
};

const SPECIFIC_CONCEPTS = new Set([
  "amnion",
  "bfgf",
  "bone-marrow",
  "exosome",
  "g-csf",
  "growth-hormone",
  "hyaluronate",
  "menstrual-stem-cell",
  "prf",
  "prp",
]);

const normalize = (value) =>
  String(value || "")
    .normalize("NFKC")
    .toLocaleLowerCase("en")
    .replace(/[^0-9a-z\u4e00-\u9fff]+/gu, "");

const identifier = (value) =>
  String(value || "")
    .toLocaleLowerCase("en")
    .replace(/[^0-9a-z]+/gu, "");

const concepts = (value) => {
  const text = normalize(value);
  return new Set(
    Object.entries(CONCEPT_ALIASES)
      .filter(([, aliases]) => aliases.some((alias) => text.includes(normalize(alias))))
      .map(([concept]) => concept)
  );
};

const intersection = (left, right) => [...left].filter((value) => right.has(value));

const readJson = (filePath) => JSON.parse(fs.readFileSync(filePath, "utf8"));

const manifestPath = (inputPath) => {
  const resolved = path.resolve(inputPath);
  return fs.statSync(resolved).isDirectory()
    ? path.join(resolved, "manifest.json")
    : resolved;
};

const corpusFilePath = (manifestDirectory, value) =>
  path.isAbsolute(value) ? value : path.resolve(manifestDirectory, value);

const fullText = (paper, manifestDirectory) => {
  const document = readJson(
    corpusFilePath(
      manifestDirectory,
      paper.fulltext_relative_path || paper.fulltext_path
    )
  );
  return (document.pages || [])
    .map((page) => String(page.text || ""))
    .filter(Boolean)
    .join("\n\n");
};

const registrationText = (registration) =>
  [
    registration.briefTitle,
    registration.officialTitle,
    registration.briefSummary,
    registration.detailedDescription,
    ...Object.values(registration.csvFields || {}),
  ]
    .filter(Boolean)
    .join("\n");

const registryVariants = (trialId) => {
  const normalized = identifier(trialId);
  return new Set([normalized, ...(normalized.match(/\d{8,14}/gu) || [])]);
};

const inferredYear = (text) => {
  const currentYear = new Date().getFullYear() + 1;
  const matches = text.slice(0, 5000).match(/(?:19|20)\d{2}/gu) || [];
  const valid = matches.map(Number).filter((year) => year >= 1990 && year <= currentYear);
  return valid[0] || new Date().getFullYear();
};

const excerpt = (text, limit = 24000) => {
  if (text.length <= limit) return text;
  const half = Math.floor(limit / 2);
  return `${text.slice(0, half)}\n\n[... middle omitted ...]\n\n${text.slice(-half)}`;
};

export const searchUserCorpus = async (registration, overrides = {}) => {
  if (!registration) throw new Error("searchUserCorpus failed, null registration");
  if (!overrides.userCorpusPath) {
    throw new Error("searchUserCorpus requires userCorpusPath");
  }

  const resolvedManifestPath = manifestPath(overrides.userCorpusPath);
  const manifestDirectory = path.dirname(resolvedManifestPath);
  const manifest = readJson(resolvedManifestPath);
  if (!Array.isArray(manifest.papers)) {
    throw new TypeError("user corpus manifest requires a papers array");
  }

  const trialText = registrationText(registration);
  const trialConcepts = concepts(trialText);
  const trialId = registration.trialId;
  const idVariants = registryVariants(trialId);
  const plannedSize = String(
    registration.csvFields?.["Planned sample size, n"] || ""
  ).trim();
  const topK = Number.isInteger(overrides.userCorpusTopK)
    ? overrides.userCorpusTopK
    : 5;

  const scored = manifest.papers.map((paper) => {
    const text = fullText(paper, manifestDirectory);
    const retrievalText = `${paper.title || ""}\n${text.slice(0, 18000)}`;
    const paperConcepts = concepts(retrievalText);
    const titleConcepts = concepts(paper.title || "");
    const shared = intersection(trialConcepts, paperConcepts);
    const titleShared = intersection(trialConcepts, titleConcepts);
    let score = shared.reduce(
      (total, concept) => total + (SPECIFIC_CONCEPTS.has(concept) ? 6 : 2),
      0
    );
    score += titleShared.length * 4;
    if (plannedSize && new RegExp(`(^|\\D)${plannedSize}(?:\\s*例)?(\\D|$)`, "u").test(retrievalText)) {
      score += 2;
    }
    const normalizedText = normalize(text);
    const direct = [...idVariants].some(
      (variant) => variant.length >= 8 && normalizedText.includes(variant)
    );
    if (direct) score += 1000;
    return { paper, text, score, direct, shared };
  });

  const selected = scored
    .filter((candidate) => candidate.direct || candidate.score >= 6)
    .sort((left, right) => right.score - left.score || left.paper.paper_key.localeCompare(right.paper.paper_key))
    .slice(0, topK);

  return {
    results: selected.map(({ paper, text, score, direct, shared }) => ({
      pmid: null,
      doi: null,
      localPaperKey: paper.paper_key,
      title: paper.title,
      abstract: excerpt(text),
      authors: "",
      publicationYear: inferredYear(text),
      publicationDate: null,
      localPdfPath: corpusFilePath(
        manifestDirectory,
        paper.paper_relative_path || paper.paper_path
      ),
      localPdfRelativePath:
        paper.paper_relative_path || `papers/${paper.paper_key}/paper.pdf`,
      localFulltextPath: corpusFilePath(
        manifestDirectory,
        paper.fulltext_relative_path || paper.fulltext_path
      ),
      localFulltextRelativePath:
        paper.fulltext_relative_path || `papers/${paper.paper_key}/fulltext.json`,
      corpusScore: score,
      corpusDirectRegistryMatch: direct,
      corpusSignals: shared,
    })),
  };
};
