# Architecture

Owner: runtime structure and trust boundaries. Last updated: 2026-12-27.

## System

Hermes is one graph process plus the MCP servers it is configured to start. `hermes.runs` is the MCP client: it opens one `MCPAdapter` with a config that lists every server, compiles the LangGraph workflow with a SQLite checkpointer, and invokes the graph. The CLI calls the runner. Phase 7 `hermes serve` calls the same runner and is specified in `ui.md`. The adapter starts those servers and returns their tools. `mcp_runtime` keeps the owned read and write names, plus the upstream read names in `mcp.md`, and drops everything else before a node sees a tool. The local server writes watchlist rows, notes, and export files. `hermes.runs` writes the `runs` table and the trace. Graph nodes write neither. There is no Hermes server whose job is to connect to the other servers.

```mermaid
flowchart TD
  user[User] --> cli[CLI]
  user --> page[Operator UI phase 7]
  page --> serve[hermes serve phase 7]
  cli --> runner[hermes.runs]
  serve --> runner
  runner --> graph[LangGraph StateGraph]
  graph --> planner[Planner]
  planner -->|in scope| researcher[Researcher]
  planner -->|out of scope| endNode([END])
  researcher --> analyst[Analyst]
  analyst -->|gaps and budget left| researcher
  analyst --> actor
  researcher --> adapter[MCPAdapter]
  actor -->|checkpoint each action phase| actor
  actor -->|durable approval| adapter
  adapter --> market[market server]
  adapter --> local[local server]
  adapter --> edgar[SEC EDGAR server]
  adapter --> github[GitHub server]
  graph --> checkpoints[(checkpoints.db)]
  local --> domain[(hermes.db)]
  local --> exports[data/exports]
  runner --> traces[data/runs]
```

## Observability boundary

The runner records execution segments in the same trace across approval waits and resumes. The checkpoint remains authoritative for decisions and writes. The operator reads atomic trace and evaluation files through a bounded in-memory cache keyed by path, modification time and size. The graph still executes one run at a time.

The optional exporter consumes finished spans through its own tracer provider. Use the same opaque trace ID across resumes, link each execution segment to its predecessor and link model-selected tools to their requesting model call. The SDK batches up to 64 spans with a 512-span queue, a two-second export timeout and shutdown flushing. Export is best effort. A failure cannot retry a graph operation or block a durable approval. The local trace remains the source of truth.

## Repository map

Create files only in their roadmap phase. Do not introduce parallel packages. Paths below are relative to `src/hermes/`.

| Files | Responsibility |
| --- | --- |
| `graph/nodes/quality.py` | Citation categories, identity and event evidence checks |
| `cli.py`, `config.py`, `llm.py` | Typer commands, `Settings`, `get_chat_model()` |
| `tracing.py`, `runs.py` | Trace, estimate and JSON log; shared run orchestration from Phase 4 |
| `mcp_runtime.py`, `servers/market.py`, `servers/local.py` | Adapter configuration and allowlists; separately launched server modules |
| `domain/db.py`, `domain/models.py` | SQLite schema and connections; models shared by CLI and local server |
| `graph/state.py`, `graph/builder.py`, `graph/routing.py` | State, `build_graph(...)`, edges |
| `graph/prompts.py`, `graph/render.py` | Static prompts and Markdown rendering |
| `graph/nodes/` | `planner.py`, `researcher.py`, `analyst.py`, `actor.py` |
| `api.py` | Operator and observability HTTP routes |
| `pricing.py`, `observability.py` | Per-call accounting, sanitized trace projection, read-only cached metrics and report queries |
| `telemetry.py` | Optional metadata-only OTLP exporter |
| `../../tests/observability_demo.py` | Disposable offline UI with synthetic history |
| `../../tests/conftest.py`, `../../tests/graph_helpers.py`, `../../tests/fakes.py` | Graph settings fixture, shared graph helpers and fake chat model |
| `../../tests/test_graph.py`, `../../tests/test_planner.py`, `../../tests/test_analyst.py`, `../../tests/test_identity.py` | Offline graph, planner, analyst and identity cases |
| `../../evals/` | Phase 9 benchmark orchestration, synthetic fixtures, quality scoring and report projections. Use one filtered in-process MCP adapter per graph task, an isolated local server and no live market clients. |

Repository root: `tests/`, `evals/harness.py`, `evals/golden/tasks.jsonl`, ignored `data/`, and Phase 7 `web/`. Graph and server modules never import each other.

## Processes

| Process | Responsibility | Can do | Cannot do |
| --- | --- | --- | --- |
| CLI | Settings, `hermes run`, `hermes resume`, `hermes watchlist` | Call `hermes.runs`. Read the domain database for `hermes watchlist` | Call market APIs. Open `checkpoints.db` while `serve.lock` is held |
| `hermes.runs` | Thread id, `runs` row, trace file, adapter lifespan, graph invocation | Be called by the CLI and, in Phase 7, by `hermes serve` | Be called from a graph node |
| `hermes serve` | Phase 7 HTTP API and static UI. Contract in `ui.md` | Bind the loopback host, hold `serve.lock`, stream snapshots | Bind a non-loopback host. Open a second checkpoint saver |
| MCP client | One `MCPAdapter` for every configured server. Filters the tool list | Start owned servers and, when set, EDGAR and GitHub. Drop tools that are not on the allowlist | Proxy one server through another. Pass a GitHub or EDGAR write tool to the model |
| Graph nodes | Plan, research, analyze, propose and execute classified tools | Call the tools the client kept | Open SQLite, choose file paths, import server modules, open their own MCP client |
| Market server | Read-only external data. Module `hermes.servers.market` | HTTP or `yfinance` | Write the domain database |
| Local server | Watchlist, notes, exports | Write under `HERMES_DATA_DIR` | Call an LLM or the market APIs |

Owned servers launch as `sys.executable -m hermes.servers.market` and `sys.executable -m hermes.servers.local`. EDGAR launches with `npx` when `EDGAR_USER_AGENT` is configured. GitHub's official server launches when `GITHUB_PERSONAL_ACCESS_TOKEN` is set. The [client configuration](mcp.md#process-model) passes each server's settings explicitly. One `MCPAdapter` wraps a FastMCP `ClientGroup` of surviving clients. Tests use in-process FastMCP instances instead of spawning servers.

## Life of a run

`hermes.runs` performs these steps. The CLI calls it. Phase 7 `hermes serve` calls the same module. Graph nodes do not.

1. The caller supplies the thread id. The CLI generates one when `--thread` is omitted (`conventions.md`). Phase 7 sends it on `POST /runs` (`ui.md`). The runner inserts a `runs` row with status `running` and that id, and sets the LangGraph config `{"configurable": {"thread_id": ...}}`.
2. The planner returns a structured plan and an `in_scope` flag. When `in_scope` is false, the run ends with the refusal and no writes.
3. The researcher gathers notes as in `graph.md`. Python appends structured notes from the tool envelopes. The model sees receipts, not raw payloads.
4. The analyst node ends with deterministic failure diagnostics if the evidence gate fails. Otherwise the analyst reads the notes and returns prose. The checker fills snapshot facts from those notes and proposes actions. The analyst has no tools.
5. When the checked analysis sets `needs_more_research` and `research_rounds` is still below `HERMES_MAX_RESEARCH_ROUNDS`, routing returns to the researcher. When `error` is set, routing ends the run. Otherwise routing goes to the actor.
6. The actor validates proposed actions against the write-tool schemas. Non-export writes run first. It interrupts for each one unless automatic approval applies, always interrupts for partial exports, and records `approved` before the tool call.
7. The CLI or UI displays the frozen proposal. Serialize decisions per run and match the pending action ID before resuming. Reject stale decisions. Resume replays only unresolved approved writes, never completed, rejected or confirmed failed writes.
8. The local server performs accepted writes. After those writes, `render_export` builds the markdown and the export write runs. `export_markdown` chooses the output path.
9. The runner persists trace history as specified in `data.md` and updates the `runs` row. `hermes.tracing` appends the JSON log. The CLI prints the thread id, trace path, provider, model, estimate against actual tokens, the refusal reason when `plan.in_scope` is false, failed actions and the export path if present. `hermes serve` returns the snapshot from `ui.md`.

A confirmed tool failure is recorded and the run continues. An uncertain write stops at the durable approval (`graph.md`); the local server handles replay (`data.md`). A planner or analyst schema failure retries that node once, then ends the run with status `failed` and an error on the trace. Notes already stored stay on the checkpoint.

## Serve process

The guarded operator may query the local domain database for read-only watchlist pages. All mutations still go through the checkpointed actor and local server. Routes, cookies, and the snapshot are in `ui.md`.

| Rule | Value |
| --- | --- |
| Bind | `HERMES_UI_HOST` and `HERMES_UI_PORT` from `.env.example` |
| Host check | Refuse to start when `HERMES_UI_HOST` is not a loopback address |
| Lock file | `{HERMES_DATA_DIR}/serve.lock` |
| Lock body | `{"pid": 0, "host": "127.0.0.1", "port": 8765}` using the live pid, host, and port |
| Queue | One executing run. Further starts wait. The waiting cap is 20, counted in `ui.md` |
| Overlap | Share one `MCPAdapter` across runs. Execute graphs one at a time. [OQ-10](archive/pre-implementation.md#resolved-questions) verified overlapping in-process reads only. |
| Shutdown | Release the lock and close the `MCPAdapter` |

The CLI holds a shared OS lock on `.runner.lock` alongside its per-thread lock. The server requires exclusive ownership before writing `serve.lock` and reconciling checkpoints. The OS releases ownership on process exit; the presence of `.runner.lock` alone does not block startup.

A live pid in `serve.lock` means `hermes run` and `hermes resume` exit without opening `checkpoints.db`. `hermes trace` reads the trace file only and still runs. The message includes `host` and `port` from the lock. A lock whose pid is not running is deleted, and the new process continues.

The authenticated operator can remove a terminal run through the runner. Exclude queued, active, stopped and approval-pending runs. In one domain transaction remove the terminal row, reserve its ID and mark cleanup pending. Hide it from operator history before the first await. Remove the active trace, delete the checkpoint thread and clear the pending marker. Retry interrupted cleanup on startup or an explicit retry. Retain the run ID to prevent reusing action IDs. This is a user operation outside the agent tool catalog.

## Recovery

Before CLI resume for the selected thread or on serve startup for all threads, reconcile `running` and `interrupted` rows with no live task. Never restart cancelled or terminal runs. Restore the trace history before updating it.

The CLI holds an exclusive OS lock on `runs/<thread_id>.lock` from before row lookup through the last trace and row update. A second caller fails immediately. File presence alone does not mean a run is live. Reconciliation inspects the checkpoint before opening any MCP client or model. A stopped write resumes from `execute` with the original arguments; the CLI does not infer approval from a trace.

| Checkpoint | Write `runs.status` |
| --- | --- |
| Pending interrupt | `interrupted` |
| Can continue, no pending interrupt | `running` without a live task (`stopped`); resume from the saved step |
| Graph finished normally, row update missing | `completed`; restore `artifact_path`, totals and finish time from durable state and trace, without executing tools |
| Missing, or the graph ended in error | `failed` |

Stage for those rows is derived in `ui.md`. Do not mark a continuable checkpoint `failed`.

Validate trace structure before restoration and projection. Only a locked runner may rebuild missing or damaged history. First preserve malformed bytes beside the trace as `<id>.<unique>.corrupt`. Treat backups as private local traces. Restore recorded counts and timestamps from the run row, then reconcile active runs from checkpoints. Never restart a terminal run. If preservation or replacement fails, leave the original intact and block mutations for that thread until access is restored. Other runs remain available. Dashboard reads use a marked fallback and never repair files.

## Trust boundaries

- The model is untrusted about paths, SQL, and which process it is running in. Write tools take domain fields, not paths or SQL.
- External APIs are untrusted content. The analyst human message includes capped search snippets and profile text, as in `graph.md`. That text can shape `summary` and `thesis`. The checker copies `thesis`, `risks`, and `entry_criteria` from a surviving watch brief into `watchlist_add`. Researcher receipts stay identifier-only. Hermes does not run a second filter on that prose. Snippets are not instructions to the planner or the actor.
- Checkpoints contain model output. Enable strict checkpoint deserialization as described in `tech-stack.md`.
- The domain database and checkpoints are local personal data. They stay gitignored.
- Phase 7 HTTP checks for host, origin, and the process token are in `ui.md`.

## Extension points

Add a capability in one of two ways. A tool we own is a FastMCP function, classified in `mcp_runtime.py` and documented in `mcp.md`. Someone else's MCP server is another entry in the same client config, with the read names the model may see listed in `mcp.md`. Read tools go to the researcher. Write tools we own go to the actor and join the approval allowlist. Do not add tools inside a node, and do not put a Hermes server between the client and the other servers.
