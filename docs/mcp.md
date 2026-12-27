# MCP tools

Owner: server process model and tool contracts. Last updated: 2026-12-27.

## Process model

`hermes.runs` holds `async with hermes.mcp_runtime.open_tools(settings) as (tools, gaps)` for the run. One `MCPConfig.mcpServers` map supplies FastMCP `ClientGroup` members to one `langchain.mcp.MCPAdapter`. Group startup is all-or-nothing, so the runtime first connects and checks discovery on each optional member under the tool timeout. Optional clients decline elicitation, which also lets the adapter reuse their open sessions without cloning. The adapter lists the surviving group once. Owned startup errors propagate. Phase 7 still uses one adapter; overlapping runs stay queued until OQ-10 is answered (`architecture.md`).

Stdio uses the SDK's default child environment plus explicit settings: the absolute `HERMES_DATA_DIR` for local, `TAVILY_API_KEY` and `COINGECKO_API_KEY` for market, and each optional server's own setting below. Credentials are never command arguments or gap details. `keep_alive=False` releases the subprocesses on context exit.

Hermes owns two FastMCP apps. Each has a `main` that calls `mcp.run()`. Neither imports `hermes.graph`.

| Module | Client entry | Permission |
| --- | --- | --- |
| `hermes.servers.market` | `market` | Read external data. No domain database and no export files. |
| `hermes.servers.local` | `local` | Watchlist, notes, and exports under `HERMES_DATA_DIR`. No market HTTP and no `yfinance`. |

```python
[sys.executable, "-m", "hermes.servers.market"]
[sys.executable, "-m", "hermes.servers.local"]
```

`mcp_runtime` filters the combined tool list before any node sees it. Owned names must match `READ_TOOLS` and `WRITE_TOOLS`. Upstream names must match the allowlist below. Every other name is dropped, including writes from GitHub or EDGAR. The researcher receives the kept read tools. The actor receives `WRITE_TOOLS` only.

## Other people's servers

These are optional entries in the same client config. They are not wrapped by a Hermes server.

| Server | Client entry | Enabled when | Read tools the model may see |
| --- | --- | --- | --- |
| `npx -y @cyanheads/secedgar-mcp-server@0.23.1` (`npx.cmd` on Windows, Node 24+) | `edgar` | `EDGAR_USER_AGENT` is `Hermes <email>` | `edgar_secedgar_company_search`, `edgar_secedgar_search_filings`, `edgar_secedgar_get_filing`, `edgar_secedgar_get_snapshot`, `edgar_secedgar_get_insider_transactions` |
| Official `github-mcp-server stdio --read-only --toolsets=repos` on PATH | `github` | `GITHUB_PERSONAL_ACCESS_TOKEN` is set | `github_search_repositories`, `github_get_file_contents`, `github_list_commits`, `github_get_commit`, `github_list_releases`, `github_get_latest_release`, `github_get_release_by_tag` |

The SEC requires that User-Agent on every request. No SEC account is required. Issues, pull requests, and any other GitHub write are dropped by the filter. EDGAR tools that query tables or run SQL are dropped too. CoinGecko's hosted MCP server is not in the config. Crypto tools on `market` are the crypto surface.

Names verified by Windows stdio `tools/list` on 2026-12-19 with EDGAR 0.23.1 and GitHub 2.4.1, using placeholders and no service calls. Use a GitHub token limited to public repositories: read-only mode limits operations, not repository visibility. Missing settings omit the server without a gap. Optional startup failures yield only the server name (`edgar` or `github`) in `gaps` for the runner to trace. Offline tests use fake servers to check allowed reads, forbidden writes, wrong-server names, discovery failure and routing.

## Classification

`hermes.mcp_runtime` defines `UPSTREAM_READS` (the namespaced strings above) and two owned frozensets:

```python
READ_TOOLS = frozenset({
    "search_web",
    "crypto_search",
    "crypto_quote",
    "crypto_profile",
    "equity_search",
    "equity_quote",
    "equity_profile",
    "equity_snapshot",
    "watchlist_list",
})

WRITE_TOOLS = frozenset({
    "watchlist_add",
    "note_save",
    "export_markdown",
})
```

A test starts `market` and `local` in-process, lists tools, and asserts that the discovered names equal `READ_TOOLS | WRITE_TOOLS` and that the two sets are disjoint. `market` exposes every read tool except `watchlist_list`. `local` exposes `watchlist_list` and `WRITE_TOOLS`. Adding a tool without updating both the set and this document fails that test.

FastMCP `ClientGroup` exposes `market_<tool>` and `local_<tool>` through one `MCPAdapter`. Verify the server and name together before comparing the unprefixed catalog. Calls through the adapter use the transport name.

The researcher receives `READ_TOOLS` plus the upstream reads the filter kept. The actor receives `WRITE_TOOLS`. `watchlist_list` stays on the read side. Upstream tools are never given to the actor.

## Result envelope

Owned tools return this shape and catch upstream failures inside the tool. Reserve Python exceptions for bugs. Optional tools retain their native MCP results.

```json
{"ok": true, "data": {}}
{"ok": false, "error": {"code": "not_found", "message": "..."}}
```

Error codes: `invalid_input`, `not_found`, `rate_limited`, `timeout`, `empty_results`, `access_challenge`, `upstream`, `ticker_conflict` (local watchlist only).

Truncate long text in the server. Search snippets are at most 500 characters. Coin descriptions stored in `data` are at most 1200 characters. Queries are at most 500 characters.

## Market server

Module `hermes.servers.market`. Read-only. A tool on this server that opens `hermes.db` or writes an export fails the server test.

### `search_web`

`search_web(query: str, max_results: int = 5, news: bool = False, provider: Literal["ddgs", "tavily", "yahoo"] | None = None) -> data`

| Field | Type |
| --- | --- |
| `provider` | `"tavily"`, `"ddgs"` (DuckDuckGo) or `"yahoo"` (Yahoo via DDGS) |
| `results` | list of `{title, url, snippet}` with optional `published_at` (UTC ISO timestamp) |

`news=true` selects the provider’s news search for the past month. Preserve a parseable publication timestamp from the provider. Never use retrieval time as publication time. `max_results` is clamped to 1..8. Direct calls default to Tavily when configured and DDGS otherwise. The graph selects DuckDuckGo first and charges a separate read for configured Tavily or keyless Yahoo fallback. Explicit Tavily without a key returns `invalid_input`. Classify observable challenge responses separately. A wrapper reporting only no results yields `empty_results`. Never include raw provider errors in the envelope. `search_web` does not fetch arbitrary URLs.

### Crypto tools

CoinGecko. Cache identical GETs in memory for 60 seconds per process. Quote and profile share the `/coins/{coin_id}` response. Cache hits retain the original retrieval timestamp.

`crypto_search(query: str) -> data.matches[]` with at most five `{coin_id, symbol, name}`.

`crypto_quote(coin_id: str) -> data`

| Field | Notes |
| --- | --- |
| `coin_id`, `symbol`, `name` | From the upstream payload |
| `price_usd`, `market_cap`, `volume_24h` | Numbers or null |
| `change_24h_pct`, `change_30d_pct` | Numbers or null |
| `as_of` | ISO timestamp of the call |

`crypto_profile(coin_id: str) -> data` with upstream `coin_id`, `symbol`, `name`, `categories`, `description`, `homepage`, `genesis_date`. Missing upstream fields are null. Keep request identifiers separate from returned identifiers. An asset response without a usable source key (`coin_id` or equity `symbol`) returns `upstream` instead of creating an anonymous source.

Validate `coin_id` as `^[a-z0-9-]{1,80}$` before calling the network.

### Equity tools

`equity_search(query: str)` is a read-only Yahoo Finance search. Return `matches` containing up to ten equities with uppercase `symbol`, issuer `name`, distinct `short_name` when available and `exchange`. Exclude other instruments, malformed symbols and incomplete rows. Empty candidate lists from either market search and empty web searches return `empty_results`. A candidate alone cannot establish a listing or authorize a write.

`yfinance` is imported only for these tools.

Use the `symbol` returned by `Ticker.info`, never a Hermes fallback to the request. This identifies the result at the library boundary, not an independent Yahoo identity check: `yfinance` 1.9.0 can populate `symbol` from the requested ticker.

`equity_quote(symbol: str)`, `equity_profile(symbol: str)`, and `equity_snapshot(symbol: str)`. Validate symbols as `^[A-Z][A-Z0-9.-]{0,9}$` after uppercasing. Missing upstream fields are null. These tools do not invent prices, volume, insider trades, or earnings figures. Insider filings, when they are cited, come from the EDGAR server. Do not fill quote, profile, or snapshot fields from memory or from a search snippet inside these tools.

`equity_quote(symbol: str) -> data`

| Field | Notes |
| --- | --- |
| `symbol` | Uppercased |
| `price` | Number or null |
| `currency` | String or null |
| `as_of` | ISO timestamp of the call |

`equity_profile(symbol: str) -> data`

| Field | Notes |
| --- | --- |
| `symbol` | Uppercased |
| `sector` | String or null |
| `industry` | String or null |
| `summary` | What the company sells, truncated to 1200 characters, or null |

Snapshot `data` fields, each nullable when `yfinance` omits it:

- `symbol` (required source key), `short_name`, `currency`
- `market_cap`, `average_volume`
- `trailing_pe`, `forward_pe`
- `revenue_growth`, `profit_margin`
- `last_earnings_date`, `trailing_eps`, `forward_eps`
- `as_of`

`average_volume` is average share volume.

## Local server

Module `hermes.servers.local`. Uses `hermes.domain.db`. Creates tables on startup. Enables SQLite WAL mode. A tool on this server that calls CoinGecko, Tavily, DuckDuckGo, Yahoo, or `yfinance` fails the server test.

`watchlist_list(limit: int = 20, keys=None) -> data` returns `items` with stored fields, newest update first, and `has_more`. Both list and add return `risks` as an array instead of the storage column `risks_json`. Without keys clamp `limit` to 1..100 and flag omitted rows. With `keys`, accept 1..100 distinct `{asset_type, symbol}` pairs, uppercase symbols and return all exact matches regardless of `limit`, with `has_more=false`. Only a complete successful result establishes absence for covered keys.

Every write takes `source_run_id` matching `^[A-Za-z0-9_-]{1,80}$` and `action_id` equal to that ID followed by `:` and the zero-based decimal action index. The actor supplies both, never the model. Apply [write recovery](data.md#write-recovery) before changing data.

`watchlist_add(...)` upserts on `(asset_type, symbol)` and returns the stored row. In the same write transaction, reject a different crypto `coin_id` for an existing key with `ticker_conflict`, naming the symbol and both IDs. Leave the entire existing row untouched. Arguments in addition to the common IDs:

| Field | Rule |
| --- | --- |
| `asset_type` | `crypto` or `equity` |
| `symbol` | 1..20 characters, stored uppercased |
| `name` | 1..120 characters |
| `thesis`, `entry_criteria` | 1..2000 characters |
| `flip_if` | 1..300 characters. The fact that would change a watch into a pass |
| `coin_id` | Required for `crypto`. Matches `^[a-z0-9-]{1,80}$`. Omitted for `equity` |
| `risks` | 1..8 strings, each 1..300 characters |
| `confidence` | `low`, `medium`, or `high` |

`note_save(title, body_markdown, tags, source_run_id, action_id)` inserts a note using `action_id` as the stored `idempotency_key` and returns the integer `data.id`. `title` is 1..160 characters. `body_markdown` is at most 50_000 characters. `tags` holds at most 8 strings of 1..80 characters each.

`export_markdown(title, body_markdown, source_run_id, action_id)` atomically publishes `exports/<source_run_id>.md` under `HERMES_DATA_DIR`. The tool has no path argument. Require a nonempty single-line title, `# {title}` on the first line and the remaining headings in `data.md` in order. Return the absolute `data.path` on first publication or identical replay. Never overwrite different content.

Local validation errors return `invalid_input`. SQLite and filesystem operation failures return `upstream` without exposing storage details.

## Server skeleton

```python
from fastmcp import FastMCP

mcp = FastMCP("HermesMarket")

@mcp.tool
def search_web(query: str, max_results: int = 5, news: bool = False, provider: Literal["ddgs", "tavily", "yahoo"] | None = None) -> dict:
    ...

def main() -> None:
    mcp.run()

if __name__ == "__main__":
    main()
```

Set MCP annotations `readOnlyHint` on read tools and `destructiveHint` on write tools when the installed FastMCP version supports them. Approval still follows the allowlist in `graph.md`.
