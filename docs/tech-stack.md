# Tech stack

Owner: languages, libraries, and rejected options. Last updated: 2026-12-27.

Implement from this file. Add a decision-log row before substituting a library.

## Locked stack

| Area | Choice | Minimum | Role |
| --- | --- | --- | --- |
| Language | Python | 3.12 | Project pin. Libraries support 3.11; Hermes does not. |
| Packaging | uv | current stable | Environments, lockfile, `uv run` |
| Workflow | `langgraph` | 1.x | Hand-written `StateGraph` |
| Checkpoints | `langgraph-checkpoint-sqlite` | 3.x | `AsyncSqliteSaver` for async runs |
| MCP client | `langchain[mcp]` | 1.4.0 | `langchain.mcp.MCPAdapter` |
| MCP servers | `fastmcp` | 4 | Server authoring. `mcp.run()` defaults to stdio |
| Models | `langchain-xai` | current | Grok via `ChatXAI`. Factory in `hermes.llm` |
| Benchmark models | `langchain-openai` | >=1.1 | Phase 9 evaluation-only `ChatOpenAI` with tool calling and structured responses |
| Schemas | `pydantic` | 2 | State payloads, tool I/O, settings |
| Settings | `pydantic-settings` | 2 | `.env` plus process environment |
| CLI | `typer` | 0.12 | `run`, `resume`, `watchlist`, `eval`. Phase 7 adds `serve` |
| Operator API | `starlette`, `uvicorn` | current | Phase 7 `hermes serve`. Contract in `ui.md` |
| Operator UI | React, Vite, TypeScript | current | Phase 7 app in `web/` |
| HTTP | `httpx` | 0.27 | CoinGecko and Tavily |
| Equities | `yfinance` | current | Equity tools inside `hermes.servers.market` only |
| Search fallback | `ddgs` | current | Keyless search when `TAVILY_API_KEY` is empty |
| Lint and format | `ruff` | current | Dev dependency |
| Types | `pyright` | current, basic mode | Dev dependency |
| Tests | `pytest`, `pytest-asyncio` | current | Dev dependencies |

Declare `fastmcp` directly even if `langchain[mcp]` already pulls it in. Server imports must not depend on a transitive extra.

`pyproject.toml` carries lower bounds. `uv.lock` is the pin. Add dependencies with `uv add` and commit the lockfile in the same change.

## Runtime choices

- **LLM factory.** `get_chat_model()` returns a LangChain chat model. Graph code imports that function only. The provider is xAI Grok (`langchain-xai`, `ChatXAI`). A run needs `XAI_API_KEY` and `HERMES_LLM_MODEL` from `.env`. The repo does not pin a model id, and Phase 0 does not call xAI to check it. Pass `reasoning_effort` from `HERMES_LLM_REASONING_EFFORT`, whose value is `medium`. If `ChatXAI` spells that argument differently, update this sentence in the same change. Leave xAI's built-in `web_search` tool unbound. Search goes through the search MCP server. Why this beat the alternatives is in [stack-rationale.md](stack-rationale.md).
- **Temperature.** Default `0.1` so plans and schemas stay stable.
- **Transport.** Stdio to local server modules. Streamable HTTP is a later deployment choice, not an MVP requirement.
- **Search.** The graph tries DuckDuckGo then configured Tavily or keyless Yahoo via `ddgs`. Direct tool calls default to configured Tavily or DuckDuckGo. Each attempt names its provider.
- **Crypto.** CoinGecko's public API. On 2026-12-19, keyless calls for ping, price, markets, coin profile, and search returned HTTP 200. CoinGecko documents that keyless pool as about 5 calls a minute per IP and not for production. Send `COINGECKO_API_KEY` as the demo header when it is set. Honor HTTP 429 with the `rate_limited` error code.
- **Equities.** `yfinance` inside `hermes.servers.market`, used only by the equity tools. No paid market-data SDK.
- **Two databases.** `data/checkpoints.db` for LangGraph. `data/hermes.db` for the watchlist, notes, write receipts and run rows. See `data.md`.
- **Checkpoint safety.** Call `hermes.config.load_settings()` before importing checkpoint code. It rejects false and sets `LANGGRAPH_STRICT_MSGPACK=true` even without `.env`. Verified on 2026-12-19 with `langgraph-checkpoint` 4.4.1 and `langgraph-checkpoint-sqlite` 3.2.0: the SQLite saver returns plain data instead of reconstructing an unregistered model.

`langchain.mcp` is a beta namespace and warns on import. Pin `langchain` in the lockfile after the first green integration test. If `MCPAdapter` or `MCPConfig` renames a field, update `architecture.md` and this file together.

## Project layout and tooling

- src layout: the import package is `hermes`.
- Console script: `hermes` → `hermes.cli:app`.
- Line length 100, ruff rules `E`, `F`, `I`, `UP`, `B`. Format with ruff.
- Pyright `typeCheckingMode = "basic"`.
- Async tests use `pytest-asyncio` in auto mode.

## Rejected options

| Option | Why it stays out |
| --- | --- |
| TypeScript and LangGraph.js | A viable stack (LangGraph.js plus the TypeScript MCP SDK). Python won for the reasons in [stack-rationale.md](stack-rationale.md). |
| Groq and `langchain-groq` | Different company from xAI Grok. The owner corrected the provider to Grok. |
| xAI built-in `web_search` | Search is an MCP server so the run trace shows the call. |
| `langchain-mcp-adapters` | Retired. LangChain moved MCP to `langchain.mcp` in 1.4.0. |
| `mcp.server.fastmcp` | Removed in MCP Python SDK v2. Import `from fastmcp import FastMCP`. |
| One prebuilt `create_agent` as the whole product | Hides planner, analyst, actor, and approval as separate steps. |
| An LLM supervisor that picks the next node | Costs a model call to make a decision the routing table already owns. |
| Postgres, Supabase, or a vector store | SQLite covers checkpoints and the watchlist. Semantic memory is a non-goal. |
| LangSmith as a required dependency | Eval must run locally with no account. Tracing hooks can wait. |
| A web UI before Phase 7 | Phases 0–6 ship the CLI and the exported markdown. The operator UI is Phase 7 (`ui.md`). |
| Streamlit | The Phase 7 client is React, Vite, and TypeScript in `web/`. |
| FastAPI | The Phase 7 API is Starlette, served by uvicorn. |
| Shell, browser, or generic filesystem MCP servers | They break the path and side-effect rules in `architecture.md`. |
| A Hermes MCP server that connects to other MCP servers | The app is already the client. `MCPAdapter` takes several servers in one config. A proxy would add a hop. |
| Passing through an upstream server's full tool list | The client keeps a named read allowlist. GitHub writes and EDGAR's query tools are dropped. |
| CoinGecko's hosted MCP server | More than 70 tools on a shared public limit. Crypto tools on `hermes.servers.market` are the crypto surface. |
| ORM | The small local schema needs only `sqlite3` transactions. |
| Ollama and `langchain-ollama` | Ordinary research uses xAI models only. A run needs `XAI_API_KEY`. |

## Decision log

| ID | Date | Decision |
| --- | --- | --- |
| D1 | 2026-12-17 | Python 3.12 and uv. |
| D2 | 2026-12-17 | Outer workflow is a hand-written LangGraph `StateGraph`. Routing is Python. |
| D3 | 2026-12-17 | MCP servers use FastMCP 4 and run as stdio modules. The client is `MCPAdapter` from `langchain[mcp]>=1.4`. |
| D4 | 2026-12-17 | Do not add `langchain-mcp-adapters` or `mcp.server.fastmcp`. |
| D5 | 2026-12-17 | xAI Grok via `langchain-xai` by default. Ollama was the keyless provider. Superseded by D20. |
| D6 | 2026-12-17 | Two SQLite files: checkpoints and domain data. No ORM and no vector store. |
| D7 | 2026-12-17 | Typer CLI. No web UI in Phases 0–6. |
| D8 | 2026-12-17 | Tavily when a key exists, DuckDuckGo otherwise. CoinGecko and `yfinance` for markets. |
| D9 | 2026-12-17 | Writes require an approval interrupt unless auto-approve is set. The write allowlist is the source of truth. |
| D10 | 2026-12-17 | Default eval is structural. A judge model is off unless a later decision enables it. |
| D11 | 2026-12-17 | Provider name corrected from Groq to Grok. Rationale lives in `docs/stack-rationale.md`. |
| D12 | 2026-12-17 | One `MCPAdapter` is the client of every configured server, including optional EDGAR and read-only GitHub. Filtering happens in the client. No proxy server. |
| D13 | 2026-12-17 | After Phase 6, add the localhost operator UI in `ui.md`. API is Starlette and uvicorn. Client is React, Vite, and TypeScript in `web/`. Streamlit and FastAPI stay unused. |
| D14 | 2026-12-17 | Two owned MCP servers. `hermes.servers.market` is read-only and hosts search, crypto, and equity tools. `hermes.servers.local` hosts watchlist, note, and export tools. Tool names are unchanged. EDGAR and GitHub stay optional extra servers. |
| D15 | 2026-12-17 | Market figures and the export file are produced by code. The model returns structured prose only. The goal never enters a system prompt. |
| D16 | 2026-12-17 | The researcher calls `watchlist_list` in code on the first round. Another planned read that never runs becomes a `not_called` gap and can use a remaining research round while tool budget remains. The checker does not bind a successful payload to the goal and does not verify digits in prose. Search snippets may influence the saved thesis. |
| D17 | 2026-12-17 | Owner confirmed Python. TypeScript stays a rewrite, not a switch. |
| D18 | 2026-12-17 | Grok `reasoning_effort` is `medium`, via `HERMES_LLM_REASONING_EFFORT`. |
| D19 | 2026-12-17 | `HERMES_LLM_MODEL` is set in `.env` by the operator, with `XAI_API_KEY`. The repo does not pin or verify a model id. |
| D20 | 2026-12-19 | Hermes uses xAI models only. Drop Ollama, `langchain-ollama`, and `HERMES_LLM_PROVIDER`. |
| D21 | 2026-12-19 | Bind approvals to frozen action IDs and checkpoint before dispatch. Replay only uncertain approvals using transactional write receipts or identical atomic exports. A lost reply must not repeat a committed change. |
| D22 | 2026-12-19 | Preserve the ticker key and reject conflicting crypto IDs. Batch exact membership checks because the first page cannot prove absence. Python builds writes from distinct watchlist and note intent, never arbitrary model actions. |
| D23 | 2026-12-19 | Refine D16: count reads separately from researcher model turns (eight each by default). Key attempts by step, tool and requested asset so one quote cannot cover two assets. |
| D24 | 2026-12-19 | Strengthen structural evaluation with asset identities, scope and forbidden writes. Counts alone can pass the wrong result. |
| D25 | 2026-12-19 | Use an OS file lock per CLI thread to serialize decisions across processes. The OS releases it after a crash. Use FastMCP `ClientGroup` under one `MCPAdapter` to preserve server identity for tool filtering. |
| D26 | 2026-12-19 | Coordinate CLI and serve startup with an OS lock in the data directory so reconciliation cannot take over an active CLI thread. Keep one executing graph per server. |
| D27 | 2026-12-19 | Bundle Inter and Newsreader via `@fontsource-variable/inter` and `@fontsource-variable/newsreader` so the operator page makes no remote font requests. |
| D28 | 2026-12-23 | Phase 8 keeps versioned JSON spans and derives local dashboards from them to preserve offline recovery. Use integer Grok USD ticks for exact accounting. Optional `opentelemetry-sdk` and `opentelemetry-exporter-otlp-proto-http` send only allowlisted metadata to a collector without a required account. |
| D29 | 2026-12-23 | Phase 8.1 preserves damaged traces before rebuilding from checkpoints and run rows under the runner lock. Mark missing history explicitly so recovery keeps durable approvals without inventing calls or costs. |
| D30 | 2026-12-23 | Phase 9 isolates serial, paid Grok and OpenAI benchmarks from live research. Declare langchain-openai directly for model injection. Use synthetic in-process MCP data and fixed Analyst cases to compare decisions reproducibly. Publish only local, allowlisted summaries after full runs. |
| D31 | 2026-12-26 | Separate cited research findings from write candidates so manual review never gates reading analysis. Serve paginated watchlist reads through the existing guarded operator and domain database. Keep writes in the checkpointed actor. |
| D32 | 2026-12-26 | Let the authenticated operator delete terminal research history through the runner. Reserve deleted IDs to prevent replay against retained saves and receipts. |
| D33 | 2026-12-26 | Commit terminal removal and pending cleanup together so crashes cannot expose partial reports. Checkpoint the selected read budget. Compute history comparisons locally to avoid extra model calls and disclosure. |
| D34 | 2026-12-27 | Use the installed DDGS Yahoo backend as a keyless fallback when DuckDuckGo returns no evidence. Let the researcher investigate issuer aliases while Python controls provisional market reads and evidence promotion. |
| D35 | 2026-12-27 | Let the planner decide scope and asset. Python fills core intent, topics and tools, then fetches named-asset quote, profile, snapshot and research news before optional searches. |
