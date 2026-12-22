# TrialScout — Tool

Node.js tool for automated clinical trial publication discovery and results detection.

## Prerequisites

- **Node.js** v22.13+ (uses ES modules)
- **OpenAI-compatible Responses API key** — for LLM query generation and results detection
- **Serper.dev API key** — for Google Scholar publication discovery
- **NCBI API key** (optional) — for higher PubMed rate limits

## Setup

From the repository root, `make setup` installs both runtimes’ dependencies and creates missing configuration files. For Node alone, run these commands in `tool/`.

```bash
npm ci
[ -e .env ] || cp .env.example .env
# Add your API keys to .env
```

Use one Responses API model for query generation and results detection. For
DeepSeek:

```dotenv
LLM_PROVIDER=deepseek
LLM_API_KEY=your_deepseek_api_key
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-flash
```

For Alibaba Cloud Model Studio in Beijing:

```dotenv
LLM_PROVIDER=bailian
LLM_API_KEY=your_dashscope_api_key
LLM_BASE_URL=https://WorkspaceId.cn-beijing.maas.aliyuncs.com/compatible-mode/v1
LLM_MODEL=qwen3.7-plus
```

Replace `WorkspaceId` and select a Responses-compatible model enabled in the
same region as the API key. Starting a run with a different provider or model
requires a new progress/output directory; model caches are isolated
automatically.

## Three modes of operation

### 1. REST API (`src/runner/server.js`)

Local development only. The API accepts local callers and same-origin requests. It has no authentication.

```bash
node src/runner/server.js
# Starts on http://127.0.0.1:3001
```

**Endpoints:**

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/trials/:trialId` | Fetch trial metadata from registry |
| `GET` | `/api/publications/:trialId` | Discover publications for a trial |
| `GET` | `/api/results/:trialId/:pmid` | Detect if a publication contains trial results |

Query parameters for `/api/publications` and `/api/results`:
- `model` — must equal the model configured by `LLM_MODEL`
- `reasoning` — provider-supported effort such as `low`, `high`, or `max`

### 2. Live CLI (`src/runner/live.js`)

Process a CSV file of trials sequentially in real-time.

```bash
node src/runner/live.js --input <file.csv> [options]
```

By default, live mode builds the registration object directly from each CSV
row and does not request any trial registry website. The input may identify a
trial with `Registry ID(s)`, `registry ID`, `nct_id`, or `trial_id`. Use
`--registration-source registry` only when registry fetching is explicitly
needed.

The CSV in `examples/` contains synthetic data. For live discovery, supply your own CSV instead:

```bash
node src/runner/live.js --input ../workspace/trials.csv
```

Run one selected trial or a small sample:

```bash
node src/runner/live.js --input ../workspace/trials.csv --trial-id ChiCTR9900000001
node src/runner/live.js --input ../workspace/trials.csv --limit 5
```

**Flags:**

| Flag | Description |
|------|-------------|
| `--input <file>` | Input CSV with trial IDs and trial metadata (required) |
| `--registration-source <csv\|registry>` | Registration source (default: `csv`) |
| `--output-csv <file>` | Output summary CSV |
| `--json-dir <dir>` | Directory for per-trial JSON output |
| `--progress <file>` | Progress tracking file (for resuming) |
| `--delimiter <char>` | CSV delimiter (default: `,`) |
| `--trial-id <id>` | Process only one matching registry ID |
| `--limit <number>` | Process at most this many matching, pending rows |
| `--retry-errors` | Re-process rows that previously errored |
| `--validation-run` | Validation mode with date filtering |

Candidate-level result-detection failures in completed rows can be retried with
`src/runner/retry-detections.js`. It accepts `--batch`, `--attempts`,
`--timeout`, and `--concurrency`, creates a timestamped backup, and atomically
rebuilds the batch JSON and CSV outputs.

`PUBMED_API_KEY` is optional. Without it, TrialScout uses a conservative
single-request queue suitable for NCBI's lower unauthenticated rate limit.

### WHO ICTRP registration lookup

Fetch and parse one registration from WHO's aggregated ICTRP record:

```bash
node src/registry/who-ictrp.js ChiCTR9900000001
node src/registry/who-ictrp.js 'CTRI/2099/01/000001'
```

The command saves a parsed JSON file under `out/who-ictrp/`. The parser also
supports locally downloaded WHO HTML pages and XML exports. Parsed objects omit
contact email, telephone, address, and ethics contact fields while retaining
the scientific investigator name and affiliation signals used for publication
matching. WHO does not currently offer unrestricted crawling, so use the
online command for individual records and prefer a WHO XML/CSV export for bulk
processing.

### 3. Batch (`src/runner/batch/index.js`)

Process large datasets through bounded-concurrency Responses API requests.

```bash
node src/runner/batch/index.js --input <file.csv> [options]
```

Runs an 11-stage pipeline:
1. **Prep** — Fetch trial registrations
2. **Query Gen Upload/Poll/Process** — Generate PubMed search queries via the configured LLM
3. **Pub Discovery** — Execute all publication discovery strategies
4. **Result Gen Preparation/Upload/Poll/Process** — Detect results via the configured LLM
5. **Finalize** — Produce output files
6. **Cost Calculation** — Compute API costs

Additional flag: `--step-by-step` to pause between stages.

## Source layout

```
src/
├── discovery/
│   ├── registration.js              # Registry type detection + trial data fetch
│   ├── results.js                   # LLM-based results detection
│   └── publication/
│       ├── index.js                 # Strategy orchestration & deduplication
│       └── strategies/
│           ├── linked-at-registration.js   # Publications linked in registry
│           ├── pubmed-naive.js             # Basic PubMed title/ID search
│           ├── google-scholar.js           # Google Scholar via Serper.dev
│           ├── pubmed-gpt-v1-batch.js      # GPT query gen (batch)
│           ├── pubmed-gpt-v1-live.js       # GPT query gen (live)
│           ├── pubmed-gpt-v2-batch.js      # Enhanced multi-query (batch)
│           ├── pubmed-gpt-v2-live.js       # Enhanced multi-query (live)
│           ├── constants.js
│           └── utils.js
├── registry/
│   ├── ctgov.js         # ClinicalTrials.gov API
│   ├── euctr.js         # EU Clinical Trials Register
│   ├── who-ictrp.js     # WHO ICTRP aggregated registry records
│   ├── drks.js          # German Clinical Trials Register (DRKS)
│   └── utils.js         # Registry type detection
├── runner/
│   ├── server.js        # Koa.js REST API
│   ├── live.js          # Live processing CLI
│   └── batch/
│       ├── index.js     # 11-stage state machine
│       ├── stages/      # Individual stage implementations
│       └── utils/       # CLI parsing, constants, I/O, progress
├── utils/
│   ├── cache.js         # File-based cache with TTL
│   ├── utils.js         # Logging, retryAsync, rate limiting
│   ├── pubmed_utils.js  # PubMed XML parsing
│   └── server_utils.js  # Server-specific cache utilities
└── scripts/             # Misc utility scripts
```

## Publication discovery strategies

| # | Strategy | Source | Mode |
|---|----------|--------|------|
| 1 | `linked_at_registration` | Publications already linked in the trial registry | Both |
| 2 | `pubmed_naive` | PubMed search by trial ID, investigator, dates | Both |
| 3 | `google_scholar` | Google Scholar via Serper.dev API | Both |
| 4 | `pubmed_gpt_v1` | LLM-generated PubMed query (single query) | Batch / Live |
| 5 | `pubmed_gpt_v2` | LLM-generated PubMed queries (multi-query, enhanced) | Batch / Live |

In live mode, strategies use file-based caching (suffix `_cached` in config).

## Configuration

Settings are in `config/default.json` with separate sections for `batch` and `live` modes.

The provider URL, API key, and single model name are configured in `.env` with
`LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL`. `LLM_PROVIDER` supplies the
cache namespace and log label. `config/default.json` retains non-secret runtime
settings per mode:
- `reasoningEffort*` — Reasoning effort for each task
- `strategies` — Ordered list of discovery strategies to run
- `systemPrompt*` — Paths to prompt template files

Both Alibaba Cloud Model Studio and DeepSeek can be selected without code
changes when the configured model supports the OpenAI-compatible Responses API.
Model-generated query and result caches are namespaced by provider and model.

Cache TTLs:
- Default: 7 days
- Linked registrations: 30 days
- LLM-generated queries: 90 days

## LLM prompts

Prompt templates are in `prompts/`:
- `systemPromptSingleAbstract.txt` — Results detection (compares registration to publication)
- `systemPromptPubmedSearchGeneration.txt` — Query generation V1
- `systemPromptGptQueryV2.txt` — Enhanced query generation V2
