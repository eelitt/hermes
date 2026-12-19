# Hermes

Hermes is a local research assistant designed to turn a question about stocks or crypto into a sourced Markdown report and a watchlist you approve. It does not place trades.

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](docs/tech-stack.md)
[![LangGraph StateGraph](https://img.shields.io/badge/LangGraph-StateGraph-1C3C3C?logo=langgraph&logoColor=white)](docs/graph.md)
[![MCP via FastMCP](https://img.shields.io/badge/MCP-FastMCP-4B5563?logo=modelcontextprotocol&logoColor=white)](docs/mcp.md)
[![xAI Grok](https://img.shields.io/badge/xAI-Grok-18181B)](docs/stack-rationale.md#why-xai-grok)
[![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)](docs/data.md)

**Status: Specification.** The [research CLI](#install) is available for development. Live evaluation and demo verification are still ahead.

[Architecture](docs/architecture.md) · [Stack decisions](docs/stack-rationale.md) · [Evaluation](docs/evaluation.md) · [Roadmap](docs/roadmap.md)

## Install

With [uv](https://docs.astral.sh/uv/) and Python 3.12, run from the repository root:

```powershell
uv sync
uv run hermes --help
uv run pytest
```

CLI help and offline tests need no `.env` or API keys.

For live research, copy `.env.example` to `.env` and set `XAI_API_KEY` and `HERMES_LLM_MODEL`. Grok requests are paid. Run from the same directory when resuming:

```powershell
uv run hermes run "Compare Bitcoin and Ethereum for next week." --thread weekly
uv run hermes trace weekly
uv run hermes watchlist
```

Each write prompts separately. If the process stops, use `uv run hermes resume weekly`. A previously approved write with an uncertain result retries under its original ID. `--yes` approves all remaining writes. Start a new run with a new thread ID, or omit `--thread` to generate one.

## Example workflow

> Compare Bitcoin and Ethereum for the next week. Explain the risks and save the ones worth watching.

The planned workflow splits the request across four roles:

1. **Planner** lists the evidence needed for each coin.
2. **Researcher** checks the existing watchlist and retrieves quotes and profiles from CoinGecko. A missing Ethereum quote stays visible even if Bitcoin's lookup succeeds.
3. **Analyst** explains the risks, gives each asset a **watch** or **pass** verdict, and states what would change that verdict.
4. **Actor** asks for approval before each save, then offers a Markdown report showing the evidence, gaps, and actions taken.

## Engineering decisions

- **Python controls the workflow.** A hand-written [LangGraph state graph](docs/graph.md) decides when to retry a lookup, request approval, or stop. Grok writes the analysis; Python copies snapshot figures directly from tool results.
- **Research and writes stay separate.** One [Model Context Protocol (MCP) client](docs/mcp.md) connects to a read-only market server and a local storage server. The researcher cannot save data or choose file paths.
- **An interrupted save can resume safely.** [SQLite checkpoints and write receipts](docs/data.md#write-recovery) let Hermes recover an approved save after a lost reply without applying the change twice.
- **Tests check outcomes.** The [evaluation plan](docs/evaluation.md) combines offline tests using a scripted model with five live tasks that check asset identities, tool use, unwanted writes, and exports.

## Planned stack

- **Runtime:** Python 3.12, uv, Pydantic, Typer CLI
- **AI and tools:** LangGraph, LangChain, xAI Grok, FastMCP over standard input and output
- **Data sources:** CoinGecko, Yahoo Finance via `yfinance`, Tavily or DuckDuckGo, optional SEC EDGAR and GitHub
- **Storage and testing:** SQLite, pytest, Ruff, Pyright

Watchlists, checkpoints, and exports stay on the user's machine. Live research requires internet access and a paid xAI API key.

[Full documentation](docs/README.md) · [Product scope](docs/product.md) · [Package versions](docs/tech-stack.md) · [Implementation guide](AGENTS.md)
