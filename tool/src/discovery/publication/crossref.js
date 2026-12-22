import * as cheerio from "cheerio";

const CROSSREF_WORKS_URL = "https://api.crossref.org/works";

export const normalizePublicationTitle = (value) =>
  String(value || "")
    .normalize("NFKD")
    .toLocaleLowerCase("en")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();

const firstText = (value) => {
  if (Array.isArray(value)) {
    return firstText(value[0]);
  }
  return typeof value === "string" && value.trim() ? value.trim() : null;
};

const publicationDate = (work) => {
  const parts =
    work?.published?.["date-parts"]?.[0] ||
    work?.["published-print"]?.["date-parts"]?.[0] ||
    work?.["published-online"]?.["date-parts"]?.[0];
  if (!Array.isArray(parts) || !parts[0]) {
    return null;
  }
  const [year, month, day] = parts;
  return [
    String(year).padStart(4, "0"),
    month ? String(month).padStart(2, "0") : null,
    day ? String(day).padStart(2, "0") : null,
  ]
    .filter(Boolean)
    .join("-");
};

export const stripCrossrefMarkup = (value) => {
  if (!value) {
    return null;
  }
  const $ = cheerio.load(`<body>${value}</body>`);
  const text = $("body").text().replace(/\s+/g, " ").trim();
  return text || null;
};

export const crossrefWorkToPublication = (work) => {
  const doi = firstText(work?.DOI);
  const title = firstText(work?.title);
  if (!doi || !title) {
    return null;
  }

  const authors = Array.isArray(work.author)
    ? work.author
        .map((author) =>
          [author?.given, author?.family]
            .map((part) => String(part || "").trim())
            .filter(Boolean)
            .join(" ")
        )
        .filter(Boolean)
        .join(", ")
    : null;

  return {
    pmid: null,
    doi,
    title,
    abstract: stripCrossrefMarkup(work.abstract),
    authors: authors || null,
    journal: firstText(work["container-title"]),
    publicationDate: publicationDate(work),
    url: firstText(work.URL) || `https://doi.org/${doi}`,
  };
};

export const findCrossrefPublicationByTitle = async (
  title,
  { fetchImpl = fetch } = {}
) => {
  const normalizedTitle = normalizePublicationTitle(title);
  if (!normalizedTitle) {
    return null;
  }

  const url = new URL(CROSSREF_WORKS_URL);
  url.searchParams.set("query.title", title);
  url.searchParams.set("rows", "5");
  url.searchParams.set(
    "select",
    "DOI,title,author,published,published-print,published-online,URL,abstract,container-title"
  );

  const response = await fetchImpl(url, {
    headers: {
      Accept: "application/json",
      "User-Agent": "TrialScout/1.0 (mailto:results-detector@example.org)",
    },
  });
  if (!response.ok) {
    throw new Error(`Crossref title lookup returned HTTP ${response.status}`);
  }

  const payload = await response.json();
  const works = Array.isArray(payload?.message?.items)
    ? payload.message.items
    : [];
  const exactMatch = works.find(
    (work) =>
      normalizePublicationTitle(firstText(work?.title)) === normalizedTitle
  );
  return exactMatch ? crossrefWorkToPublication(exactMatch) : null;
};
