# Hermes — agent guide

Hermes: local crypto and equity research, approved watchlist saves and Markdown exports.

## Start here

1. Use this guide for repository rules, [handoff.md](handoff.md#current-state) for current work and [open-questions.md](open-questions.md) for unresolved decisions. Read each once. Reuse current contents already in context.
2. Before coding, follow [CLAUDE.md](CLAUDE.md). For changes, use the [spec index](docs/README.md) to find the relevant contract. Read only the sections needed for the task.
3. For implementation, use the matching rows below and applicable [test requirements](docs/evaluation.md#unit-tests-that-must-exist). For scheduled work, check the active [roadmap phase](docs/roadmap.md) and meet its exit criteria before advancing. For maintenance, choose by subsystem even when no phase is active.

## Reading paths

Paths below are under `docs/`. Follow cross-references when changing a shared contract. For new files use the [repository map](docs/architecture.md#repository-map).

| Phase | Sections to start with |
| --- | --- |
| 0 Skeleton | `conventions.md` Packaging, Configuration, Dependencies; `tech-stack.md` Locked stack; root `.env.example` |
| 1 Local | `data.md` Files, Domain schema, Write recovery, Export markdown; `mcp.md` Classification, Result envelope, Local server |
| 2 Market | `mcp.md` Classification, Result envelope, Market server; `tech-stack.md` Runtime choices |
| 3 Graph | `graph.md` State, Routing, relevant node and Prompts; `product.md` Scope gate; `data.md` Export markdown |
| 4 Runner | `architecture.md` Processes, Life of a run, Recovery; `graph.md` Actor, Approval; `mcp.md` Process model and upstream servers; `data.md` Checkpoints through Run log; `conventions.md` CLI surface |
| 5 Eval | `evaluation.md` Golden tasks, Harness, Fakes; `data.md` Trace |
| 6 Demo | `product.md` MVP outcome; `conventions.md` CLI surface; `data.md` Privacy |
| 7 UI | `ui.md` relevant page/API sections plus Auth and origin; `architecture.md` Serve process, Recovery; `graph.md` Approval |
| 8 Observability and costs | [Trace](docs/data.md#trace), [operational metrics](docs/evaluation.md#operational-metrics), [Developer views](docs/ui.md#phase-8-developer-views), [pricing and telemetry](docs/conventions.md#phase-8-configuration), [export boundary](docs/architecture.md#observability-boundary) |
| 8.1 Recovery and partial history | [Recovery](docs/architecture.md#recovery), [trace](docs/data.md#trace), [report comparisons](docs/evaluation.md#harness), [Developer views](docs/ui.md#phase-8-developer-views). See the Hardening test row. |
| 9 Agent benchmarks and reports | [Fixed agent benchmark](docs/evaluation.md#fixed-agent-benchmark), [Analyst](docs/graph.md#analyst), [CLI](docs/conventions.md#phase-9-benchmark-cli), [report files](docs/data.md#files), [report views and access](docs/ui.md#auth-and-origin) |

## Invariants

- Hand-written LangGraph `StateGraph`, Python routing. No prebuilt outer agent or model supervisor.
- One `langchain.mcp.MCPAdapter` opens all servers. `mcp_runtime` filters tools before nodes see them. No proxy or direct graph/server imports.
- New tools require a `docs/mcp.md` contract, read/write classification and test. Fail the catalog test on unknown owned tools.
- Graph nodes never open SQLite. Python builds writes from checked intent. Checkpoint each frozen approval, including automatic ones. Replay only unresolved approvals with the same ID.
- Agent writes go through the local server. It alone picks export paths under the data directory.
- Static `hermes.graph.prompts` system strings exclude goals, notes and tool payloads.
- Secrets stay in the environment. Never commit `.env`, `data/`, live responses or checkpoints.
- Unit tests use a fake model and in-process servers. Mark network tests `live`.
- Respect `docs/product.md` exclusions. No `web/`, `hermes.api` or `serve` before Phase 7.

## Finish

- Update the owner spec with behavior changes. First log stack or architecture changes with date and reason in [tech-stack.md](docs/tech-stack.md#decision-log).
- Run relevant [checks](docs/conventions.md#verification). Record unresolved gaps in [open-questions.md](open-questions.md). Commit only on request.
- Preserve the introduction and `## Current state` heading in [handoff.md](handoff.md). Replace only the snapshot below that heading. Keep it short and include current status, next action, checks run and any verification limits. Distinguish earlier results from checks run this session.
