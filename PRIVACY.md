# Data handling in TrialScout

This describes the local software. Your institution, hosting platform,
agent client and external service providers may apply additional policies.

| Action | Data and destination |
| --- | --- |
| Install or update | uv and npm may download runtimes, packages and metadata from external registries. |
| Offline demo | Generates a synthetic PDF, review, extracted text and report locally. After setup use `make demo-offline` to prevent uv downloads. |
| Discovery | Enabled registries, PubMed, Crossref and Serper can receive IDs, titles, queries or citation details. Query generation and screening may send trial metadata and abstracts to the configured model. |
| Local PDF import and review | Stores a copy of the PDF, extracted text, paths, identifiers, reviewer attribution and decisions on disk. Local corpus matches can enter later model requests. |
| AI comparison | Sends registration details, publication metadata, extracted text and instructions to the configured endpoint. Prompts, responses and usage may be saved locally. |
| Hosted RegCheck | Submission uploads registration text, the PDF and comparison dimensions. Account queries and deletion commands contact the hosted service. |
| Agent or handoff | Files opened by an agent may enter its context. A handoff or archive can include evidence and identifiers. Check the recipient and contents first. |

Online calls may cost money. Use authorized material and check provider
retention, training, region and access settings before enabling a service.
Private visibility on a hosted service still involves an upload. Do not use
identifiable patient records in examples, issue reports or public workflows.

## Retention and cleanup

Workspaces persist between runs. Inspect `workspace/`, `pipeline/workspace/`,
`tool/cache/`, `tool/request_cache/`, `tool/out/`, batch outputs and any
custom output paths. An installed Skill can also store local settings under
`.trialscout/runtime/`. Treat these as ordinary local files. Git ignore rules
do not encrypt files or prevent backups.

After preserving records you need, remove selected local workspaces and
caches using your file manager. Review backups and synchronized folders
separately. Local deletion does not remove hosted copies. Follow provider
controls for remote retention. The RegCheck bulk deletion command can affect
the entire account. Review its scope before use.

Only submit fictional examples to CI. Review [security guidance](SECURITY.md)
if a token or research record has already been shared.

## Logs and repository history

Python discovery and retry logs retain the subprocess exit code only. The
Node CLI uses fixed error categories and HTTP status codes for provider
failures. Other progress output and workspaces can still contain trial IDs,
file paths, search terms and evidence. Review them before sharing.

A Git clone includes original public upstream history, including research
records and historical contact information. Current release ZIPs exclude
the Git history. Use the ZIPs for a code-only distribution.
