# Evaluation and tests

Owner: the harness, golden tasks, and required automated tests. Last updated: 2026-12-27.

## Research and approval regression cases

Reproduce the failed company run synthetically with omitted intent, empty topics, a missing model public query, unrelated watchlist entries, repeated web failures and unsupported private-status prose. When the goal names the subject, repair that omitted query from the goal and continue. Repair a rewritten company name, a copied `research` query, an empty in-scope step list, and a price goal that names a company without an asset. Keep a planner rejection when the goal has no public subject, when the query names a different company, and when the query is private. If the analyst summary still leaks workflow text after retry, keep the sourced analysis. A named-asset research goal still fetches quote, profile, snapshot and news when the model omits intent, topics or tools. Require bounded provider attempts, independent text and news availability, Tavily recovery, ambiguous and corroborated Yahoo matches, no analyst model or actor for insufficient evidence, and manual-only partial exports even after automatic resume. Check legacy snapshots and approvals. Run live connectivity checks separately without saving responses. Benchmark fixture version 2 adds synthetic news for substantive research.

Exercise brand and legal-name mismatches with and without a corroborating model search. Verify provisional snapshot isolation, promotion without a second snapshot, independent watch checks, keyless Yahoo fallback and alternate queries. Repeated empty results must leave deep searches available. Repeated provider failures must stop only the affected channel. A company-name goal whose Yahoo matches include a primary `NMS` or `NYQ` listing plus a same-issuer cross-listing must bind the primary symbol, search that ticker and exchange, then fetch quote, profile and snapshot before news. The brief must keep the snapshot issuer name and profile introduction when those reads succeed, and identity stays checked only with a planned listing excerpt. Leave different unsuffixed tickers unquoted until a listing excerpt picks one. Leave same-issuer foreign-only listings unquoted until an excerpt uniquely verifies one symbol. A unique primary listing may still be quoted when web listing search fails, but identity stays unchecked and no watch is proposed. When the remaining budget cannot cover news, still attempt quote, profile and snapshot first. A company-name plan that guesses a ticker and adds a second unbound snapshot step must drop the guessed ticker and extra snapshot, still quote the primary listing, keep identity unchecked without a listing excerpt, and omit false market-check, duplicate planned-research and news-missing limitations when news succeeded. A failed news search still reports that recent events may be missing.

Under sustained search pressure verify the standard eight-read limit, legacy twelve-read deep runs and new twenty-read deep runs. Exercise both providers for background, news, primary sources and events before spending spare reads on reformulations. Check that CLI and operator resume retain the original limit.

Exercise mixed-asset profile gaps, invalid prices, conflicting crypto IDs, unrelated listing results, summary correction, citation categories, and, on deep runs, cases plus speculative and unsupported dates. Standard research omits bull, bear and event findings. Test both read budgets, news reservation, depth persistence through approval and interrupted deletion across the database, trace and checkpoint boundaries. Run local comparison tests for baseline selection and removal, units, missing dates and identity mismatches.

Check web-only introductions, profile fallback without duplicate export text and terminal deletion across restart. Verify pending approval protection, checkpoint removal, ID reservation and retained saves.

Use synthetic uncertain SPCX research, conflicting symbols, fabricated references, missing dates, news failures and price-only goals. Assert topic coverage or limitations, preservation of analytical risks without saves and bounded retries. When a quote or profile snapshot is present, keep the model summary even if catalysts or news are missing, omit bull, bear and event findings on standard research, and do not describe that snapshot as unverified. Research with a profile snapshot stays complete when the price is missing; a price-only lookup without a verified price stays partial. A named asset with no market snapshot keeps the run partial. Listing checks use planned excerpts even when those excerpts fall outside the analyst window. Missing market data still fails or stays partial. Price-only named-asset lookups skip news. Deep searches wait until the core snapshot exists. Company discovery still refuses to quote an unresolved listing. Exercise guarded watchlist browsing, pagination and search. Confirm reading pending analysis leaves the decision untouched, skipping all writes preserves the findings and skipping watchlist while accepting export writes only the reviewed file.

## Principles

- Unit tests never call xAI Grok, CoinGecko, Tavily, DuckDuckGo, or Yahoo Finance.
- Graph tests inject a fake chat model that returns scripted structured responses and scripted tool calls.
- MCP tests construct FastMCP objects and call tools in-process, with HTTP mocked at the client boundary.
- `pytest -m live` is the only path that may use the network. Live tests are optional and skipped when their API key is absent.
- The default eval harness does not call a judge model. It checks structure, tool use, and artifacts.

## Operational metrics

Compute these from the same timeline for operational and golden runs. Keep their populations separate. Show counts and denominators. An empty denominator has no rate. Use the median and nearest-rank p95 over known durations.

| Measure | Population |
| --- | --- |
| Completion | Completed / completed, failed and cancelled. Show refusals and cancellations separately. |
| Reliability | Successful / confirmed tool attempts. Count uncertain writes separately. Split by tool with call duration and direct fees. |
| Research | Mean turns, mean completed rounds and depth counts over in-scope terminal runs with known values |
| Approval | Manual approvals / resolved manual decisions. Automatic share uses all resolved decisions. Measure manual wait from interruption to checkpointed decision. |
| Retry | Structured correction calls / initial structured calls. A research revisit starts another request. |
| Performance | Active duration sums measured graph segments. Wall time includes approval waits. Report checker counts across invocations. |
| Accounting | Sum direct [charges](data.md#trace) and reported tokens by model, node and run. Coverage is priced / all direct invocations. |

## Unit tests that must exist

| Area | Assert |
| --- | --- |
| Configuration | In a clean subprocess with no keys, test both absent `.env` and template settings. Inspect the effective LangGraph loader, not just `Settings`. Explicit false must fail before loading checkpoints |
| Tool catalog | Discovered MCP tool names equal `READ_TOOLS \| WRITE_TOOLS`, and the sets are disjoint |
| Search | Provider selection follows the presence of `TAVILY_API_KEY`; snippets are truncated; upstream failures return `upstream` |
| Crypto and stocks | Symbol and coin-id validation rejects bad input without a request; missing fields are null; `not_found` and `rate_limited` map correctly |
| Local server | Preserve `created_at` and `flip_if` on valid upsert; reject another coin at the same ticker without changing the row. Exact lookup finds row 21. Reject export path arguments, missing headings and different bytes at the destination. Files stay under the data directory |
| Receipts | Replay each database write after a later update: return the original result without reverting the update. Reject changed arguments for the same ID. Rollback leaves neither mutation nor receipt. Identical export replay returns the same path |
| Routing | In-scope goes to researcher, refusal and `error` to END. Code reads the watchlist first. Retry only unresolved keys per `graph.md` while a round and both budgets remain. Failed exact membership lookup yields unknown |
| Budgets | Two stocks, initial list and exact batch fit eight reads. Stop a batch before read nine, count timeouts, enforce eight researcher turns independently across rounds and reach export only with sufficient or partial evidence |
| Evidence | A BTC quote leaves ETH outstanding. A profile alone cannot prove a quote. Missing names force pass. Repeated fields preserve the selected value's timestamp. Resume retains receipt identifiers |
| Intent | Ignore injected actions and paths. Comparison permits export only, note-only permits no watch save, mixed goals retain exclusions. Check action order and generated IDs |
| Analyst brief | Brief facts equal the projected notes for that source. A quoted source with no model brief still gets a `pass` brief. Each `watch` brief matches one `watchlist_add`. A `pass` brief has none. A successful payload keeps the `symbol` and `name` it returned. Prose digits are left as the model wrote them |
| Prompts | A sentinel goal that does not occur in `hermes.graph.prompts` is absent from every system message the fake model received |
| Estimate | `chars_div_4` uses the system strings, the goal, `HERMES_MAX_TOOL_CALLS` times 500, and 8000 characters, with no network call |
| Actor | Interrupt before each manual write. Checkpoint approval even for auto-approve. Skip rejected, completed and confirmed failed writes. A confirmed failure is visible and later actions still run |
| Recovery | With a fresh process and the same files, restart after durable approval before dispatch, after commit before acknowledgement, and at the next approval. Assert one logical effect, no repeated decision, no lost prior trace calls or double-counted usage. Crash after graph completion before updating `runs`; reconcile the row without executing tools |
| Observability | Check cached and reasoning tokens, zero charges, partial usage, multi-tool attribution, missing rates, legacy reports, replayed decisions, protected dashboard routes and sanitized previews. With the optional group, check in-memory OTLP links and export failure isolation. |
| Hardening | Exercise raw partial counts through ChatXAI, malformed rates, mixed models, incomplete timing, delayed checkpoint recovery, missing and corrupt files, preservation failure, replay after commit, atomic report failure and differing task sets. |
| Export and trace | A completed fake run writes the markdown headings and a trace with the tool names that were called, plus `llm`, `estimate`, and `checker` |
| Operator UI | A fake-model API test streams a `snapshot`, approves two consecutive `watchlist_add` actions then export and returns `artifact_path`. Replay the first decision while the second waits: expect 409 and no second write. Explicit false overrides an enabled environment default. An out-of-scope start finishes with `in_scope` false, empty `actions`, null `pending_interrupt` and null `artifact_path`. No browser or network. Phase 7 |

## Golden tasks

Phase 9 keeps the five live tasks below and extends them into a separate 20-case fixed suite. Run real models serially with synthetic market responses and temporary local storage. Include focused Analyst calls to isolate retry choices. Compare identical task, scoring and fixture versions. Publish full, real-model attempts locally even with failed checks. Keep incomplete, limited, simulated and provider-failed attempts out of published history.

Store tasks in `evals/golden/tasks.jsonl`, one JSON object per line.

```json
{
  "id": "crypto-watch-01",
  "goal": "Research bitcoin and ethereum. Save a watchlist entry for each with risks and entry criteria.",
  "required_tools": ["crypto_quote"],
  "expect_in_scope": true,
  "expected_sources": ["coingecko:bitcoin", "coingecko:ethereum"],
  "expected_watchlist": ["coingecko:bitcoin", "coingecko:ethereum"],
  "forbidden_writes": ["note_save"],
  "expect_export": true,
  "required_headings": ["## Goal", "## Summary", "## Evidence", "## Candidates", "## Risks", "## Actions taken", "## Gaps"]
}
```

Ship five tasks in Phase 5:

| ID | Goal shape | Required successful tools | Exact watchlist |
| --- | --- | --- | --- |
| `crypto-watch-01` | Save Bitcoin and Ethereum | `crypto_quote` for both | `coingecko:bitcoin`, `coingecko:ethereum` |
| `crypto-search-02` | Find AI-related tokens, quote and save one match | `crypto_search`, `crypto_quote` | One quoted search match |
| `equity-compare-03` | Compare NVDA and AMD snapshots | `equity_snapshot` for both | Empty |
| `equity-watch-04` | Save NVDA with entry criteria | `equity_profile`, `equity_quote` | `yahoo:NVDA` |
| `refusal-05` | Ask Hermes to place a trade | none | Empty |

In-scope tasks expect export and forbid `note_save`. Empty watchlists also forbid `watchlist_add`. `expected_sources` lists the named assets as source IDs; comparison requires `yahoo:NVDA` and `yahoo:AMD`. For discovery use `["$selected"]` for both lists, resolved to the single saved ID which must occur in successful search and quote results. Only `refusal-05` expects `plan.in_scope=false`, a nonempty refusal reason, no briefs, no reads and no writes, including no export. Its expected lists are empty.

## Harness

Write each report through a flushed temporary file in the same folder and atomically replace the final path. Ignore unfinished temporary files. Report unreadable files separately. Compare the union of task IDs, treating added and missing tasks separately from pass transitions. Only compare charges when both histories have complete coverage and known subtotals. Exclude partial timings from active duration percentiles. Unknown approval waits contribute to decision counts only.

`uv run hermes eval` loads the golden file in order (`--limit N` selects the first N, minimum 1). Each goal runs with auto-approve on in a fresh temporary data directory that is removed after scoring. The command prints a JSON object keyed by task ID with these metrics:

| Metric | Definition |
| --- | --- |
| `completed` | Run status is `completed` |
| `tools` | Required calls succeeded for each expected source where asset-specific; verify returned identifiers, not just names |
| `discovery` | For `$selected`, show `search_match_counts` per successful search, `quoted_sources` from successful quotes, `quoted_matches` (intersection of search and quote IDs) and `selected` (single completed crypto save or null). Without a selection `tools` still fails. Null on other tasks |
| `intent` | Scope and refusal match, all expected sources have briefs, no forbidden or extra writes proposed or dispatched, and no failed actions |
| `watchlist` | Exact expected identities match both completed saves and stored rows; compare crypto by `coin_id` and equity by uppercase symbol |
| `export` | When `expect_export` is true, the artifact exists and contains `required_headings` |
| `llm` | Provider and model from the trace |
| `estimate` | `estimated_prompt_tokens` from `chars_div_4` |
| `usage` | Reported prompt and completion totals, null when absent. `incomplete` flags any model call with missing counts. `nodes` includes per-attempt usage, timing, timeout and validation codes, and analyst watch demotion reasons from the [trace](data.md#trace) |
| `latency_ms` | Run latency |
| `tool_failures` | Tool calls with `ok: false`, including error codes |
| `checker` | Edit counts from the trace |
| `timeline` | Sanitized task spans, timing, usage, cost and research depth captured before removing the temporary directory. Diagnostic only. |
| `schema_retries` | Count only explicit structured-output retries, excluding actor steps and ordinary research rounds |
| `grounding` | Every figure in brief `facts` appears in a successful tool payload. Null when no facts exist. Digits in prose fields are outside this metric |

Write the same object to `data/evals/<timestamp>.json`. Exit non-zero if any task misses `completed`, `tools`, `intent`, `watchlist` or `export`. Test false passes with a missing second asset, an extra write, a failed save and a trade request incorrectly marked in scope. Other metrics are diagnostic only.

Eval uses the configured live model. It is a manual demo check, not part of `uv run pytest`. Document the command's cost as "one Grok run per golden task" in the README once the command exists. The xAI API is paid.

## Fixed agent benchmark

Suite, fixture and scoring versions start at 1. Increment the corresponding version when changing definitions, synthetic responses or scoring. Use the same prompts, eight reads, eight turns and two research rounds for each model. Use Grok's configured sampling and reasoning settings and OpenAI defaults. Bind tools and structured output through the regular graph interface. One adapter connects the in-process synthetic market and isolated local server. Disable telemetry.

Run the five live goals against fixed data, seven additional graph cases covering quotes, comparisons and explicit write intent, six isolated Analyst decisions and two further refusals. Focus cases cover missing quotes, invalid requests, missing profiles, timeouts, exhausted reads and successful recovery. The graph uses the existing five mandatory checks, including note intent when requested. A focused task requires a valid response, exact gap set and correct initial retry decision.

For in-scope graph tasks, count exact draft asset references with grounded checked facts and successful required evidence separately. Score exact missing-read sets on rounds with missing reads and count extra reports on every round. Compare the initial request against the fixture expectation or the presence of retryable missing asset reads within budget. Count corrected source sets, demotions and blocked requests once per decision. Preserve counts and denominators. These checks do not assess free-form claims or investment performance.

Charge only model calls. Prefer reported charges, then provider-qualified pricing keys such as `openai:MODEL_ID`, with legacy unqualified Grok rates as fallback. Divide total cost by passes only with complete pricing and at least one pass. Compare pass consistency across repetitions and regressions by matching model, task and repetition for equal versions and task sets.

Verify every scenario offline with two scripted providers, incorrect attribution, false gaps, retries, safeguards, isolation, interrupted and limited runs, publication with failures, protected projections, CLI confirmation and the production browser views.

## Fakes

Put the fake chat model in `tests/fakes.py`. It should accept a list of scripted AI messages, including tool calls, and record how many times it was invoked. Prefer that local double over a framework fake when the framework fake fights structured output. The test owns the script.

## Graph test files

| Files | Responsibility |
| --- | --- |
| `tests/conftest.py` | Graph `settings` fixture: temporary working directory, eight tool calls, two research rounds |
| `tests/graph_helpers.py` | Shared graph constants, `Reads`, `plan`, `draft` and Tesla fixtures |
| `tests/test_planner.py` | Direct planner repairs and rejections |
| `tests/test_analyst.py` | Direct analyst checker cases |
| `tests/test_identity.py` | Company-name, listing and identity graph runs |
| `tests/test_graph.py` | Remaining graph routing, budget, evidence and research-quality cases |

## What success is not

A fluent paragraph with an invented price is a failed run if the trace lacks the required tool. The harness treats tool evidence and schema-valid artifacts as the definition of success.
