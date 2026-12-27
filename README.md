# Hermes

**A local-first AI research agent for cryptocurrencies and public equities.**

Hermes turns natural-language research goals into structured, source-backed investment research, actionable watchlist candidates, and Markdown reports — with explicit human approval before any persistent write.

Built with Python, LangGraph, Model Context Protocol (MCP), SQLite, and xAI Grok.

**This is an engineering project focused on reliable agent orchestration, controlled tool access, durable execution, and testable AI workflows — not just prompting an LLM.**

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/Orchestration-LangGraph-1C3C3C)
![MCP](https://img.shields.io/badge/Tools-MCP-4B5563)
![SQLite](https://img.shields.io/badge/Storage-SQLite-003B57?logo=sqlite&logoColor=white)
![React](https://img.shields.io/badge/UI-React-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)

---

## At a glance

| | |
|---|---|
| **Application** | Local-first financial research assistant |
| **Asset classes** | Cryptocurrencies and public equities |
| **Orchestration** | Explicit LangGraph StateGraph |
| **Agent architecture** | Planner → Researcher → Analyst → Actor |
| **Tool integration** | MCP client with separate read/write permissions |
| **LLM** | xAI Grok through LangChain |
| **Persistence** | SQLite, durable graph checkpoints, write receipts |
| **Interfaces** | Python CLI and local React web UI |
| **Testing** | pytest, mocked integrations, golden-task evaluations |
| **Execution model** | Human-approved writes, resumable runs |
| **Deployment** | Local machine; no hosted service required |

## What it does

Give Hermes a research objective in natural language:

> Compare Bitcoin and Ethereum for the next week. Explain the risks and save the ones worth watching.

Hermes decomposes the objective into research steps, retrieves relevant market data, evaluates the evidence, and proposes actions.

A completed research run can produce:

- A structured research plan and execution trace.
- Source-attributed research notes.
- An analysis with explicit evidence gaps and risks.
- Per-asset watch/pass assessments.
- Watchlist candidates with a thesis, risks, entry criteria, and conditions that would invalidate the thesis.
- A Markdown research report.
- Watchlist entries, but only after approval.

Hermes does **not** execute trades, connect to exchanges, or manage portfolios. It is a research and decision-support tool.

## Screenshots

### Operator interface

Hermes is a local-first, single-user application. Use **Researcher** for plain-language results and approvals or **Developer** for traces, costs and evaluations. Both views share your runs, permissions and approval decisions.
<img width="1903" height="916" alt="hermes-prompt" src="https://github.com/user-attachments/assets/b24d4a72-5a37-436e-8e28-d35b9da94470" />

### Research execution

The individual agent stages and their progress are observable rather than hidden behind a single opaque agent call.

<img width="1883" height="888" alt="hermes-research" src="https://github.com/user-attachments/assets/733e030a-df32-4a91-9d24-89d895db392c" />

### Failed research run

A failed run still shows the steps, failed lookups, tokens, and cost.

<img width="1870" height="905" alt="hermes-observability" src="https://github.com/user-attachments/assets/410e3657-ec8f-428d-9453-8a049251b58a" />

### Human-in-the-loop execution

The Actor proposes persistent actions and pauses for explicit user approval. Watchlist updates, note saves, and Markdown exports are separate actions.

<img width="1890" height="791" alt="hermes-human-loop" src="https://github.com/user-attachments/assets/c4d222ef-5d92-43b7-9739-1477fdfda4d7" />


### Research runs and results

The local operator interface provides visibility into research execution, results, and generated artifacts.

<img width="1890" height="914" alt="hermes-result" src="https://github.com/user-attachments/assets/148785f0-a3c4-4b4f-b304-e0e08a72b693" />
<img width="1890" height="879" alt="hermes-result-1" src="https://github.com/user-attachments/assets/3f0287b9-11ca-43e5-be2e-0fa188d36f2f" />

### Observability

<img width="1858" height="908" alt="hermes-ops" src="https://github.com/user-attachments/assets/477e055d-3fc9-495b-9686-4f9899ed436f" />
<img width="1899" height="919" alt="hermes-ops_2" src="https://github.com/user-attachments/assets/0e7039de-c3c0-461c-8655-206b6921b85f" />

### Eval
<img width="1866" height="902" alt="hermes-eval" src="https://github.com/user-attachments/assets/59f36b04-f6f8-4861-9bab-3ae1cae50653" />

---

## How it works

Hermes uses an explicitly defined LangGraph state graph with four specialized roles.

| Agent | Responsibility | Tool access |
|---|---|---|
| **Planner** | Interprets the objective, checks scope, and creates a structured research plan. | None |
| **Researcher** | Retrieves market data, searches sources, and builds structured research notes. | Read-only |
| **Analyst** | Evaluates the collected evidence, identifies gaps, and produces asset assessments. | None |
| **Actor** | Validates proposed actions, requests approval, and executes authorized writes. | Write-only |

The graph controls execution and routing. The LLM produces structured plans and analysis, while Python owns validation, state transitions, permissions, and persistence.

The Analyst can request additional research when evidence is insufficient. The graph routes execution back to the Researcher while respecting configured research and tool-call budgets.

### Architecture

```mermaid
flowchart TD
    U([User]) --> CLI[CLI]
    U --> UI[React Operator UI]
    CLI --> RUN[Shared Run Orchestrator]
    UI --> API[Starlette API]
    API --> RUN

    RUN --> G[LangGraph StateGraph]

    G --> P[Planner]
    P -->|In scope| R[Researcher]
    P -->|Out of scope| END([End])

    R <--> M[MCP Read Tools]
    R --> A[Analyst]
    A -->|More evidence needed| R
    A -->|Analysis complete| ACT[Actor]

    ACT -->|Approval required| H{Human approval}
    H -->|Reject| ACT
    H -->|Approve| W[MCP Write Tools]
    W --> END

    G <--> CP[(SQLite Checkpoints)]
    W --> DB[(SQLite Domain Database)]
    RUN --> TRACE[Run Traces]
    W --> MD[Markdown Exports]
```

The CLI and web interface use the same run orchestration layer. The UI does not implement a separate agent workflow.

---

## Engineering highlights

### 1. Explicit orchestration instead of an opaque agent loop

- Hand-written LangGraph `StateGraph`.
- Typed state and Pydantic models for structured data.
- Explicit conditional routing and bounded research loops.
- Separate planner, researcher, analyst, and actor responsibilities.
- Python-controlled execution rather than an LLM deciding every workflow transition.
- Structured analysis with validation and deterministic projection of sourced facts.

### 2. MCP-based tool architecture and permission boundaries

Hermes uses one MCP client to connect to multiple independently launched MCP servers.

- A read-only market server handles external research.
- A local storage server handles watchlists, notes, and exports.
- Optional SEC EDGAR and GitHub MCP servers provide additional research capabilities.
- Discovered tools are filtered through explicit allowlists before reaching the graph.
- The Researcher receives read tools; the Actor receives write tools.
- Graph nodes cannot directly access SQLite, market APIs, or arbitrary filesystem paths.

This separates research capabilities from persistent side effects and keeps tool access explicit.

### 3. Durable execution and crash recovery

Runs are checkpointed using LangGraph's SQLite checkpointer.

Hermes also implements write receipts to handle interrupted operations safely:

- Every persistent action has a stable action ID.
- Database mutations and their receipts are committed in the same transaction.
- Replaying an identical action returns its original result instead of applying the mutation again.
- Reusing an action ID with different arguments is rejected.
- Markdown exports use atomic publication and content comparison.
- Interrupted runs can resume without repeating completed or rejected actions.

An important design case is a process interruption after a database commit but before the tool response reaches the caller. Hermes can reconcile this uncertain outcome through the original action ID rather than blindly executing the write again.

### 4. Human approval as part of the execution model

Approval is implemented as a durable workflow state, not just a confirmation prompt.

- Each proposed write is recorded and validated.
- The graph pauses at an approval boundary.
- The decision is associated with a specific action ID.
- Rejected actions are not executed.
- Resume continues from the checkpointed state.
- Auto-approval is an explicit opt-in rather than the default.

### 5. Testing and evaluation without relying on an LLM judge

The test strategy separates deterministic correctness from live model behavior.

**Offline tests**
- Scripted/fake chat models for graph tests.
- In-process FastMCP servers.
- Mocked HTTP boundaries.
- No API keys or external services required.
- Tests for routing, permissions, validation, action ordering, and recovery.

**Live evaluations**
- Five golden research tasks covering crypto, equities, and out-of-scope requests.
- Checks for expected tools, source identities, watchlist contents, forbidden writes, and Markdown exports.
- Isolated temporary storage for each task.
- Structured JSON evaluation reports.

The default evaluation harness checks observable outcomes rather than asking another LLM to judge the answer.

---

## Technology stack

| Area | Technologies |
|---|---|
| Language | Python 3.12 |
| Package management | uv |
| Agent orchestration | LangGraph |
| LLM integration | LangChain, `langchain-xai`, xAI Grok |
| Tool interoperability | Model Context Protocol, FastMCP |
| Data validation | Pydantic, pydantic-settings |
| CLI | Typer |
| Backend API | Starlette, Uvicorn |
| Frontend | React, TypeScript, Vite |
| Persistence | SQLite, LangGraph SQLite checkpointer |
| Crypto data | CoinGecko |
| Equity data | Yahoo Finance via yfinance |
| Web research | Tavily / DuckDuckGo |
| Optional research | SEC EDGAR and GitHub MCP servers |
| Testing | pytest, pytest-asyncio |
| Code quality | Ruff, Pyright |

Dependencies are declared in `pyproject.toml` and pinned through `uv.lock`.

---

## Getting started

### Requirements

- Python 3.12
- [uv](https://docs.astral.sh/uv/)
- Node.js 24 (for building the web UI)

### Install

Clone the repository and install dependencies:

```bash
uv sync --locked
```

Verify the CLI and run the offline test suite:

```bash
uv run hermes --help
uv run pytest
```

The CLI and offline tests do not require API keys or a `.env` file.

### Run the operator UI

Build the frontend:

```bash
npm --prefix web ci
npm --prefix web run build
```

Configure the required environment variables in `.env` as described in `.env.example`, then start the server:

```bash
uv run hermes serve
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765).

The operator UI supports:
- Starting research runs.
- Monitoring execution progress.
- Reviewing research results and generated reports.
- Approving or rejecting proposed writes.
- Resuming interrupted runs.
- Switching between a plain-language Researcher view and a technical Developer view.

The server binds to localhost and uses the same local data directory as the CLI.

---

## Try a live research run

Live research requires an xAI API key. Model calls are paid and a single run may make multiple calls.

Copy the example environment file:

```powershell
Copy-Item .env.example .env
```

Configure `XAI_API_KEY` and `HERMES_LLM_MODEL` in `.env`.

For a reproducible NVDA example, open a fresh PowerShell window:

```powershell
$env:HERMES_DATA_DIR = './data/demo/phase7'
$env:HERMES_LLM_REASONING_EFFORT = 'low'
$env:HERMES_MODEL_TIMEOUT_SECONDS = '120'

uv run hermes run "Research NVDA's company profile and quote. Save NVDA to my watchlist with entry criteria and risks." --thread nvda-demo
```

Hermes will research NVDA and propose separate actions for the watchlist and Markdown export.

Review each proposed write and approve or reject it when prompted.

Inspect the result:

```powershell
uv run hermes watchlist
Get-Content .\data\demo\phase7\exports\nvda-demo.md
```

The separate demo data directory keeps this example isolated from your regular watchlist.

To resume an interrupted run:

```powershell
uv run hermes resume nvda-demo
```

---

## Inspect costs and execution

Build the [operator UI](#run-the-operator-ui) first. To try the dashboards without API keys, run this from the repository root.

```powershell
uv run python tests/observability_demo.py
```

Open [the temporary demo](http://127.0.0.1:8766), switch to **Developer** and select **Operations → demo**. Expand the planner retry, inspect the failed quote under **Issues**, then find the successful quote in round two. **Approvals** shows two scripted responses through the manual approval path, including the report export. Under **Evaluations**, compare the latest report with the preceding one and open `demo-watch`. The synthetic regression simulates a missing stored watch. Stop with Ctrl+C to discard the temporary data. Use the regular operator for new research.

The comparison also shows a recovered task and tasks present in only one report. Open `demo-added` to see incomplete history and partial totals. Unknown coverage suppresses cost deltas.

For your own runs, choose **Developer → Execution trace** or run `uv run hermes trace THREAD_ID`. A tool links to its requesting model call and shows its direct fee. Model usage is charged once even if the response requested several tools. **Operations** shows confirmed success rates, uncertain writes, research depth, approvals, latency and cost coverage. **Evaluations** reads saved golden reports without starting a paid evaluation.

If a trace is damaged, the runner preserves its bytes in a private `.corrupt` file before rebuilding available history. Pending actions still follow the saved checkpoint. If preservation fails, check access to the run directory and restart the operator or retry CLI resume. Keep backups private.

Hermes uses [Grok's reported request charge](https://docs.grok.com/developers/cost-tracking) when available. For estimates, copy [pricing.example.json](pricing.example.json) to a local file, replace the illustrative rates and model name, and set `HERMES_PRICING_FILE` to its path. Model prices are USD per million tokens. Tool prices are USD per invocation. Check unpriced counts before treating a known subtotal as total spend. Older traces lack some details.

### Optional OpenTelemetry export

Start an OpenTelemetry Collector with the following local configuration, for example with `otelcol --config collector.yaml`. The debug exporter prints received spans in the collector terminal.

```yaml
receivers:
  otlp:
    protocols:
      http:
        endpoint: 127.0.0.1:4318
exporters:
  debug:
    verbosity: detailed
service:
  pipelines:
    traces:
      receivers: [otlp]
      exporters: [debug]
```

Run Hermes with the optional dependencies and explicit opt-in.

```powershell
$env:HERMES_OTEL_ENABLED = "true"
$env:OTEL_EXPORTER_OTLP_TRACES_ENDPOINT = "http://127.0.0.1:4318/v1/traces"
uv run --group observability hermes serve
```

Start a normal research run and match the trace ID in Developer to the collector output. A compatible Jaeger OTLP/HTTP endpoint also works. Only operation metadata leaves Hermes through this exporter. Keep any authentication headers in the environment. Golden evaluation export requires the additional `HERMES_OTEL_EVAL_ENABLED=true` setting. Both export flags default to false. Run `uv run --group observability pytest` for the offline exporter checks.

## Run the evaluation suite

### Agent benchmark

Compare models on 20 fixed scenarios with synthetic market data. Real model calls cost money. Each scenario can make several calls. Set `XAI_API_KEY` for Grok and `OPENAI_API_KEY` for OpenAI in your local environment. Replace the example model IDs with tool-capable models available to your accounts.

```powershell
uv run hermes benchmark --model grok:GROK_MODEL_ID --limit 1
uv run hermes benchmark --model grok:GROK_MODEL_ID --model openai:OPENAI_MODEL_ID
```

Confirm the scenario count when prompted. Use `--repeats 2` to check consistency. Prices can use provider-qualified model IDs in `HERMES_PRICING_FILE`. The cost comparison requires complete pricing. Each graph task uses an isolated temporary watchlist.

Open **Developer → Evaluations → Agent evals** to inspect results, select a baseline and compare model decisions with the safeguards applied. **Researcher → Agent report** shows the newest full benchmark with optional technical details and earlier reports. Refresh to see newly completed evaluations.

Full runs publish locally even when some tasks fail. Limited, interrupted, simulated and provider-failed runs stay out of report history. Researcher and Developer are display modes sharing the same local authorization. Nothing is hosted online. The benchmark checks structured evidence and decisions. It cannot verify every sentence or predict investment returns.

### Live market checks

The repository includes five live golden tasks covering crypto research, equity research, watchlist actions, and scope enforcement.

Run one task:

```bash
uv run hermes eval --limit 1
```

Run all five:

```bash
uv run hermes eval
```

Live evaluations require a configured xAI API key and incur model usage costs.

Each task uses fresh temporary storage, so evaluation runs do not modify your regular watchlist.

Reports are saved as JSON under:

```text
data/evals/
```

For the test and evaluation design, see [Evaluation](docs/evaluation.md).

---

## Project structure

```text
hermes/
├── src/hermes/
│   ├── graph/
│   │   ├── nodes/
│   │   │   ├── planner.py
│   │   │   ├── researcher.py
│   │   │   ├── analyst.py
│   │   │   └── actor.py
│   │   ├── builder.py
│   │   ├── routing.py
│   │   ├── state.py
│   │   └── render.py
│   ├── servers/
│   │   ├── market.py
│   │   └── local.py
│   ├── domain/
│   │   ├── db.py
│   │   └── models.py
│   ├── cli.py
│   ├── api.py
│   ├── runs.py
│   ├── mcp_runtime.py
│   ├── tracing.py
│   └── config.py
├── web/                  # React + TypeScript operator UI
├── tests/                # Offline and integration tests
├── evals/                # Golden tasks and evaluation harness
├── docs/                 # Architecture and implementation specs
├── pyproject.toml
└── uv.lock
```

## Design philosophy

A few principles guide the implementation:

- **Explicit over implicit:** Workflow transitions, permissions, and side effects are defined in code.
- **LLMs propose; application code validates:** Model output is not treated as trusted application state.
- **Read and write capabilities are separate:** Research agents cannot directly persist changes.
- **Unknown is better than fabricated:** Missing or inconclusive evidence remains visible.
- **Recovery is a first-class concern:** Interrupted operations must have defined, testable behavior.
- **Test without external dependencies:** Core correctness should be verifiable without paid APIs or live model calls.
- **Local-first by design:** Watchlists, checkpoints, traces, and exports stay on the user's machine.

## Documentation

For a deeper look at the implementation:

| Document | Description |
|---|---|
| [Architecture](docs/architecture.md) | System architecture, processes, and trust boundaries |
| [Graph](docs/graph.md) | Agent roles, state schema, routing, and approval flow |
| [MCP](docs/mcp.md) | MCP servers, tool contracts, and permission boundaries |
| [Data](docs/data.md) | SQLite schema, checkpoints, write receipts, and recovery |
| [Tech stack](docs/tech-stack.md) | Dependency choices and architectural trade-offs |
| [Evaluation](docs/evaluation.md) | Testing strategy and golden-task evaluations |
| [Operator UI](docs/ui.md) | Frontend, API, and execution interface |
| [Product scope](docs/product.md) | Product capabilities and explicit non-goals |
| [Roadmap](docs/roadmap.md) | Development phases and milestones |

---

**Hermes is a personal engineering project exploring what it takes to make AI agents predictable, observable, and safe to operate — from orchestration and tool permissions to durable state and recovery.**
