# Changelog

## 1.0.0 (2026-12-22)

First independent source and Skill distribution, derived from upstream TrialScout
at `9bc5fe9`. The upstream project's release numbering is independent.

- Discover candidate publications from a trial ID or CSV and review links locally.
- Import text-readable PDFs with pypdf and render six-dimension comparison reports.
- Run a synthetic offline walkthrough and compare the result with a checked-in report.
- Install with locked dependencies and check settings without provider requests.
- Package the agent workflow and source separately, with SHA-256 checksums.
- Preserve the original TrialScout commits. Research files remain in upstream
  history and are excluded from release ZIPs.
- Require Node.js 22.13+ for discovery. Update the parser dependencies, restrict
  the development API to loopback and suppress raw provider failure details.
- Use pypdf for synthetic documents and extraction. No image library is required.

### Limits and migration

The examples use preset judgments. No model accuracy or clinical validity claim
is made. Bring your own authorized data, PDF files and service credentials.
The curated-pair importer requires a publication DOI in each metadata file.
PDF extraction can differ from older installations. Verify quotes and page
numbers before reusing comparisons. No research datasets or credentials ship
in the current release ZIPs.
