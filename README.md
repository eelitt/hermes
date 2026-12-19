
# Hermes

Hermes is a local research assistant designed to turn a question about stocks or crypto into a sourced Markdown report and a watchlist you approve. It does not place trades.

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](docs/tech-stack.md)
[![LangGraph StateGraph](https://img.shields.io/badge/LangGraph-StateGraph-1C3C3C?logo=langgraph&logoColor=white)](docs/graph.md)
[![MCP via FastMCP](https://img.shields.io/badge/MCP-FastMCP-4B5563?logo=modelcontextprotocol&logoColor=white)](docs/mcp.md)
[![xAI Grok](https://img.shields.io/badge/xAI-Grok-18181B)](docs/stack-rationale.md#why-xai-grok)
[![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)](docs/data.md)

<img width="1888" height="875" alt="hermes done" src="https://github.com/user-attachments/assets/d0d2da8c-3072-4b3a-a160-14442e1ec397" />
<img width="1905" height="912" alt="hermes approval 3" src="https://github.com/user-attachments/assets/df68c40b-57a0-4c07-95bf-e3cfecc58502" />
<img width="1877" height="913" alt="hermes approval 2" src="https://github.com/user-attachments/assets/dfb3d1e5-3e63-4f05-a00a-c477526f2f4a" />
<img width="1894" height="769" alt="hermes approval" src="https://github.com/user-attachments/assets/85a8a73d-086a-4d93-a6dd-b808c4166bf7" />
<img width="1917" height="833" alt="hermes analysis" src="https://github.com/user-attachments/assets/a28b4606-f15e-4d95-8f52-9eef2a5f0ab7" />
<img width="1898" height="800" alt="hermes_research" src="https://github.com/user-attachments/assets/def83ae5-b06a-4ad6-9dfd-1b9556526055" />
<img width="1906" height="685" alt="hermes planning" src="https://github.com/user-attachments/assets/45d6930b-a7a8-4199-9461-07e73aa751dd" />
<img width="1894" height="906" alt="hermes_detail" src="https://github.com/user-attachments/assets/c57e2b8c-2777-4fb9-847a-a266f833a539" />

Try the [live NVDA demo](#live-nvda-demo) to save a watchlist entry and generate a report, or run the [evaluation suite](#live-evaluation) with temporary storage.

[Architecture](docs/architecture.md) · [Stack decisions](docs/stack-rationale.md) · [Evaluation](docs/evaluation.md) · [Roadmap](docs/roadmap.md)

## Install

With [uv](https://docs.astral.sh/uv/) and Python 3.12, run from the repository root:

```powershell
uv sync --locked
uv run hermes --help
uv run pytest
```

CLI help and offline tests need no `.env` or API keys.

## Local operator UI

For live runs, set up `.env` as in the [NVDA demo](#live-nvda-demo). From the repository root, build the page with Node.js 24 and start the local server:

```powershell
npm --prefix web ci
npm --prefix web run build
uv run hermes serve
```

Open [127.0.0.1:8765](http://127.0.0.1:8765/) or the URL printed at startup. The page sets its own session cookie. Keep the printed API token private. Only the last command is needed on subsequent starts unless the web client changes.

Start a run in **Detail**, review each proposed write, and use **Board** to follow queued and active runs. The page defaults to a plain-language **Normal** view; switch to **Admin** for the technical run record. The page defaults to manual approval. The server uses the same data directory as the CLI. Stop it with Ctrl+C before using `hermes run` or `hermes resume` there. `hermes trace` and `hermes watchlist` remain available.

## Live NVDA demo

If you don't already have a `.env`, run `Copy-Item .env.example .env`. Set `XAI_API_KEY` and `HERMES_LLM_MODEL` in `.env` (tested with `grok-4.3`). **Grok calls are paid.** One research run can make several calls.

In a fresh PowerShell window at the repository root, use a separate data directory so the demo won't change your regular watchlist. These settings last until you close the window. The files persist.

```powershell
$env:HERMES_DATA_DIR = './data/demo/phase6'
$env:HERMES_LLM_REASONING_EFFORT = 'low'
$env:HERMES_MODEL_TIMEOUT_SECONDS = '120'
uv run hermes run "Research NVDA's company profile and quote. Save NVDA to my watchlist with entry criteria and risks." --thread nvda-demo
```

Review `watchlist_add` and `export_markdown` separately. Enter `y` for each write you want to approve. After the run exits, check the saved row and open the report:

```powershell
uv run hermes watchlist
Get-Content .\data\demo\phase6\exports\nvda-demo.md
```

Redacted transcript from 2026-12-19. This run used `--yes` to approve all writes automatically. Logs, the absolute path prefix and most watchlist fields are omitted.

```text
Thread: nvda-demo (completed)
Trace: data\demo\phase6\runs\nvda-demo.json
Model: grok / grok-4.3
Tokens: estimated prompt 3648, actual prompt 4454, completion 2423
Export: …\data\demo\phase6\exports\nvda-demo.md

PS> uv run hermes watchlist
[
  {
    "asset_type": "equity",
    "symbol": "NVDA",
    …
    "source_run_id": "nvda-demo",
    …
  }
]
```

The `source_run_id` ties the row to the run. If no row appears, check `uv run hermes trace nvda-demo` for failed tools and the report for gaps or a `pass` verdict. A completed run doesn't guarantee a save.

To resume an interrupted run, use `uv run hermes resume nvda-demo` with the same data directory. An approved write with an uncertain result retries under its original ID. For a new run, choose a new thread ID or omit `--thread` and use the printed export path.

## Live evaluation

`uv run hermes eval --limit 1` runs the Bitcoin and Ethereum task. Omit `--limit 1` to run all five tasks. The xAI API is paid: **one Grok run per golden task**, with multiple model calls possible per run.

Each task auto-approves writes in a fresh temporary directory, leaving your watchlist untouched. Hermes prints the JSON report and saves it to `data/evals/<timestamp>.json`. A nonzero exit means a run or [required check](docs/evaluation.md#harness) failed.

## Example workflow

> Compare Bitcoin and Ethereum for the next week. Explain the risks and save the ones worth watching.

Hermes splits the request across four roles:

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
