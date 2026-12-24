# Roadmap

Owner: delivery order. Last updated: 2026-12-24.

Phases are sequential. Start the next phase when the current exit criteria are true. Parallel work inside a phase is fine.

## Phase 0 — Skeleton

- `pyproject.toml`, `uv.lock`, src package, console script, ruff, pyright, pytest.
- `Settings` matches `.env.example`, including `HERMES_MODEL_TIMEOUT_SECONDS` and `HERMES_TOOL_TIMEOUT_SECONDS`.
- README status remains "specification" until Phase 6, with a pointer at how to install.

Exit: the four [standard commands](conventions.md#verification) succeed without API keys. Include an offline smoke test and verify effective strict checkpoint loading in a clean process (`evaluation.md`, OQ-11). Do not call xAI to validate a model ID.

## Phase 1 — Domain and local server

- Schema from `data.md`.
- Local MCP tools from `mcp.md`.
- In-process tests for upsert, validation, and export confinement.

Exit: offline tests cover upsert, ticker conflict, exact lookup beyond row 20, validation, transactional replay of both database writes and atomic, confined export replay. The global catalog test lands in Phase 2.

## Phase 2 — Market server

- Search, crypto, and equity contracts in `hermes.servers.market`, with mocked HTTP and a mocked `yfinance`.
- Provider fallback for search. Test source identifiers, missing names and nullable fields.
- Global catalog test across `market` and `local`.

Exit: `uv run pytest` passes offline. A manually invoked live quote against CoinGecko and one equity symbol is recorded in the Phase 6 transcript, not in the default test run.

## Phase 3 — Graph

- State, prompts, four nodes, routing.
- Fake-model tests cover the happy path, the research retry, the out-of-scope refusal, a failed tool envelope, the checker, and the system-message split.

Exit: offline graph tests reach proposals and cover per-asset gaps, timestamps, both budget limits, unknown membership, mixed goals and discarded model actions. Brief facts equal projected notes. A sentinel goal is absent from every system message.

## Phase 4 — Runs a person can resume

- One stdio `MCPAdapter` whose config lists the owned servers and, when set, EDGAR and GitHub.
- The client filter drops any upstream tool that is not on the read allowlist. A fake extra server covers that case. Visible EDGAR and GitHub tool names are written into `mcp.md`.
- `AsyncSqliteSaver`, interrupt, `run`, and `resume`.
- Trace file, JSON log, and `runs` row. Timeouts are enforced here.
- Run orchestration lives in `hermes.runs`. The CLI calls it. The graph receives tools and does not open MCP or SQLite.

Exit: with auto-approve off, approve a watchlist write and export separately. Pass the restart cases in `evaluation.md` with a fake model and local server. Only unresolved approved actions replay. `hermes trace` shows preserved history and confirmed failures. Separately verify Windows stdio startup under `uv run`, including configured optional servers and recovery from one unavailable optional server (OQ-8). Keep live checks out of default pytest.

## Phase 5 — Evaluation

- Five golden tasks from `evaluation.md`.
- `hermes eval` prints the metrics, including provider, model, estimate, and actual tokens, and returns a non-zero code on a structural miss.

Exit: the fake harness rejects missing assets, forbidden writes, failed saves and a wrong refusal flag. The CLI command is wired for a live model.

## Phase 6 — Demo

- README install steps, one real command, and a redacted transcript.
- Sample export committed only if it contains no secrets and no personal data. Prefer generating it during the demo over committing a stale one.

Exit: a reader can install Hermes, run one in-scope goal, and see a watchlist row.

## Phase 7 — Operator UI

Start after Phase 6's exit criteria. The contract is `ui.md`.

- `hermes serve` and the `web/` client.
- The CLI and `hermes serve` both call `hermes.runs`.

Exit: a keyless fake-model API test streams a snapshot, approves two saves separately, rejects a stale decision for the first while the second waits, then approves export and reads `artifact_path`. `hermes run` works without `serve.lock`. The `web` build succeeds. No browser required.

## Phase 8 — Observability and cost accounting

1. Persist versioned spans and recover approvals and invocation history.
2. Record tokens, provider charges, rate estimates and coverage.
3. Inspect live and historical traces from Developer.
4. Aggregate operational reliability, latency, usage and cost.
5. Retain sanitized evaluation timelines and compare reports.
6. Export metadata through optional OTLP/HTTP.
7. Demonstrate the workflow offline with fake data.

Exit when the offline recovery, accounting, privacy, dashboard and exporter tests pass, the web build succeeds and the demo shows a retry, an approval and a regression.

## Phase 8.1 — Observability hardening

Preserve partial usage, checkpoint decision times, isolate damaged files and compare task sets and cost coverage. Exit when recovery preserves original bytes and exactly-once effects, incomplete metrics are labeled, the offline demo shows the edge cases and both dependency configurations, static checks and web build pass.

## Phase 9 — Agent evaluation and transparency

Run 20 fixed scenarios across models, score evidence and pre-check decisions, compare attempts in Developer and automatically publish complete local reports. Exit when offline tests cover every scenario, publication rules, privacy and backward compatibility, both views work on mobile and desktop, static checks and the web build pass. Paid verification is optional.

## Later

Open a new decision before starting any of these.

- Further MCP servers, each as another client-config entry with a read allowlist. EDGAR already covers insider filings.
- Optional modules for ice hockey or disc golf, each as its own MCP server and its own scope-gate rule.
- Streamable HTTP transport for the same servers.
- The operator UI is Phase 7 (`ui.md`).
- Direct LangSmith integration.

Trading, wallet access, and a generic shell stay out of Hermes.
