# Pre-implementation history

Historical reference only. For current requirements use the [spec index](../README.md). Decision IDs refer to the [decision log](../tech-stack.md#decision-log).

## Session history

All sessions below stopped before Phase 0.

### 2026-12-17

- Wrote the specification, agent guide, environment template, ignore rules, stack rationale and open questions. Corrected the hosted provider to xAI Grok.
- Specified a single MCP client with client-side filtering (D12), a Phase 7 operator UI (D13), and two owned servers (D14).
- Added asset briefs, confidence basis, flip conditions, watchlist history, equity profiles, quotes and average volume.
- Defined code-generated facts and exports, static prompts, checker, traces, JSON log, progress events and timeout settings (D15).
- Specified planned-read checks and documented limits on payload matching, prose verification and snippet influence (D16). Confirmed Python, reasoning effort and model configuration (D17–D19).

### 2026-12-19

- Confirmed the strict checkpoint switch, xAI-only provider and keyless CoinGecko access. Rewrote the stack rationale and linked coding instructions.
- Specified approval recovery, ticker conflicts, per-asset research budgets and stronger evaluation gates (D21–D24). Runtime verification remained pending.
- Cleaned the original brief, removed public links to it, made `.env.example` trackable and updated the public README with badges, status, workflow and engineering decisions.

## Resolved questions

| ID | Date | Resolution at the time |
| --- | --- | --- |
| OQ-1 | 2026-12-17 | Python retained; switching to TypeScript would require a rewrite (D17). |
| OQ-2 | 2026-12-17 | Uppercase `symbol`, unique `(asset_type, symbol)`. Crypto stores the quote's CoinGecko ID; equity leaves it null. |
| OQ-3 | 2026-12-17 | `HERMES_LLM_REASONING_EFFORT=medium` (D18). |
| OQ-4 | 2026-12-17 | Operator sets `HERMES_LLM_MODEL` alongside `XAI_API_KEY`. No pinned ID or live setup check (D19). |
| OQ-5 | 2026-12-19 | `langgraph-checkpoint` 4.4.1 with `langgraph-checkpoint-sqlite` 3.2.0: strict mode off when unset, on with `LANGGRAPH_STRICT_MSGPACK=true`. Application startup is a separate check, OQ-11. |
| OQ-6 | 2026-12-19 | xAI only. No Ollama, `langchain-ollama` or `HERMES_LLM_PROVIDER` (D20). |
| OQ-7 | 2026-12-19 | Keyless CoinGecko `/ping`, `/simple/price`, `/coins/markets`, `/coins/bitcoin` and `/search` returned 200. Demo limit about five calls/minute/IP; 429 maps to `rate_limited`. |
| OQ-8 | 2026-12-19 | Windows `uv run --offline`: 11 owned tools alone, 11 plus a gap with GitHub unavailable, and 23 with temporary EDGAR 0.23.1 and GitHub 2.4.1 packages. `watchlist_list` succeeded in all three cases. Placeholder settings tested discovery, not authenticated operations. |
| OQ-9 | 2026-12-17 | One filtered MCP client, optional EDGAR and read-only GitHub, no proxy or hosted CoinGecko server (D12). |
| OQ-10 | 2026-12-19 | `tests/test_adapter_overlap.py` passed offline on Windows. Two fake-model graphs shared one real `MCPAdapter`. The in-process FastMCP server held the first `watchlist_list` reply until the second graph finished. Each graph received only its own equity row and proposed its own action ID. This covers reads, not stdio or concurrent writes. `serve` remains serialized. |
| OQ-11 | 2026-12-19 | `tests/test_config.py`: fresh processes with no `.env` and with the template both blocked unregistered model reconstruction through `AsyncSqliteSaver.serde`. False in either source failed before checkpoint import. |
| OQ-12 | 2026-12-19 | `tests/test_runs.py` restarted processes before dispatch, after losing a committed reply, at the next approval and after graph completion. One watchlist effect, one receipt, preserved history and token counts, final export and reconciled run row. |
| OQ-13 | 2026-12-19 | Replay unresolved approved writes by stable ID on resume. Confirmed failures are terminal for that action (D21). |
| OQ-14 | 2026-12-19 | Reject conflicting crypto IDs without replacing the existing ticker (D22). |
| OQ-15 | 2026-12-19 | Live `crypto-search-02` passed in isolation after discovery receipt and prompt changes. One search returned five matches; the quote, completed save and stored row agreed on the same CoinGecko ID. |
