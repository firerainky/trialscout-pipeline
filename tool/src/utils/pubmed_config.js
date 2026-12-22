const PLACEHOLDER_API_KEYS = new Set([
  "your_pubmed_api_key_here",
  "your_ncbi_api_key_here",
  "replace_me",
  "replaceme",
  "change_me",
  "changeme",
]);

export const normalizePubmedApiKey = (value) => {
  const normalized = String(value || "").trim();
  if (!normalized) return null;
  return PLACEHOLDER_API_KEYS.has(normalized.toLowerCase()) ? null : normalized;
};

export const PUBMED_API_KEY =
  normalizePubmedApiKey(process.env.PUBMED_API_KEY) ||
  normalizePubmedApiKey(process.env.NCBI_API_KEY);

// node-ncbi reads NCBI_API_KEY when it creates each request gateway.
if (PUBMED_API_KEY) {
  process.env.NCBI_API_KEY = PUBMED_API_KEY;
} else {
  delete process.env.NCBI_API_KEY;
}
