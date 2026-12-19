# Hermes — agent guide

Hermes: local crypto and equity research, approved watchlist saves and Markdown exports.

## Start here

1. Read `handoff.md`, `open-questions.md`, then this guide. Reuse current contents already in context.
2. Before coding, all agents follow [CLAUDE.md](CLAUDE.md). For changes, read the relevant [owner spec](docs/README.md), not the whole directory.
3. For implementation, read only the active [roadmap phase](docs/roadmap.md), its sections below and applicable [test rows](docs/evaluation.md#unit-tests-that-must-exist). Meet its exit criteria before advancing.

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
- Run relevant [checks](docs/conventions.md#verification). Record gaps in `open-questions.md` and replace the `handoff.md` snapshot. Commit only on request.
