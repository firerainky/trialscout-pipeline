# End-to-end quickstart

This guide starts with one complete registry trial ID and ends with a reviewed,
six-dimension trial–publication comparison report.

Replace synthetic trial and publication IDs with your own for online use.
Run every command from the `pipeline` directory:

```bash
cd pipeline
```

## 1. Check the local environment

```bash
node --version
uv run python --version
uv run trial-pipeline --help
```

TrialScout itself is the sibling project at `../tool`. Its `.env` must contain
the credentials required by its enabled discovery strategies. Discovery may
make paid external API calls.

## 2. Discover publications for one trial

Use the complete registry identifier. Keep one workspace per trial:

```bash
uv run trial-pipeline discover NCT99000003 \
  --workspace workspace/nct99000003 \
  --trialscout-dir ../tool
```

The command stores TrialScout's input, progress, log, and original JSON below
`workspace/nct99000003/imports/`, then writes normalized trial, publication,
and review records. A repeated command resumes from the stored progress. If the
previous TrialScout row failed, add `--retry-errors`.

For candidate-level model timeouts inside otherwise successful trial rows, use:

```bash
uv run trial-pipeline retry-detections \
  --batch workspace/_batch/my-batch \
  --attempts 3 --timeout 180 --concurrency 3
```

To normalize a TrialScout JSON that already exists without making external
calls, use `convert-trialscout` instead.

### Batch discovery

The single-trial command is convenient for interactive work. To discover
several trials in one TrialScout process, create a CSV with one identifier per
row—not several identifiers in one cell:

```csv
trial_id
NCT99000003
NCT01234567
ChiCTR-ONC-99000001
```

Run:

```bash
uv run trial-pipeline discover-batch \
  --input trials.csv \
  --workspace-root workspace/batch \
  --trialscout-dir ../tool
```

TrialScout receives the whole CSV without `--trial-id` or `--limit`. Batch input,
progress, result CSV, per-row JSON, and logs are retained under
`workspace/batch/_batch/trials/`. Each successful row is imported into its own
workspace:

```text
workspace/batch/
├── _batch/trials/
├── nct99000003/
├── nct01234567/
└── chictr-onc-99000001/
```

If individual rows fail, successful workspaces are still imported and the
command returns exit code 1 with a per-trial JSON summary. Retry only failed
TrialScout rows with:

```bash
uv run trial-pipeline discover-batch \
  --input trials.csv \
  --workspace-root workspace/batch \
  --trialscout-dir ../tool \
  --retry-errors
```

The input is copied into the durable batch directory. Reusing the same batch
name with different CSV content is rejected because the existing progress is
indexed by row. Use `--batch-name new-name` to intentionally start a new batch.
Human review, PDF import, and comparison then proceed within each per-trial
workspace using the commands below.

## 3. Prepare searches that require a person

Generate database-specific, copyable suggestions for sources that cannot be
queried automatically:

```bash
uv run trial-pipeline search prepare \
  --workspace workspace/nct99000003

uv run trial-pipeline search show \
  --workspace workspace/nct99000003 \
  --pending
```

After executing a suggestion in the named database, record the exact search:

```bash
uv run trial-pipeline search record \
  cnki-01-trial-identifier \
  --workspace workspace/nct99000003 \
  --searched-by "Reviewer A" \
  --result-count 8
```

Add a useful result to the same review queue as automatically discovered
publications:

```bash
uv run trial-pipeline search add-publication \
  cnki-01-trial-identifier \
  --workspace workspace/nct99000003 \
  --title "Publication title" \
  --year 2020 \
  --doi 10.1000/example \
  --added-by "Reviewer A"
```

The status output reports `MANUAL_SEARCH_REQUIRED`, `SEARCH_IN_PROGRESS`, or
`SEARCH_COMPLETE` independently of each publication candidate's review stage.

## 4. Inspect status and review candidates

```bash
uv run trial-pipeline status --workspace workspace/nct99000003
```

The JSON output contains a stage, next action, and `suggested_commands` for
each actionable candidate. By default, low-priority candidates classified as
unlikely to contain results are hidden; add `--all` to inspect them.

Show a candidate before deciding:

```bash
uv run trial-pipeline review show \
  nct99000003__pmid-99000006 \
  --workspace workspace/nct99000003
```

The output includes the trial and publication metadata, abstract, detection
reason, and PubMed/PMC/DOI links when available. Open the source article and
verify the relationship manually.

Record the decision interactively:

```bash
uv run trial-pipeline review decide \
  nct99000003__pmid-99000006 \
  --workspace workspace/nct99000003
```

Use:

- `CONFIRMED` only when the evidence supports the link.
- `REJECTED` when it is a different trial or otherwise not a valid link.
- `UNCERTAIN` when the available evidence is insufficient.

A confirmed publication also needs a relationship. Primary, secondary, and
follow-up results can enter comparison. Protocols, statistical analysis plans,
and other non-results relationships remain recorded but are not compared.

## 5. Import full text

Download the confirmed publication PDF through a lawful source, then import it:

```bash
uv run trial-pipeline publication import-pdf \
  pmid-99000006 \
  --pdf /absolute/path/to/article.pdf \
  --workspace workspace/nct99000003
```

The command preserves page boundaries and reports `OK`, `PARTIAL`, or
`OCR_REQUIRED`. Comparison accepts `OK` and `PARTIAL`. If OCR is required,
produce a corrected PDF and explicitly replace the workspace copy:

```bash
uv run trial-pipeline publication import-pdf \
  pmid-99000006 \
  --pdf /absolute/path/to/ocr-corrected-article.pdf \
  --workspace workspace/nct99000003 \
  --replace
```

Without `--replace`, a different existing PDF cannot be overwritten.

## 6. Configure the comparison provider

```bash
cp configs/provider.example.toml configs/provider.toml
export TRIAL_PIPELINE_API_KEY="your-real-key"
```

Edit `configs/provider.toml` to select the HTTPS base URL, model, API-key
environment-variable name, and structured-output mode. The TOML file stores the
environment-variable name, never the secret value.

## 7. Run comparison and produce the report

```bash
uv run trial-pipeline comparison run-ai \
  nct99000003__pmid-99000006 \
  --workspace workspace/nct99000003 \
  --config configs/provider.toml
```

The command prepares the model input, calls the configured provider, stores the
raw response and token usage, validates all six dimensions and their verbatim
evidence, writes `comparison.json`, and generates `report.md`.

It refuses to call the provider when a comparison already exists. This prevents
an accidental rerun from spending tokens or replacing a judgment. To regenerate
only the deterministic Markdown view, run:

```bash
uv run trial-pipeline comparison report \
  nct99000003__pmid-99000006 \
  --workspace workspace/nct99000003
```

## 8. Confirm completion

```bash
uv run trial-pipeline status --workspace workspace/nct99000003
```

The reviewed pair is complete when its stage is `COMPLETE` and its next action
is `NONE`.

## Artifact map

```text
workspace/<trial>/
├── imports/trialscout/<trial-key>/
├── searches/
│   ├── plan.json
│   ├── plan.md
│   ├── executions.jsonl
│   └── manual-candidates.jsonl
├── trials/<trial-key>/registration.json
├── publications/<publication-key>/
│   ├── publication.json
│   ├── fulltext.pdf
│   └── fulltext.json
├── reviews/<review-key>/review.json
└── comparisons/<review-key>/
    ├── input.json
    ├── prompt.md
    ├── response-schema.json
    ├── provider-response.json
    ├── provider-usage.json
    ├── comparison.json
    └── report.md
```

## Common failures

- `credential environment variable is not set`: export the variable named by
  `api_key_env` in the provider configuration.
- `OCR_REQUIRED`: OCR the source and import the corrected PDF with `--replace`.
- `evidence was not found`: the model paraphrased or combined evidence; inspect
  `provider-response.json`, correct the provider or prompt behavior, and rerun.
- `refusing to overwrite`: the workspace already contains different source or
  assessment content. Inspect it instead of deleting or replacing it blindly.
- For a full traceback during diagnosis, prefix the failing command with
  `TRIAL_PIPELINE_DEBUG=1`.
