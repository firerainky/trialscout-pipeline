# Trial-publication pipeline

Normalize TrialScout output, review candidate trial-publication links, and prepare
confirmed results publications for multidimensional comparison.

For a complete new-workspace walkthrough, see
[`docs/quickstart.md`](docs/quickstart.md).

## Development checks

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest
```

Expected command failures are printed as a concise `error: ...` message and
return exit code 1. To diagnose an unexpected local problem with the complete
Python traceback, prefix the command with `TRIAL_PIPELINE_DEBUG=1`.

## Import a TrialScout result

For multiple trials, create a CSV with one complete identifier per row:

```csv
trial_id
NCT99000003
ChiCTR-ONC-99000001
```

Then run one resumable TrialScout batch and create a separate workspace for
each trial:

```bash
uv run trial-pipeline discover-batch \
  --input trials.csv \
  --workspace-root workspace/batch \
  --trialscout-dir ../tool
```

To search both the ordinary online sources and a previously imported user PDF
corpus, add `--user-corpus`:

```bash
uv run trial-pipeline discover-batch \
  --input trials.csv \
  --workspace-root workspace/batch-with-user-papers \
  --trialscout-dir ../tool \
  --registration-source csv \
  --user-corpus workspace/user-corpus \
  --user-corpus-top-k 5
```

Discovery remains trial-first. For every trial, TrialScout runs its configured
registry-link, PubMed, model-generated PubMed, and Google Scholar strategies,
then adds the highest-scoring papers from the local corpus. All candidates enter
the same identifier deduplication and results-detection stage. PubMed candidates
use their abstracts; local candidates use extracted PDF text. Local papers have
stable `local:<paper-key>` identifiers and retain `user_corpus` provenance.

Each run also writes `trial_publications.csv`, with one row per trial-candidate
pair. Local rows include their title, result decision and reason, stable
`publication_id`, and corpus-relative `local_pdf_path`. This detailed file is
the reader-facing companion to the compact trial-level `results.csv`.

Shared batch artifacts are stored under
`workspace/batch/_batch/<input-name>/`; normalized trial workspaces are stored
as siblings such as `workspace/batch/nct99000003/`. A partial batch prints every
trial's status and exits with code 1 without discarding successful imports. Run
the same command with `--retry-errors` to retry only TrialScout rows previously
recorded as errors. The staged input is immutable for a batch name; use
`--batch-name` when intentionally starting a different batch from a changed
CSV.

If the trial row completed but individual publication-result classifications
timed out, retry only those candidates without repeating publication discovery:

```bash
uv run trial-pipeline retry-detections \
  --batch workspace/batch/_batch/my-batch \
  --attempts 3 \
  --timeout 180 \
  --concurrency 3
```

The command creates a timestamped backup, retries only candidates whose
`detection_success` is false, atomically rebuilds both result CSVs, and
reimports the updated JSON payloads into the per-trial workspaces.

Run TrialScout for one complete registry ID and immediately import the result:

```bash
uv run trial-pipeline discover NCT99000003 \
  --workspace workspace/nct99000003 \
  --trialscout-dir ../tool
```

This invokes the Node.js TrialScout project, so its provider credentials must
already be configured in `../tool/.env` and the run may make paid external API
calls. The original TrialScout JSON, CSV progress, and log are retained under
`workspace/nct99000003/imports/trialscout/nct99000003/`. A repeat invocation
uses the same progress file; add `--retry-errors` when a prior row was recorded
as failed. Human confirmation is still required before comparison.

The Node workflow uses one Responses API model for PubMed query generation and
trial-results detection. Configure `LLM_PROVIDER`, `LLM_API_KEY`,
`LLM_BASE_URL`, and `LLM_MODEL` in `../tool/.env`. Switching provider or model
automatically selects a separate model-result cache namespace.

To import an existing TrialScout JSON without running external services:

```bash
uv run trial-pipeline convert-trialscout \
  --input tests/fixtures/trialscout_live_payload.json \
  --output-dir workspace/review-demo
```

This writes normalized trial and publication JSON files and creates one pending
human-review record for every discovered candidate link. Re-importing the same
payload preserves completed reviews.

## Prepare and record manual database searches

Some bibliographic databases cannot be queried programmatically. Generate an
auditable search plan from the normalized trial registration instead of trying
to scrape those services:

```bash
uv run trial-pipeline search prepare \
  --workspace workspace/review-demo
```

The command writes `searches/plan.json` and a copyable `searches/plan.md` for
PubMed, Google Scholar, Embase, Web of Science, CNKI, and Wanfang. Suggestions
progress from exact registry identifiers and titles to broader investigator,
condition, intervention, and organization combinations. Database syntax is
rendered deterministically; no model-generated field names are trusted.

Generate a plan for selected databases by repeating `--database`:

```bash
uv run trial-pipeline search prepare \
  --workspace workspace/review-demo \
  --database cnki \
  --database wanfang
```

Inspect pending searches for one database:

```bash
uv run trial-pipeline search show \
  --workspace workspace/review-demo \
  --database cnki \
  --pending
```

After running a query manually, record the exact execution and result count:

```bash
uv run trial-pipeline search record \
  cnki-01-trial-identifier \
  --workspace workspace/review-demo \
  --searched-by "Reviewer A" \
  --result-count 12
```

Use `--executed-query` if the query was changed before execution. A deliberately
omitted search must be recorded with `--status skipped --skip-reason "..."`.
Suggestions are not treated as evidence that a database was searched;
executions are retained in `searches/executions.jsonl`.

Add a manually found publication to the ordinary human-review queue:

```bash
uv run trial-pipeline search add-publication \
  cnki-01-trial-identifier \
  --workspace workspace/review-demo \
  --title "Publication title" \
  --year 2020 \
  --doi 10.1000/example \
  --added-by "Reviewer A" \
  --url "https://example.org/article"
```

`--pmid` and `--doi` are optional. A title-only record receives a stable local
identifier derived from its title, year, and source URL. If the PMID or DOI is
already present, the existing publication is reused and the manual discovery
method is merged into its review rather than creating a duplicate. Every added
candidate is also recorded in `searches/manual-candidates.jsonl`.

## Import the curated PRIMARY_FIDELITY corpus

Supply your own curated pairs, one folder per trial. Each folder needs an
`01_registry/` export, one PDF under `02_primary_publication/`, and a
`03_metadata/metadata.json` containing `registry_id` and `publication_doi`.
Only use independently confirmed primary pairs. The importer contacts Crossref.

```bash
uv run trial-pipeline import-primary-fidelity \
  --input ../raw/PRIMARY_FIDELITY \
  --workspace-root workspace/primary-fidelity
```

The importer normalizes the heterogeneous registry exports, verifies each
curated publication DOI against the supplied PDF, retrieves and caches Crossref
metadata, records the supplied human linkage as confirmed primary results, and
extracts page-aware full text. The original corpus remains unchanged. Crossref
responses are retained below
`workspace/primary-fidelity/_imports/primary-fidelity/crossref/`, so repeating
the command is deterministic and does not require another metadata request.

Each review also records TrialScout's result-detection state:

- `LIKELY_RESULTS`: successful detection classified the candidate as reporting
  trial results; shown with high priority.
- `NOT_RESULTS`: successful detection classified the candidate as not reporting
  results; retained with low priority.
- `NOT_EVALUATED`: no detection result was available; retained as a fallback.
- `EVALUATION_FAILED`: detection failed; retained as a fallback with the error.

The AI classification only prioritizes the queue. It never replaces the human
link decision.

## Review a candidate publication

List the review queue:

```bash
uv run trial-pipeline review list --workspace workspace/review-demo
```

By default, the list shows the actionable queue: likely results plus candidates
whose detection was missing or failed. Candidates with a completed human decision
remain visible even if AI assigned low priority. Low-priority candidates are not
deleted:

```bash
uv run trial-pipeline review list \
  --workspace workspace/review-demo \
  --queue all

uv run trial-pipeline review list \
  --workspace workspace/review-demo \
  --queue low
```

Display the trial and publication side by side:

```bash
uv run trial-pipeline review show \
  chictr-onc-99000001__pmid-99000001 \
  --workspace workspace/review-demo
```

The publication section includes normalized identifiers and direct PubMed, PMC,
and DOI links when those identifiers are available. These links support the
human decision; they do not change or confirm the review automatically.

Record a decision interactively:

```bash
uv run trial-pipeline review decide \
  chictr-onc-99000001__pmid-99000001 \
  --workspace workspace/review-demo
```

The decision is `CONFIRMED`, `REJECTED`, or `UNCERTAIN`. A confirmed link also
requires a publication relationship. Only confirmed primary, secondary, or
follow-up results publications are eligible for the later comparison stage;
protocols and statistical analysis plans remain linked but are not compared as
results reports.

## Inspect workflow status

Show each actionable candidate's current stage and next action:

```bash
uv run trial-pipeline status --workspace workspace/review-demo
```

The status distinguishes link review, missing or unusable full text, readiness
for comparison, a missing report, and completion. Add `--all` to include pending
low-priority candidates. Each candidate also includes copyable
`suggested_commands` for its next action. Commands that require a local PDF use
an obvious placeholder path that must be replaced first. Status is read-only and
does not run models or modify workspace artifacts.

## Import publication full text

After confirming a results publication, import its PDF using the publication
storage key shown by the review command:

```bash
uv run trial-pipeline publication import-pdf \
  pmid-99000001 \
  --pdf /absolute/path/to/paper.pdf \
  --workspace workspace/review-demo
```

The command copies the source to `publications/<publication-key>/fulltext.pdf`
and writes page-aware extracted text to `fulltext.json`. Its status is `OK`,
`PARTIAL`, or `OCR_REQUIRED`. A different PDF cannot silently replace an
existing one. Comparison requires a confirmed results link and `OK` or
`PARTIAL` extracted full text.

If the imported file requires OCR, create a corrected PDF and replace it
explicitly:

```bash
uv run trial-pipeline publication import-pdf \
  pmid-99000001 \
  --pdf /absolute/path/to/ocr-corrected-paper.pdf \
  --workspace workspace/review-demo \
  --replace
```

Without `--replace`, a different existing PDF remains protected from
overwriting. The replacement is performed only after the new PDF has been
opened and extracted successfully.

## Import a user-supplied PDF corpus

Import every PDF below a directory into a non-destructive, deduplicated corpus:

```bash
uv run trial-pipeline corpus import \
  --input /absolute/path/to/user-papers \
  --output workspace/user-corpus
```

The importer groups byte-identical files by SHA-256, keeps every original source
path in `manifest.json`, copies one canonical PDF per unique paper, extracts
page-aware full text, records OCR/partial-extraction status, and detects explicit
trial registry identifiers in the extracted text. Source directories are never
modified. Re-running the same import is safe and deterministic; a different PDF
cannot silently overwrite an existing corpus paper.

The corpus also contains `local_papers.csv`. It maps every stable
`local:<paper-key>` publication ID to a title and relative PDF/full-text path.
To add this catalog to a corpus imported by an older version, run:

```bash
uv run trial-pipeline corpus catalog --corpus workspace/user-corpus
```

After discovery, create a self-contained directory that can be copied to
another computer:

```bash
uv run trial-pipeline handoff \
  --results workspace/batch/_batch/trials/results.csv \
  --trial-publications workspace/batch/_batch/trials/trial_publications.csv \
  --corpus workspace/user-corpus \
  --output workspace/handoff
```

The recipient starts with `trial_publications.csv`; every local row points to a
PDF under `local_corpus/`. The same `publication_id` can be joined to
`local_papers.csv`. All paths inside the handoff package are relative, so the
directory may be moved or archived without breaking links.

Match the imported papers against a trial registry CSV:

```bash
uv run trial-pipeline corpus match \
  --corpus workspace/user-corpus \
  --trials /absolute/path/to/trials.csv \
  --output workspace/user-corpus-matches \
  --config configs/provider.toml
```

The matcher first searches the complete paper text for every known registry ID.
Papers without a direct identifier are ranked using intervention, biomaterial,
sample-size, and study-design signals; the top candidates are then verified by a
structured-output model. Per-paper results make the run resumable. Combined JSON
and UTF-8 CSV files retain candidates, supporting excerpts, conflicts, confidence,
and failures for human review.

`corpus match` is a reverse-linkage diagnostic (`paper -> trial`) and is not the
main TrialScout discovery entry point. Use `discover` or `discover-batch` with
`--user-corpus` for the primary trial-first workflow that includes PubMed.

## Six-dimension comparison contract

Every completed comparison contains exactly these dimensions in a fixed order:

1. Primary outcomes
2. Secondary outcomes
3. Outcome definition / operationalisation
4. Measurement method / instrument
5. Outcome time frame
6. Harms / safety outcomes

Each dimension records a `CONSISTENT`, `DISCREPANCY`, or
`INSUFFICIENT_EVIDENCE` verdict, a rationale, evidence excerpts, and optional
confidence. Providers such as RegCheck that do not return confidence leave it
unset rather than inventing a value.
A substantive verdict requires evidence from both the registration and the
publication. Source hashes and sealed-run metadata are intentionally outside
this initial comparison contract.

Prepare a self-contained input, prompt, and response JSON Schema:

```bash
uv run trial-pipeline comparison prepare \
  chictr-onc-99000001__pmid-99000001 \
  --workspace workspace/review-demo
```

The generated files are stored under
`comparisons/<review-key>/input.json`, `prompt.md`, and
`response-schema.json`. They are provider-independent and can be supplied to a
human assessor or a structured-output model.

### Hosted RegCheck backend

The default rubric is an illustrative example. Supply your reviewed six-row
CSV with `--rubric` at preparation time. Submission sends a PDF and registration
to a third party.

RegCheck is an additional comparison backend; it does not overwrite the local
`run-ai` result. Copy the example configuration and export the credential named
inside it:

```bash
cp configs/regcheck.example.toml configs/regcheck.toml
export REGCHECK_API_KEY="your-real-key"
```

Prepare the isolated registration document, paper reference, six-dimension
materiality rubric, and hash manifest before making an external request:

```bash
uv run trial-pipeline comparison regcheck prepare \
  chictr-onc-99000001__pmid-99000001 \
  --workspace workspace/review-demo
```

Inspect `comparisons/<review-key>/regcheck/registration.txt` if desired, then
submit exactly once and save the returned task ID:

```bash
uv run trial-pipeline comparison regcheck submit \
  chictr-onc-99000001__pmid-99000001 \
  --workspace workspace/review-demo \
  --config configs/regcheck.toml
```

Poll once and, after success, import the provider report into the common
six-dimension model:

```bash
uv run trial-pipeline comparison regcheck collect \
  chictr-onc-99000001__pmid-99000001 \
  --workspace workspace/review-demo \
  --config configs/regcheck.toml
```

If a submission connection fails before a task ID is received, the pipeline
records `submission-uncertain.json` and refuses to POST again. Use
`check-account` to inspect owned reports, then recover a discovered task with
`collect --task-id <TASK_UUID>`. This avoids duplicate paid tasks.

For a batch, save or fetch an account snapshot and reconcile it with local task
IDs before retrying anything:

```bash
uv run trial-pipeline comparison regcheck reconcile \
  --workspace-root workspace/primary-fidelity \
  --account-snapshot /tmp/regcheck-account.json
```

Alternatively, pass `--config configs/regcheck.toml` instead of
`--account-snapshot` to fetch and retain a fresh snapshot automatically.
Reconciliation is read-only with respect to RegCheck: it either recovers a
uniquely identifiable task ID, marks a request `SAFE_TO_RETRY`, or leaves it as
`NEEDS_MANUAL_MATCH`. Original intent and failure artifacts remain unchanged.

Only explicitly reconciled failures can be retried:

```bash
uv run trial-pipeline comparison regcheck run-batch submit \
  --workspace-root workspace/primary-fidelity \
  --config configs/regcheck.toml \
  --reconciled-only
```

Every uploaded file now uses its review key as the remote filename, making new
uncertain tasks identifiable in the account listing. Batch progress is printed
to standard error after each pair while the final machine-readable summary
remains on standard output. Use `--delay-seconds` to adjust the default
three-second pause between submissions.

To permanently remove every remote report from the configured account:

```bash
uv run trial-pipeline comparison regcheck delete-all \
  --config configs/regcheck.toml \
  --confirm-delete-all
```

This deletes only remote RegCheck reports. It does not remove local workspace
artifacts.

For a per-trial workspace root, run each resumable phase separately:

```bash
uv run trial-pipeline comparison regcheck run-batch prepare \
  --workspace-root workspace/primary-fidelity
uv run trial-pipeline comparison regcheck run-batch submit \
  --workspace-root workspace/primary-fidelity \
  --config configs/regcheck.toml
uv run trial-pipeline comparison regcheck run-batch collect \
  --workspace-root workspace/primary-fidelity \
  --config configs/regcheck.toml
```

RegCheck artifacts remain below `comparisons/<review-key>/regcheck/`, including
the original provider report, converted `comparison.json`, and `report.md`.

After saving the returned JSON, validate and import it:

```bash
uv run trial-pipeline comparison import-result \
  chictr-onc-99000001__pmid-99000001 \
  --workspace workspace/review-demo \
  --result /absolute/path/to/response.json \
  --method ai-assisted \
  --assessor model-or-reviewer-name
```

The importer rejects missing or reordered dimensions and evidence quotations
that cannot be found in the prepared registration or publication input. It then
writes `comparisons/<review-key>/comparison.json` without overwriting a
different existing judgment.

## Run an OpenAI-compatible model

Create a local provider configuration from
`configs/provider.example.toml`. The configuration contains only the API key's
environment-variable name, never the credential itself:

```bash
cp configs/provider.example.toml configs/provider.toml
export TRIAL_PIPELINE_API_KEY="your-real-key"
```

Set the provider URL, model, and structured-output mode in the copied TOML file,
then run:

```bash
uv run trial-pipeline comparison run-ai \
  chictr-onc-99000001__pmid-99000001 \
  --workspace workspace/review-demo \
  --config configs/provider.toml
```

The provider must implement the OpenAI-compatible `/chat/completions` request
and return JSON content. Use `json_schema` when supported and `json_object`
otherwise. In `json_object` mode, the response schema is appended to the model
prompt because the API only guarantees valid JSON, not adherence to a supplied
schema. Remote endpoints must use HTTPS; local HTTP endpoints such as Ollama on
`127.0.0.1` are allowed and may leave `api_key_env` empty.

The command validates the returned schema and evidence before writing
`comparison.json`, then automatically renders `report.md`. It also saves the
provider response and token usage, but never writes the API key. An existing
comparison is checked before the network request so an accidental rerun cannot
spend tokens and overwrite it.
The provider response and usage are saved before schema and evidence validation,
so a rejected model response remains available for diagnosis without another API
call.

## Render a comparison report

Turn a stored structured comparison into a human-readable Markdown report:

```bash
uv run trial-pipeline comparison report \
  chictr-onc-99000001__pmid-99000001 \
  --workspace workspace/review-demo
```

This writes `comparisons/<review-key>/report.md`, including pair identity,
assessment metadata, verdict counts, and the rationale and evidence for all six
dimensions. The report is a deterministic view of `comparison.json`; regenerate
it instead of editing it by hand.
