# Graph

Owner: agents, state, routing, and approval. Last updated: 2026-12-27.

## Nodes

| Node | Tools | Output |
| --- | --- | --- |
| `planner` | none | `Plan` |
| `researcher` | owned read tools, plus upstream reads the client kept | Appends `ResearchNote` items and updates step status |
| `analyst` | none | `Analysis` |
| `actor` | write allowlist | Updates `ActionRecord` by ID and sets `artifact_path` |

The researcher may keep a private message list inside the node to run its tool loop. That list is not a parent state channel. The parent state stores structured values so a checkpoint is readable in a demo.

`build_graph(tools, checkpointer)` lives in `hermes.graph.builder`. It receives already classified tools. It does not open MCP connections itself. `hermes.runs` owns the adapter lifespan and passes tools in.

Pass unprefixed owned names and namespaced approved upstream reads. Invoke with `goal` in the input and `thread_id` in `configurable`. Tests inject `model` and `settings` by keyword. Without a checkpointer, the graph is proposal-only: `analysis.actions` holds all proposals and the actor prepares the first record but never executes it. The runner supplies a SQLite checkpointer and synchronous durability for the approval loop below.

## Routing

```mermaid
flowchart TD
  startNode([START]) --> planner
  planner -->|error| endNode([END])
  planner -->|in_scope| researcher
  planner -->|out of scope| endNode
  researcher --> analyst
  analyst -->|error| endNode
  analyst -->|needs_more_research and rounds remain| researcher
  analyst -->|otherwise| actor
  actor -->|more work| actor
  actor -->|finished| endNode
```

Implement edges in `hermes.graph.routing` as functions of state. When `error` is set, route to END. `HERMES_MAX_RESEARCH_ROUNDS` counts researcher entries, including the first (default two). Across all rounds use the checkpointed `read_limit` from the standard or deep configuration (default eight or twenty reads, respectively) and separately at most eight researcher model turns. Planner and analyst retain their own schema retries. Writes use only the final approved list and consume neither research budget.

Out-of-scope plans end after the planner. The planner fills `analysis.summary` with the refusal, leaves `briefs`, `candidates` and `actions` empty, and proposes no export.

## State

Use pydantic models for payloads and a `TypedDict` for the graph state.

```python
class PlanStep(BaseModel):
    id: str
    asset: str | None = None
    objective: str
    tool_names: list[str] = []
    status: Literal["pending", "done", "skipped", "failed"] = "pending"

class Plan(BaseModel):
    intent: Literal["research", "price", "discovery"] | None = None
    company_query: str | None = None
    topics: list[Topic] = []
    verify_identity: bool = False
    news_query: str | None = None
    steps: list[PlanStep]
    in_scope: bool
    save_requested: bool = False
    note_requested: bool = False
    exclusions: list[str] = []
    refusal_reason: str | None = None

class ResearchNote(BaseModel):
    step_id: str
    tool: str
    requested_asset: str | None = None
    code: str
    metadata: dict[str, Any] = {}
    claim: str
    source: str  # URL or provider id, e.g. coingecko:bitcoin
    retrieved_at: datetime
    kind: Literal["fact", "inference", "gap"]

class SnapshotFact(BaseModel):
    field: Literal[
        "price_usd",
        "market_cap",
        "volume_24h",
        "change_24h_pct",
        "change_30d_pct",
        "categories",
        "genesis_date",
        "homepage",
        "price",
        "currency",
        "average_volume",
        "trailing_pe",
        "forward_pe",
        "trailing_eps",
        "forward_eps",
        "revenue_growth",
        "profit_margin",
        "last_earnings_date",
        "sector",
        "industry",
    ]
    value: str
    source: str
    as_of: datetime | None = None

class AssetBrief(BaseModel):
    identity_checked: bool = False
    asset_type: Literal["crypto", "equity"]
    symbol: str
    name: str
    source: str
    what_it_is: str
    facts: list[SnapshotFact]
    disposition: Literal["watch", "pass"]
    flip_if: str
    already_watched: bool | None
    prior_thesis: str | None = None
    prior_risks: list[str] = []
    prior_criteria: str | None = None
    prior_flip: str | None = None
    confidence: Literal["low", "medium", "high"]
    confidence_basis: str
    thesis: str | None
    risks: list[str]
    entry_criteria: str | None

class WatchCandidate(BaseModel):
    asset_type: Literal["crypto", "equity"]
    symbol: str
    name: str
    thesis: str
    risks: list[str]
    entry_criteria: str
    flip_if: str
    confidence: Literal["low", "medium", "high"]

class ProposedAction(BaseModel):
    action_id: str
    tool_name: Literal["watchlist_add", "note_save", "export_markdown"]
    arguments: dict[str, Any]
    reason: str

class Finding(BaseModel):
    topic: Topic | Literal["bull", "bear", "event"]
    asset: str | None = None
    basis: Literal["reported", "interpretation", "speculation"] = "interpretation"
    signal: str | None = None
    event_date: str | None = None
    event_end: str | None = None
    timing: Literal["scheduled", "estimated"] | None = None
    conflict: bool = False
    warning: str | None = None
    text: str
    sources: list[str]
    impact: str | None = None

class Article(BaseModel):
    title: str
    url: str
    publisher: str
    category: str = "Unclassified"
    published_at: str | None
    retrieved_at: datetime
    recent: bool

class Analysis(BaseModel):
    research_quality: Literal["complete", "partial", "insufficient_evidence"] | None = None
    quality_reasons: list[str] = []
    findings: list[Finding] = []
    articles: list[Article] = []
    limitations: list[str] | None = None
    summary: str
    briefs: list[AssetBrief]
    candidates: list[WatchCandidate]
    gaps: list[str]
    needs_more_research: bool
    actions: list[ProposedAction]

class ActionRecord(ProposedAction):
    decided_at: datetime | None = None
    decision: Literal["manual", "automatic"] | None = None
    status: Literal["proposed", "approved", "rejected", "completed", "failed"]
    result: str | None = None
```

`Analysis` is the checked result, not the model schema. Request summary, brief prose keyed by source, gaps, research request, optional export title and optional note content (`title`, `body_markdown`, `tags`). Python supplies identity, facts, watchlist membership, candidates and actions. Discard model-proposed actions, IDs and paths even if present in the response.

Parent state channels:

| Channel | Type | Reducer |
| --- | --- | --- |
| `goal` | `str` | overwrite |
| `deep`, `read_limit` | optional boolean and integer | frozen on input, legacy runs use standard configuration |
| `plan` | `Plan \| None` | overwrite |
| `notes` | `list[ResearchNote]` | append |
| `analysis` | `Analysis \| None` | overwrite |
| `actions` | `list[ActionRecord]` | replace by `action_id`, preserving order |
| `actor_step` | `prepare`, `decide`, `execute` or `advance` | overwrite, initially `prepare` |
| `action_index` | `int` | overwrite, initially 0 |
| `auto_approve` | `bool` | fixed at start unless explicitly enabled on CLI resume |
| `artifact_path` | `str \| None` | overwrite |
| `research_rounds` | `int` | overwrite |
| `reads_used`, `research_turns_used` | `int` each | overwrite, initially 0; never reset on retry |
| `error` | `str \| None` | overwrite |

`research_rounds` starts at 0. The researcher sets it to the number of entries so far, including the current one.

## Node behavior

### Planner

The planner decides whether the goal is in scope and which asset or company to research. Python fills missing intent, core topics and named-asset tools. When research has no named asset, `company_query` or usable `news_query`, Python copies a public subject from the goal text into those query fields. A recovered company name sets `company_query` and follows the identity path. A crypto asset or `crypto_search` fills only `news_query`. Replace a `news_query` whose words do not appear in the goal with that recovered subject. If `company_query` or `news_query` is a rewritten form of that subject, such as `Tesla Inc` for `tesla`, replace it with the goal subject. If a query copies a banned request word such as `research` from the goal, replace it with the recovered subject. Keep rejecting a query that names a different company, and keep rejecting private or secret queries. For a price goal with no named asset and no `company_query`, copy the public subject into `company_query` and follow the identity path. Never infer a missing ticker or coin ID from prose. Substantive goals become research. A named asset with no research topics is price-only. Discovery still requires a search, supported upstream lookup or explicit watchlist review. Price requires a named market lookup. Validate public identifiers, add missing core topics and include requested comparison and valuation. For uncertain stocks require a public issuer or ticker from the goal in `company_query` or `news_query`. Ensure both Yahoo discovery and a planned web listing check fit before accepting the plan. Do not fail an otherwise usable plan solely because intent, topics, tool lists or the public query were omitted.

Select research objectives in `topics` from context, catalyst, risk, monitor, valuation, comparison and news. Use empty topics and no news query for price-only work. For nonempty topics or a news query always include context, catalyst, risk, monitor and news. Require a public query when named assets cannot supply one. Use only public identifiers in the query. Reserve internal step IDs `background`, `recent-news`, `primary` and `events`. For uncertain listings set `verify_identity` and plan a public issuer or exchange lookup with `search_web`. A saved thesis review requests comparison, without save intent.

Structured output: `Plan`. Use at most five steps with read-allowlisted tools. Set `in_scope` false only for a wholly unsupported goal. Keep supported work and list excluded requests in `exclusions` for mixed goals. Set `save_requested` only for explicit watchlist intent and `note_requested` only for an explicit separate note. Neither implies the other. On schema failure retry once with the validation error in a human message, then set `error` and end.

Use unique step IDs, one watchlist step and one step per named asset. Set `asset` to the requested crypto ID or uppercase equity symbol; leave it null for general lookups. A named crypto step includes `crypto_quote` and `crypto_profile`; an equity step includes `equity_quote`, `equity_profile`, and `equity_snapshot`. For discovery, bind the selected search identifier before its first asset lookup. Never infer a missing identifier from prose in Python.

Python inserts a missing `watchlist_list` step in an in-scope plan with room under the five-step limit, including an empty step list. Strip redundant watchlist reads from later steps, retaining their other tools. This read never grants save intent. For a named crypto step Python adds `crypto_quote` and `crypto_profile`; for a named equity step it adds `equity_quote`, `equity_profile` and `equity_snapshot`. When `company_query` is set, clear a step asset the goal did not name, including a guessed ticker, and keep a ticker that appears in the goal or in parentheses. Drop later steps whose only tools are equity quote, profile or snapshot. Discovery fetches those reads after the listing is bound.

For a refusal Python clears both request flags, empties `steps`, and creates no actions.

### Researcher

For company discovery Python dispatches `equity_search` and a listing query before market reads. Match a unique normalized Yahoo issuer name, short name or ticker with exchange metadata. When exact matches share one issuer and exactly one of those symbols is listed on `NMS` or `NYQ`, treat that primary listing as the unique candidate and lead. Use the symbol and exchange for a single candidate and a shorter company ticker query on fallback. Resolve remaining ambiguous candidates only through planned listing excerpts linking issuer and ticker. A uniquely verified listing excerpt still wins over the primary-listing rule. For a brand absent from Yahoo names, require listing evidence for both the requested brand and issuer with the same symbol. Leave unresolved candidates unquoted, including same-issuer matches that have no unique `NMS` or `NYQ` listing and no unique excerpt. A watch still requires the independent listing check below.

For one unresolved candidate allow a provisional snapshot. Only the ticker and returned short name enter the researcher receipt. Hold snapshot fields in memory until identity resolution in that round. Otherwise discard them and exclude the attempt from planned coverage, analyst evidence and write eligibility. Count provisional and confirmed requests separately. For unresolved company queries allow the researcher to reformulate planned listing searches using only text search. Cap these follow-ups at two reads per round within the existing budgets, reserving two reads for background and news. Once a unique or primary candidate is known, reserve the quote, profile and snapshot reads before optional listing follow-ups. After confirmation, fetch quote, profile and snapshot before news or background. Drop leftover equity-only steps for that same symbol so they cannot remain uncalled. News may use a leftover read or a later round. Python controls market calls. Keep background, news and deep lookups available even if identity remains unresolved.

Store the provider channel on each attempt and tool span. Track DuckDuckGo, Yahoo and Tavily text and news independently. Separate Yahoo web, discovery and market data. After two consecutive matching timeouts, rate limits, access challenges or upstream failures in a channel, skip it across batches and rounds. Success, empty results and missing records break that streak. For planned and automatic searches try configured Tavily or otherwise Yahoo after DuckDuckGo fails, charging each attempt. Reserve reads for unattempted named market keys and news. Stop asking for model turns when all outstanding channels are blocked.

Reject mismatched returned crypto IDs and equity tickers during projection and record an identity conflict. Keep prior watchlist criteria and risks in checked brief data for update previews. After the watchlist read, Python fetches quote, profile and snapshot for each named asset before optional model turns. After those core reads and exact membership checks, look up background for each subject missing profile text, using the individual identifier for mixed requests. Then search for news using `search_web(news=True)` on research runs. Price-only lookups skip news. Deep runs seek primary sources and upcoming events only after the core snapshot exists. Skip the researcher model loop for named-asset work once planned keys are no longer outstanding. Keep the model loop for discovery, unresolved company listings and retryable gaps. Automatic searches cannot satisfy listing verification. Preserve title and publication date with each excerpt.

Deep research reserves two provider attempts per automatic search before optional reads. Preserve core reads and give later topics a chance under smaller saved limits. Use different fallback terms for company filings, earnings and events or crypto documentation and upgrades. Include launch schedules for aerospace subjects identified in profiles or background excerpts. After all topics have had a turn, deep runs may spend spare reads on one fresh formulation per empty search, including provider fallback when capacity remains. Count every dispatch and respect blocked channels. Continue to retry outstanding news on retryable failure within existing limits.

Bind the read-only tools to the chat model. Python writes the notes. There is no second model call to transcribe tool payloads. Python does not invent a `coin_id` or a symbol to pass as a tool argument.

On the first research round, before the model loop, Python calls `watchlist_list` with the default limit when the remaining tool budget allows that call. The call uses the same projection, receipt, timeout, and `tool.started` / `tool.finished` events as a model-requested call, and it counts toward `HERMES_MAX_TOOL_CALLS`. Its `step_id` is the step that lists `watchlist_list`, otherwise the first step id, otherwise `watchlist`. A later round skips this call when a stored note has a `watchlist:` source or a gap claim names `watchlist_list`.

Key attempts by `(step_id, tool, requested_asset)`, using the dispatched `coin_id` or uppercase `symbol`, null for non-asset reads. Match the planned tool and asset, not just the first occurrence of the tool. For ambiguous matches require a step ID in the researcher's routing metadata (strip it before dispatch); unmatched reads use a separate unplanned ID and satisfy no step. Keep returned identity separate. This checks coverage, not whether the provider answered for the right asset.

The model-facing tool schema adds an optional `step_id` argument. Reserve `unplanned` for unmatched calls. For discovery, a planned crypto lookup with a null asset binds to a `coin_id` selected from earlier `crypto_search` matches.

Every dispatch, even a timeout or failure, produces one attempt record: a gap on failure or a fact with source `attempt:{name}` and claim `tool={name} code=ok` on success. Keep the key, outcome code and compact receipt in note metadata. Attempt markers never become facts in a brief or enter the analyst message. Undispatched requests, model timeouts and `not_called` gaps are not attempts.

Loop:

1. While both budgets remain, increment `research_turns_used` before invoking the model with the system prompt, goal, outstanding objectives and receipts. Count timeouts too. Emit `llm.started` and `llm.finished`.
2. Process the returned batch in order, including on the eighth turn. Reject disallowed tools as gaps. Check remaining reads before **each** dispatch and increment `reads_used` once, including automatic watchlist reads, retries, errors and timeouts. Emit `tool.started` and `tool.finished`.
3. Project the envelope and append the receipt. Stop requesting turns when all planned keys succeeded, a batch dispatches nothing, or either limit is reached. A discovery save still needs a quote for a returned search match even if only search was planned. Finish any needed exact watchlist check within the read limit. Report exhausted budgets and outstanding work as gaps; still proceed to analysis.

Skip a previously successful request for the same step, tool and normalized arguments, including within a batch and across rounds. Keep a request fingerprint in successful marker metadata, not the model receipt. Normalize equity ticker case and default watchlist arguments. Different queries, exact membership keys and failed requests remain eligible. Skips consume no read budget.

After the loop, emit `tool={name} code=not_called` once per outstanding planned key. This is a researcher gap, not a server error. A later attempt closes only that key's gap for routing, leaving its history intact.

Mark a step `done` only when all planned keys succeeded or a step without keys supplied a non-marker fact. Mark an unresolved attempted step `failed` and untouched work `skipped`. Unresolved equity discovery fails the identity step.

A later round starts a new message list with the system prompt, goal, plan, unresolved keys and stored compact receipts, never raw payloads.

A receipt has `tool`, `ok` or the error code, and the identifiers the next call needs. For `crypto_search`, include the first 60 query characters, match count, and each match's `coin_id`, `symbol`, and `name`. For a quote, profile, or snapshot, include the source id and the field names. For `search_web`, include title and URL only. The receipt is at most 500 characters. Truncation drops whole trailing matches so an identifier is never cut in half. Snippet text and raw JSON stay out of the message list.

Model and tool calls use `HERMES_MODEL_TIMEOUT_SECONDS` and `HERMES_TOOL_TIMEOUT_SECONDS`. A timeout aborts the call, discards a late response, writes a gap note, and the loop continues until the budget ends. Cancel records the in-flight call as `cancelled` and stops the run. Cancel during approval does not execute the pending write.

Gap claims are `tool={name} code={code}`. An `ok: false` envelope uses its error code. A missing code uses `upstream`.

Project notes in code, with `kind="fact"` unless noted:

Keep the producing tool, request key, returned identifiers (`coin_id`, `symbol`, `name` or `short_name`), field and original `as_of` on each relevant note. Never substitute retrieval time for missing `as_of`. For repeated fields within a source use the last non-null observation in dispatch order with its own timestamp. Keep previous notes for audit.

- Each non-null quote, profile, or snapshot scalar becomes one note. The claim is `{field}={json.dumps(value)}`. When the payload includes `as_of`, append ` as_of={iso}`. Crypto sources are `coingecko:{coin_id}`. Equity sources are `yahoo:{symbol}`. Join `categories` with `, ` before encoding. Coin `description` and equity `summary` each become one fact note whose claim is the truncated text. Those two fields are not `SnapshotFact` fields.
- Each `equity_search` match becomes a candidate note with issuer, symbol and exchange at `equity_search:{symbol}`.
- Each `crypto_search` match becomes one fact note. The claim is `coin_id={coin_id} symbol={symbol} name={name}`. The source is `crypto_search:{coin_id}`.
- Each search result becomes one fact note. The claim is the snippet, already capped at 500 characters. The source is the URL.
- `watchlist_list` writes one fact per item, source `watchlist:{asset_type}:{symbol}` with uppercase symbol, claim `thesis={thesis}` and stored `coin_id` metadata. Record coverage (`keys`, `has_more`) at `watchlist:list` even for empty results. After market reads, Python batches unresolved tickers from a partial or failed first page into one exact `keys` read when budget permits. Reuse coverage on retry; never treat an unqueried key as absent.
- A successful EDGAR or GitHub read becomes one fact note. The claim is the returned text truncated to 1200 characters. The source is the upstream tool name.

Code does not emit `kind="inference"`. Inferences stay in the summary and `confidence_basis`.

### Analyst

Before invoking the model, require a substantive market field, a usable attributed excerpt or evidence answering an explicit discovery request. Attempt markers, unrelated watchlist entries, empty excerpts and bare ticker metadata cannot support investment research. If evidence is insufficient, set `research_quality=insufficient_evidence`, produce deterministic diagnostics, set an error and end before the actor.

Check the remaining evidence against the intent, requested prices, verified identity, sourced topic coverage and material limitations. Remove unsupported private-status assertions. Confidence never determines quality. Keep the model summary when a brief has quote or profile facts, and keep the sourced snapshot. Put coverage gaps, including missing catalysts, risks, monitor points, news and a missing verified price, in `limitations`. On deep runs also list a missing bull or bear case. Mark `partial` only when identity is unresolved and there is no usable snapshot, when the plan expects market data and a named asset has no usable market snapshot, or when a price-only lookup has no verified price. A research run with quote or profile facts stays complete even if the price is missing. For `partial`, retain sourced findings and reasons, clear candidates and replace all proposals with a single manual export. A usable snapshot with stated gaps can still export after review. Only `complete` follows the normal proposal rules below. Legacy analyses and refusals may lack a grade.

Answer the original goal in the summary without workflow or save decisions. Request a short foundational memo: summary, cited context per subject, recent developments, catalysts, risks and what to watch. Explain products, customers and revenue or network users and token utility. Tie catalysts and risks to observable milestones. Check context for each subject independently. Require a web citation or provider description for background. Fall back to an available profile for each omitted subject. When the analyst omits a description, use up to 300 characters of the provider profile. Supply cited findings independent of watch candidate fields. Flag uncertain identities in `identity_conflicts` by source ID and prevent affected proposals. Compare current evidence to prior saved assumptions when relevant. Include `deep` in the analyst human context.

Reject workflow disclosures in the summary using the existing schema correction attempt. Watch and pass rules apply only to brief fields. If the summary still leaks workflow text after that retry, strip the leaking sentences in Python and keep the sourced analysis. Associate findings by provider ID, unambiguous symbol or the sole subject. Standard research omits bull, bear and event findings. Deep research requests distinct conditional bull and bear arguments per subject with impact and signal, omits unsupported cases and explains the gap, and requires event timing, impact and ISO dates supported by a cited excerpt including the year. Sort events by date and reject ranges ending before the research date. Treat tentative dates as estimates. Keep undated signals under monitor.

Classify sources in Python using maintained host and editorial rules. Labels describe provenance. Prefer official and reporting sources, label commentary and leave unknown hosts unclassified. Flag conflicting evidence, commentary-only and single non-official publisher support. When listing verification is required, require a planned excerpt with issuer, ticker and listing reference together. Check every planned HTTP search excerpt, including those outside the capped analyst window. Automatic background, news and deep lookups cannot independently authorize a watch.

Check each finding against asset sources and HTTP(S) article URLs included in the analyst context. Require one source for each news item with provider publication time within 30 days before retrieval. Deduplicate by URL and normalized headline and sort newest first. Other usable sources may support background analysis. Retain raw gaps for diagnostics and generate separate readable limitations for coverage and identity issues. Report a planned market check as incomplete only when a confirmed asset still lacks that quote, profile or snapshot. A leftover unbound market key does not count if that asset already has the read. Distinguish a failed listing or background text search from a failed news search. Do not add a generic planned-research-failed notice when those specific limitations already describe the gap. After discovery findings are added, missing topics trigger another round only when outstanding evidence and budgets allow. Reference checks do not prove the truth of generated prose.

Phase 9 includes remaining reads, researcher turns and rounds in the human context. The draft's `missing_evidence` lists unresolved planned reads as `tool:asset` identifiers. The checker retains authority over routing and gaps. Only benchmark traces capture each draft's source IDs, missing read IDs and research choice alongside the verified outcome.

Request the prose schema above. The human message contains the goal, `deep`, gaps, quote, profile and snapshot facts, and at most eight search excerpts with source metadata, taking one result per search group before filling remaining slots by source category, with at most five news excerpts. It excludes raw payloads and `attempt:` notes. Snippets and profiles can shape `summary` and `thesis` (`architecture.md`). Ask the model to label inferences and omit unknown numbers.

`what_it_is` is one sentence from the profile notes, at most 300 characters. `disposition` is `watch` only when `plan.save_requested` is true. Otherwise it is `pass`. `flip_if` is one sentence, at most 300 characters. `confidence_basis` is one sentence, at most 300 characters, naming which of the quote, profile, and snapshot notes were present and which were missing. A `watch` brief has a non-empty `thesis` and `entry_criteria` and 1..8 `risks`. A `pass` brief sets `thesis` and `entry_criteria` to null and `risks` to `[]`. Request note content only for `note_requested`. Never request an export body or path.

On a schema failure, retry once with the validation error in a human message. A second failure sets `error` and ends. Notes already stored stay on the checkpoint.

The checker then runs in this node. It does not call the model.

- Replace each brief's `facts` from the projected notes for that `source`, in the field order below. A crypto brief uses only `price_usd`, `market_cap`, `volume_24h`, `change_24h_pct`, `change_30d_pct`, `categories`, `genesis_date`, and `homepage`. An equity brief uses only `price`, `currency`, `market_cap`, `average_volume`, `trailing_pe`, `forward_pe`, `trailing_eps`, `forward_eps`, `revenue_growth`, `profit_margin`, `last_earnings_date`, `sector`, and `industry`. `value` is the JSON scalar stored in the note. Set `as_of` from the note when the claim carries one. Omit a field with no fact note.
- Drop unmatched briefs. Collapse duplicates per source, preferring a valid watch then the first. Derive type from the source and use the latest returned nonempty symbol and name (`short_name` for equities) for that source. If missing, display the source identifier for symbol and `unknown` for name, record the gap and force `pass`. Never use model identity or compare returned identity to goal text.
- For a quote, profile, or snapshot source that has notes and no surviving brief, add a `pass` brief with `confidence` `low`, `flip_if` `Unknown.`, and `confidence_basis` naming which of those notes exist.
- Match uppercase symbol and type, plus coin ID for crypto. Set `already_watched` true and copy `prior_thesis` only for a match. Confirmed absence is false; a different coin at that ticker is false with a conflict gap. An unchecked key is null with a gap. Never copy another coin's thesis.
- With no profile description or summary note, set `what_it_is` to `unknown`.
- The draft must explicitly supply `thesis`, `risks` and `entry_criteria` even for passes. Missing fields use the existing schema correction attempt. Demote to `pass` unless watchlist intent is present, a positive finite price exists from the matching quote tool for this source (including crypto `coin_id` where applicable), and the candidate fields meet `watchlist_add` constraints. A profile or snapshot alone cannot replace a failed quote. Clear thesis, risks and entry criteria on demotion.
- Force `needs_more_research` false unless a round, a read and a researcher turn remain and at least one planned key is unattempted or its latest attempt returned `rate_limited`, `timeout`, `upstream` or `not_found`, or a visible `access_challenge`. Require an available provider. A later success closes that key's retry condition.
- The checker does not verify or remove digits in `summary`, `thesis`, `risks`, `entry_criteria`, `flip_if`, `what_it_is`, or `confidence_basis`.
- Rebuild `candidates` from the surviving `watch` briefs on `asset_type`, `symbol`, `name`, `thesis`, `risks`, `entry_criteria`, `flip_if`, and `confidence`. A `pass` adds no candidate.
- Preserve plan exclusions as gaps. Build actions from scratch: one `watchlist_add` per surviving candidate in brief order, using its checked fields and the corresponding crypto quote's `coin_id` (omit for equity). Only when `note_requested`, append one `note_save` from valid note content or record a missing/invalid note gap. Append exactly one `export_markdown` last with the supplied title or `Hermes research`. Python sets `source_run_id` and `action_id` in every tool's arguments and the same action ID on the proposal. Only the actor supplies the export body.

### Actor

One actor, one phase per invocation. Return state and wait for a synchronous durable checkpoint before the next invocation. Do not execute a loop of writes inside a node. Freeze the final ordered list on entry; Python assigns `{thread_id}:{index}` (zero-based) once. Never renumber on resume.

1. **Prepare.** Copy the current proposal into a `proposed` record. For the last action, `hermes.graph.render.render_export` builds the body from the goal, checked briefs and prior results. Validate the write allowlist and `mcp.md` arguments. Invalid actions become `failed` with the reason and advance. Otherwise freeze the exact arguments including the export body, and checkpoint before `decide`.
2. **Decide.** Interrupt with `{action_id, tool_name, arguments, reason}` unless auto-approved. The runner checks the decision against this pending action. Resume with `{action_id, approved}`. Store the decision mode and UTC `decided_at` on the action at the same checkpoint, including automatic decisions on resume. An undecided or legacy action may lack these fields. Preserve them on replay. A rejection goes to `advance`. Approval, including automatic approval, returns `approved` and `execute` without calling the tool.
3. **Execute.** Only a durably `approved` record may dispatch. Use its frozen arguments and ID. Success records `completed` and the result; only successful export sets `artifact_path`. A confirmed error envelope records `failed` and its message. Both go to `advance`. If delivery or commit is uncertain (timeout, lost reply, crash), leave the checkpoint at `approved`/`execute` and stop the invocation without marking the run terminal. On resume automatically replay that same request without another decision. Do not spin on repeated transport failures. See [write recovery](data.md#write-recovery).
4. **Advance.** Skip `completed`, `rejected` and confirmed `failed` records. Increment the index and prepare the next action, or end. A finished actor yields run status `completed` even with failed actions. Report each failure separately.

## Approval

The write allowlist in `mcp_runtime.py` is the source of truth for interrupts. MCP `readOnlyHint` and `destructiveHint` annotations may be set on the servers as documentation. A missing annotation does not skip approval, and a read-only annotation does not authorize a write-allowlist tool.

Default off. CLI `--yes` enables auto-approval for complete research. Partial exports interrupt even on automatic start or resume and require a manual decision. On HTTP start an explicit `auto_approve` wins over `HERMES_AUTO_APPROVE`, including false. Otherwise use the environment default at start only. A CLI decision uses the ID shown to the operator; HTTP checks both ID and tool (`ui.md`). Never apply a decision to the next proposal.

## Prompts

Keep prompts in `hermes.graph.prompts` as functions that return strings. Each node has one system message: role, scope, citation rule, and budgets. That string does not contain the goal, notes, tool payloads, a sample memo, the JSON schema, or API keys. It is stable for a given allowlist and settings. The goal is a human message. Notes and receipts are later human or tool messages. A schema retry adds the validation error as a human message and does not rebuild the system message. Leave the JSON shape to structured output. The prompt test in `evaluation.md` uses a sentinel goal that does not occur inside these functions.
