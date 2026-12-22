# TrialScout Pipeline

English · [简体中文](README.zh-CN.md) · [Sample report](examples/report.md)

> Based on [TrialScout](https://github.com/lahnstrom/trialscout), developed by
> Love Ahnström at Karolinska Institutet. TrialScout Contributors independently
> maintain this extension. No endorsement by the original author or institution is implied.

TrialScout Pipeline helps researchers find publications linked to a registered clinical
trial and compare what the investigators planned with what they reported.
It keeps the candidate list, review decisions, PDF extracts and supporting
quotes in a local workspace.

**Start with one question.** A trial registers four primary outcomes. Its paper
names only one. [See the evidence side by side](examples/report.md#1-primary-outcomes)
or reproduce the report below.

## Run the offline demo

From the repository root, with [uv](https://docs.astral.sh/uv/) and Make installed:

```sh
make demo
```

The first run may download Python (3.12.13 or newer) and locked dependencies.
The demo itself runs locally without Node.js, credentials or model calls.
For a repeat run with uv networking disabled, use `make demo-offline`.

No Make? Run the same demo directly, including in PowerShell:

```sh
uv run --project pipeline --locked --no-dev python scripts/demo.py
```

Each run creates a fresh `workspace/demo/run-*/` directory. Open the **Report**
path printed at the end. Compare the extracted quotes with `article.pdf` in
that run's directory.

| What the example shows | Result |
| --- | --- |
| Primary outcomes | One discrepancy. The paper omits response time, recall score and daily activity from the primary list. |
| Secondary outcomes, definition, measurement, timing and safety | Five judgments of insufficient evidence. Missing details cannot establish agreement. |

The demo imports [fictional discovery output](examples/trial.json), records
a scripted linkage, generates and parses a PDF, checks the quotes in a
[preset assessment](examples/assessment.json), and renders Markdown.
It illustrates the workflow. It does not measure model accuracy.

## Work with your own trial

For live discovery, install Node.js 22.13+ and npm alongside uv. Run these
commands from the root on macOS, Linux or WSL:

```sh
make setup
make doctor
```

Setup installs both locked environments and creates missing local config files.
It preserves existing settings. Use `make config` to create just the templates.
Doctor checks local settings without testing credentials or contacting providers.
Configure only the features you need, then run `make doctor` again.

| Feature | Local configuration |
| --- | --- |
| Discovery | Edit `tool/.env`. Set `LLM_API_KEY`, `SERPER_API_KEY` and confirm `LLM_PROVIDER`, `LLM_BASE_URL` and `LLM_MODEL` for your Responses-compatible service. `PUBMED_API_KEY` is optional. |
| Manual review, PDF extraction and report rendering | No API keys needed for existing local inputs. |
| AI comparison | Edit `pipeline/configs/provider.toml`. Set the Chat Completions base URL, path and model. Set the environment variable named by `api_key_env` (default `TRIAL_PIPELINE_API_KEY`) in your shell. |
| Hosted RegCheck | Separate opt-in [configuration and upload steps](pipeline/README.md#hosted-regcheck-backend). Review the illustrative rubric before use. |

Without Make, run these commands in order:

```sh
uv sync --project pipeline --locked
npm ci --prefix tool
uv run --project pipeline --locked python scripts/settings.py init
uv run --project pipeline --locked python scripts/settings.py check
```

After configuring discovery, replace `YOUR_REGISTRY_ID` with a real ID.
Use a separate workspace for each trial. Online searches and model calls can incur charges.

```sh
uv run --project pipeline --locked trial-pipeline discover YOUR_REGISTRY_ID --workspace workspace/my-trial
uv run --project pipeline --locked trial-pipeline status --workspace workspace/my-trial
```

Discovery supports ClinicalTrials.gov, legacy EU Clinical Trials Register,
DRKS and ChiCTR. WHO ICTRP has a [separate lookup](tool/README.md).
A paper reporting results may still describe a different trial. Review the link
before confirming it, importing a PDF and [generating a comparison](pipeline/docs/quickstart.md).

## Reference and troubleshooting

- **Offline run fails on a fresh machine** — run `make demo` once with access to dependency downloads.
- **Missing keys** — check [discovery settings](tool/.env.example) and [comparison settings](pipeline/configs/provider.example.toml) separately. Python reads the key from the shell.
- **Scanned PDF** — supply a text-readable PDF or run OCR before import.
- **Batch processing** — see the [pipeline guide](pipeline/README.md) and [synthetic CSV format](examples/trials.csv). Replace all example IDs before live queries.
- **Development** — run `make test` after setup. See the [agent workflow](.agents/skills/trialscout-workflow/SKILL.md) for agent-assisted use.

Keep private files under the ignored `workspace/` directory. Discovery and AI
services may receive trial details, abstracts or full text. Hosted comparison
can upload the PDF. Share only authorized material and verify findings against
original sources before drawing research conclusions.

## Credits and license

| Source | Contributions |
| --- | --- |
| Love Ahnström · original TrialScout | Node.js engine, ClinicalTrials.gov, legacy EU and DRKS integrations, PubMed and Google Scholar discovery, model screening, prompts, caches and batch processing |
| TrialScout Contributors · this extension | Changes to the engine, ChiCTR support, separate WHO ICTRP lookup, local corpus search, Python review workflow, PDF extraction, six-dimension comparison, agent Skill, synthetic demo and security checks |

The Git history retains the [upstream base](https://github.com/lahnstrom/trialscout/commit/9bc5fe91d8d7f6597bbc9ae47c120bffc764cdc5)
and earlier commits, including original research datasets and analyses.
The current tree and release ZIPs exclude those materials. Use a release ZIP
if you only need the software. See [NOTICE](NOTICE) and [LICENSE](LICENSE).

## Contributing, releases and citation

Read the [contribution guide](CONTRIBUTING.md), [security policy](SECURITY.md)
and [privacy notes](PRIVACY.md). See the [changelog](CHANGELOG.md) and
[release checklist](docs/RELEASING.md) for package verification.
[GitHub and Zenodo preparation](docs/PUBLISHING.md) covers archiving and citation.

From a clean Git checkout, `make package-skill` writes
`dist/trialscout-workflow.zip`. Extract its single folder into your agent's
skills directory. Follow the bundled `SKILL.md` for first use. Dependencies
and credentials are local to each installation.

For research use, cite [this edition](CITATION.cff) with the exact commit or
release version. For the full workflow, cite both the upstream tool and this extension. Record
the registry retrieval date, search strategies, model identifier, rubric
version and reviewer procedure so others can interpret the results.
