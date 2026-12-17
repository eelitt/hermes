# Hermes

Hermes is a local research and action agent for crypto and public equities. Give it a goal in natural language. It plans the work, collects evidence through MCP tools, writes a sourced analysis, and saves a watchlist.

Status: **specification**. The normative docs are in [`docs/`](docs/README.md). Application code has not been written. Agents that implement Hermes should start at [`AGENTS.md`](AGENTS.md).

## What it does

A run moves through four roles:

1. **Planner** splits the goal into steps.
2. **Researcher** calls read-only tools: web search, CoinGecko, Yahoo Finance, and, when configured, SEC filings and public GitHub activity.
3. **Analyst** compares the evidence, names risks, and proposes watchlist entries.
4. **Actor** saves the watchlist and exports a markdown note after approval.

Example goals:

- Research three AI-related crypto tokens with real product launches in the last 90 days. Compare tokenomics context, recent market data, and risks. Save a watchlist with entry criteria.
- Pull the latest available earnings context for NVIDIA and AMD, compare the snapshots, and draft a short risk/reward note.

Hermes does not place trades. "Action" means saving a watchlist item, saving a note, or exporting markdown.

## Stack

| Concern | Choice |
| --- | --- |
| Language | Python 3.12 |
| Workflow | LangGraph `StateGraph` |
| Tools | One MCP client (`MCPAdapter`) over stdio, connected to the servers Hermes writes plus optional EDGAR and GitHub |
| Models | xAI Grok by default, Ollama when configured |
| Memory | SQLite checkpoints for the graph, a second SQLite file for the watchlist |
| Interface | Typer CLI |

The locked decisions are in [`docs/tech-stack.md`](docs/tech-stack.md). Why each one won is in [`docs/stack-rationale.md`](docs/stack-rationale.md).

## Documentation

| Doc | Contents |
| --- | --- |
| [`AGENTS.md`](AGENTS.md) | Working rules and implementation order |
| [`docs/product.md`](docs/product.md) | Scope, users, and non-goals |
| [`docs/architecture.md`](docs/architecture.md) | Runtime and trust boundaries |
| [`docs/graph.md`](docs/graph.md) | State, nodes, and approval |
| [`docs/mcp.md`](docs/mcp.md) | Tool contracts |
| [`docs/roadmap.md`](docs/roadmap.md) | Phased delivery |

## Background

The original project brief is [`docs/idea.md`](docs/idea.md). It explains why Hermes focuses on MCP, LangGraph, and a research-to-action loop. The brief is not the spec.
