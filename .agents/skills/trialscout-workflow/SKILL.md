---
name: trialscout-workflow
description: Operate the TrialScout CLI to discover publications by clinical trial registration ID, inspect or reconcile candidate and review counts, record linkage decisions, and generate registration-versus-publication reports. Use for TrialScout workspaces and runs.
---

# TrialScout workflow

## Locate and check the runtime

The installable ZIP contains the TrialScout CLI in `runtime/` next to this `SKILL.md`. Use that directory as the source for first-run setup. Identify the active project root or use the project directory specified by the user. If neither is available, ask which project to use. On first setup, copy the bundled `runtime/` into `<project>/.trialscout/runtime/` and install dependencies there. Reuse an existing project runtime after verifying `pipeline/pyproject.toml` and `tool/src/runner/live.js`; preserve its credentials and settings when updating. Keep `.trialscout/` out of version control because it may contain local credentials. In a developer checkout without bundled `runtime/`, use the enclosing TrialScout source root if it is the active project.

Run commands with the project runtime as the shell working directory. Use absolute paths for the user's workspaces, PDFs, and CSV inputs so paths resolve against the active project. Default a fresh trial workspace to `<project>/workspace/<trial-key>` if the user does not specify one. Follow the active platform's shell syntax.

### First-run setup and checks

1. Check `uv --version`. The Python project requires Python 3.12.13 or newer and `uv` can obtain a compatible Python if needed. For discovery or detection retries, also check `node --version` (22.13 or newer) and `npm --version`. If a system tool is missing, report which one and use the platform's installation method if the user has authorized it.
2. For Python setup, run `uv sync --project pipeline --locked --no-dev` with the default project virtual-environment path (`pipeline/.venv`; clear any inherited `UV_PROJECT_ENVIRONMENT` override for these commands). Verify with `uv run --project pipeline --locked --no-dev trial-pipeline --help`. Use that same CLI prefix for the subcommands below.
3. For Node-based work, install the locked dependencies once with `npm ci --prefix tool --omit=dev`. Verify with `node src/runner/live.js --help` from `tool/`. A status check, PDF import, or existing report render only needs the Python environment. Reuse working environments.
4. Before online discovery, configure the recipient's own credentials locally using `tool/.env.example` and `tool/README.md`. Use a Responses-compatible LLM provider and configure Serper for Google Scholar. Before AI comparison, use a local copy of `pipeline/configs/provider.example.toml` and its configured API-key environment variable. Keep real keys out of chat, CLI arguments, and shared artifacts. The help checks make no registry or model requests.

For an offline installation check, import the bundled fictional record with
`uv run --project pipeline --locked --no-dev trial-pipeline convert-trialscout --input pipeline/tests/fixtures/trialscout_live_payload.json --output-dir <fresh-demo-workspace>`.
Expect one pending candidate. Keep this workspace separate from actual trials and never submit the placeholder identifiers to online services. Review the bundled `PRIVACY.md` and `SECURITY.md` before processing real inputs.

Use the workspace the user identifies. When multiple workspaces exist for a trial, verify which run or review history the user wants. For a fresh discovery run, use a new workspace unless the goal is to resume an existing run. Reusing a workspace can retain earlier review decisions and candidates. Use `pipeline/docs/quickstart.md` for the end-to-end procedure and `pipeline/README.md` for model configuration, corpus management, batch recovery, and handoff.

## Find publications

- For one trial, run `discover <trial-id> --workspace <workspace>`. For a CSV, use `discover-batch --input <csv> --workspace-root <root>`. Reuse the batch name and input when resuming. Discovery can call external services and incur charges.
- The main discovery route handles ClinicalTrials.gov, legacy EU Clinical Trials Register (EudraCT), DRKS, and ChiCTR. WHO ICTRP has a separate registration lookup documented in `tool/README.md`. Its output alone does not perform publication discovery.
- Discovery creates trial, publication, and pending review records from the search and model screening. The model's result-detection label is separate from the recorded trial–publication linkage decision. If failed classifications matter, distinguish them from negative classifications and consult `retry-detections --help` for eligible batch runs.

## Check status and reconcile counts

- Run `status --workspace <workspace>`. Add `--all` to include low-priority pending candidates hidden by default. Read `suggested_commands` as next-action hints and adjust relative paths and the CLI prefix to the current working directory.
- To answer how many papers a particular run found, inspect that run's `imports/trialscout/<trial-key>/trial_publications.csv`. Count data rows and distinct `publication_id` values. The `status` total comes from `reviews/*/review.json` and can include earlier or manually added records.
- If counts differ, compare publication ID sets and report the overlap and records unique to each source. Inspect the discovery log and import errors if the current CSV contains candidates absent from the review queue. Preserve existing review records while diagnosing.
- For sources that require manual search, use `search prepare` and `search show` to generate queries, then record the completed searches and any candidates found with `search record` and `search add-publication`.

## Review and compare

- Inspect the registration, abstract, metadata, and original links with `review show <review-key> --workspace <workspace>`. Record a linkage decision only when asked. For model-assisted review, check the source evidence, use `UNCERTAIN` when evidence is insufficient, and identify the model in the reviewer field.
- Use `review decide <review-key> --workspace <workspace> --decision <decision> --reviewer <reviewer> --evidence <summary>`. Decisions are `CONFIRMED`, `REJECTED`, and `UNCERTAIN`. A confirmation also requires `--relationship`. Only confirmed primary, secondary, or follow-up results qualify for a comparison.
- For an eligible candidate, import an available full-text PDF with `publication import-pdf <publication-key> --pdf <path> --workspace <workspace>`. If the PDF is missing or requires OCR, report the specific blocker. Check `status` for the next action.
- To generate a new comparison, use `comparison run-ai <review-key> --workspace <workspace> --config pipeline/configs/provider.toml` with a configured provider and authorization to send the inputs. If a stored comparison already exists, `comparison report <review-key> --workspace <workspace>` can regenerate the Markdown without a model call. Verify the resulting `comparisons/<review-key>/report.md` and link it in the response.
