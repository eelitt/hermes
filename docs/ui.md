# Operator UI

Owner: the Phase 7 localhost page and its HTTP contract. Last updated: 2026-12-27.

Implement this document in Phase 7, after Phase 6's exit criteria. Earlier phases do not add `web/`, `hermes.api`, or these routes. Process lock, startup reconciliation, and the single executing run are in `architecture.md`. Run status strings are in `data.md`. Progress-event emission is in `graph.md`.

## Page

One user, one machine. The server binds the loopback address in `architecture.md`.

| View | What it shows |
| --- | --- |
| `detail` | Default. Goal box, run list, and the open run. |
| `board` | In both modes, exclude runs with `plan.in_scope === false` from all cards and column counts regardless of status. Keep them in run history. Runs awaiting a scope decision remain visible. |

The composer calls `POST /runs` with a client-generated ID. Open Board, select and reveal the new card as soon as the server accepts the run, including queued work. Do not wait for the planner. Keep the draft and show the reason on rejection. If the response is uncertain, check the original ID and reuse it for a retry of the same submission. Preserve drafts across in-app navigation.

While following the automatically opened Board, open the run's Detail on refusal, cancellation, failure or a recoverable stop. Deliberate navigation ends automatic switching. Keep successful results and pending decisions accessible on Board. The header activity panel lists active, queued and approval work, opens run details and links to Board. Notify on observed changes, never replay historical completions at startup. Keep attention notices until reviewed. Connection loss alone does not establish a run outcome.

Detail shows a timeline from recorded steps, rounds, actions, gaps and current progress. Collapse it on completion. Explain known outcomes with safe messages, explicitly indicate unavailable causes and show the planner's refusal when applicable. Confirm Stop except for queued work. Wait for the server outcome and preserve completed saves. Resume eligible stopped runs from their checkpoint. Start again and Edit goal prefill a fresh draft with manual approval and require explicit submission.

**Appearance.** The header offers System (default), Deep Space (dark) and Orbital Dawn (light), plus Animated (default), Still and Off. Store lowercase preferences in `hermes.ui.theme` and `hermes.ui.background`. Respect device color changes in System and use still artwork for reduced motion. Theme changes preserve application state. Pause hidden rendering and suspend the workspace sky while the journal is open.

Detail always looks out over the same mountain ridges at night or sunrise. Board shows Earth's night or sunlit side against dark space. A violet-to-blue nebula drifts across the left sky and fades toward the planet in both themes. Dashboards use a subdued orbital view. The journal keeps its own horizon. Use scene-specific CSS artwork when WebGL is unavailable, with drifting mist and stars only in Animated mode. Off hides artwork.

In Animated mode the WebGL sky transitions between night and daylight over 1.5 seconds, reversing from its current lighting if interrupted. Apply the initial theme immediately. Crossfade between Earth and orbit over 350 ms. Only an accepted start that automatically opens Board, including queued work, gets a 1.1-second ascent. Keep controls interactive throughout and allow navigation to interrupt the transition. Still and reduced motion skip environmental transitions.

Detail lighting follows the selected run. Board prioritizes approvals, executing work and then the queue. Use neutral lighting while disconnected or viewing dashboards. Increase illumination from queued through planning and research, add a moving light during analysis, warm the horizon during approval, settle to teal on completion and subdue failed or stopped runs. Stage changes blend independently of theme changes. Keep status text authoritative.

The floating header centers page navigation with a glowing indicator beneath the active label. Both New research buttons share a borderless glass surface and star icon. Start research uses a filled gradient. Its Settings menu switches **Researcher** and **Developer**. The choice is stored in `localStorage` as `hermes.ui.mode` and defaults to Researcher. Persist `researcher` or `developer`, migrating legacy `normal` to `researcher` and `admin` to `developer`. Unknown values use Researcher. Switching views preserves the selected run and pending approval. This preference stays in the browser and has no effect on authorization or the Researcher node in the graph. Developer detail shows `plan.steps`, `research_rounds`, `notes` (`claim`, `source`, `kind`), `analysis` (`summary`, `briefs`, `gaps`, `candidates`), `llm`, estimate against `usage`, `checker`, `actions`, `pending_interrupt`, and the latest `progress` event until the next `snapshot`. Researcher detail uses the same snapshot and progress stream, but shows plain-language status, activity, results, approvals and the report. It still shows the frozen approval arguments as readable fields. Keep routine pass decisions and raw gaps in Developer diagnostics. Board cards show status, goal and queue position or activity. The entire card opens Detail. Reveal the arrow on hover or keyboard focus and keep it visible on touch devices. Keep Review and recovery actions visible. Empty columns use a dash with an accessible label. Use actual done, failed and skipped counts for research coverage and an indeterminate indicator for unmeasured execution. Raw tool payloads and logs stay off the page. Developer can inspect the sanitized projections below.

Render `goal`, notes, summaries, and export markdown as text. Do not parse them as HTML.

**Research and review.** In both modes show the same overview and **Read full report** for in-scope runs with analysis, including while approval is pending. Reading never resolves a proposal. Show the exact proposed contents and prior watchlist assumptions side by side for updates when available. Offer Approve and Skip independently for each write. Open the Orbital Field Journal in a full-screen dialog over the same run. Back and Escape return to the overview at its previous position. Use sticky chapter navigation on desktop and a chapter selector on mobile. The decorative WebGL horizon pauses offscreen, respects reduced motion and has a static CSS fallback.

Lead the overview with **At a glance** and put it after the executive summary in the journal, including web-only findings. Avoid repeating a profile already covered there. Both modes offer **Delete research** for completed, failed or cancelled runs. Confirm the selected goal and explain retained saves before posting.

Keep the overview concise with essential facts, main tradeoff, comparison highlights, nearest event when present, two catalysts and two risks, evidence labels and limitations. The journal adds recent developments, catalysts, risks, what to watch, and, when the analysis includes them, bull and bear arguments plus scheduled and estimated events, then evidence and actions.

Compare each asset locally with the latest completed compatible report finished by run creation. Allow older choices shared between the overview and journal. Require matching CoinGecko IDs or checked equity symbols and issuer names. Exclude ambiguous identities. Show both dated values for matching fields with compatible units and known currencies. Use percentage points for rates, differences for multiples and relative changes for prices, capitalization and volume. Show previous and current arguments side by side. Recompute options after deletion without model calls.

Build the journal from the run snapshot. Show the summary and asset commentary as model interpretation, with confidence and cited topic chapters where available. The checker does not verify numbers in prose. Distinguish watchlist proposals from recorded action outcomes and prior membership. A pass is not a negative investment judgment. Show plain-language limitations, dated news with source links and impact, empty evidence states and all recorded facts with source and observation time or an explicit missing timestamp. Use compact units in the overview and retain precision in evidence. Compare market caps only within a known currency, compare matching P/E measures separately and center percentage changes on zero. Never synthesize missing observations or history. Offer the original Markdown as a download only when `artifact_path` is set. Developer and approval previews retain plain text.

Cards and list rows move only when a `snapshot` says so. The page does not drag a card to another column. When a snapshot moves a board card to another column, the page animates that move. Only research coverage uses a determinate bar. Honor `prefers-reduced-motion`. A research retry sets `stage` back to `researching` and increments `research_rounds`.

| Control | Calls | Enabled when |
| --- | --- | --- |
| Start | `POST /runs` | The goal is non-empty |
| Approve | `POST /runs/{id}/approval` with `approved: true` | `pending_interrupt` is not null |
| Reject | `POST /runs/{id}/approval` with `approved: false` | `pending_interrupt` is not null |
| Cancel | `POST /runs/{id}/cancel` | `stage` is `queued`, `planning`, `researching`, `analyzing`, or `awaiting_approval` |
| Resume | `POST /runs/{id}/resume` | `stage` is `stopped` |

The start control sends `auto_approve: false` unless the user turns that control on.

## Columns

| Column | `stage` | Badge |
| --- | --- | --- |
| Planning | `queued`, `planning` | `queued` when `stage` is `queued` |
| Planning | `stopped` and `next_node` is `planner` | `stopped` |
| Researching | `researching` | |
| Researching | `stopped` and `next_node` is `researcher` | `stopped` |
| Analyzing | `analyzing` | |
| Analyzing | `stopped` and `next_node` is `analyst` | `stopped` |
| Awaiting approval | `awaiting_approval` | |
| Awaiting approval | `stopped` and `next_node` is `actor` | `stopped` |
| Done | `done` | |
| Failed | `failed`, `cancelled` | `cancelled` when `stage` is `cancelled` |

## Stage

Derive `stage` from `runs.status`, the queue, and the checkpoint. Do not store `stage` in SQLite.

| Condition | `stage` |
| --- | --- |
| Waiting to start, `queue_position` >= 1 | `queued` |
| Executing, next node `planner` | `planning` |
| Executing, next node `researcher` | `researching` |
| Executing, next node `analyst` | `analyzing` |
| Executing, next node `actor` without a pending decision | `analyzing` until the action settles or interrupts |
| `runs.status` is `interrupted` | `awaiting_approval` |
| `runs.status` is `running`, no live task, checkpoint can continue, no pending interrupt | `stopped` |
| `runs.status` is `completed` | `done` |
| `runs.status` is `failed` | `failed` |
| `runs.status` is `cancelled` | `cancelled` |

`queue_position` is `0` for the executing run, `1` through `20` for a queued run, and null otherwise. The cap of 20 counts queued runs only.

## Snapshot

Show **Research unsuccessful** in place of the report for insufficient evidence. Include the deterministic explanation, quality reasons, save outcome, Retry research and View diagnostics. Retry prefills the goal and depth with auto-approval off. When a partial report has a market overview, lead with the summary and snapshot and list remaining gaps as limitations. Label partial reports that lack a market overview in detail and the journal, show gaps before approval and allow manual export only. Historical snapshots without grades remain readable. Suppress unsupported conclusions in evidence-free historical search failures and keep the original export accessible. Never change frozen pending decisions.

`GET /runs/{id}` and every successful `POST` except deletion return one snapshot. `GET /runs` returns a JSON array of snapshots. A snapshot is structured run state. It does not include checkpoint bytes, environment variables, or a path the client may choose.

| Field | Type |
| --- | --- |
| `id` | string |
| `goal` | string |
| `status` | `running`, `interrupted`, `completed`, `failed`, `cancelled` |
| `stage` | `queued`, `planning`, `researching`, `analyzing`, `awaiting_approval`, `stopped`, `done`, `failed`, `cancelled` |
| `queue_position` | integer or null |
| `created_at`, `started_at`, `finished_at` | UTC timestamps or null |
| `deep`, `read_limit` | boolean and integer, nullable for legacy data |
| `research_rounds` | integer |
| `next_node` | `planner`, `researcher`, `analyst`, `actor`, or null |
| `plan` | `Plan` from `graph.md`, or null |
| `notes` | array of `ResearchNote` |
| `analysis` | `Analysis` from `graph.md`, or null |
| `research_quality` | `complete`, `partial`, `insufficient_evidence` or null |
| `quality_reasons` | array of strings or null |
| `actions` | array of `ActionRecord` |
| `pending_interrupt` | `{action_id, tool_name, arguments, reason}` or null |
| `artifact_path` | string or null |
| `error` | string or null |
| `llm` | `{provider, model}` or null |
| `estimate` | `{prompt_tokens, method}` from `data.md`, or null |
| `usage` | `{prompt_tokens, completion_tokens}` or null |
| `checker` | checker counts from `data.md`, or null |

```json
{
  "id": "a1b2c3d4e5f64789a0b1c2d3e4f56789",
  "goal": "Save bitcoin as a one-week watch.",
  "status": "interrupted",
  "stage": "awaiting_approval",
  "queue_position": null,
  "research_rounds": 1,
  "next_node": "actor",
  "plan": {
    "steps": [
      {"id": "list", "objective": "Check watchlist", "tool_names": ["watchlist_list"], "status": "done"},
      {"id": "quotes", "objective": "Research BTC", "asset": "bitcoin", "tool_names": ["crypto_quote", "crypto_profile"], "status": "skipped"}
    ],
    "in_scope": true,
    "save_requested": true,
    "note_requested": false,
    "exclusions": [],
    "refusal_reason": null
  },
  "notes": [
    {
      "step_id": "quotes",
      "tool": "crypto_quote",
      "requested_asset": "bitcoin",
      "code": "ok",
      "claim": "price_usd=64000 as_of=2026-12-17T12:00:00+00:00",
      "source": "coingecko:bitcoin",
      "retrieved_at": "2026-12-17T12:00:00+00:00",
      "kind": "fact"
    }
  ],
  "analysis": {
    "summary": "Bitcoin is in scope for a one-week watch.",
    "briefs": [
      {
        "asset_type": "crypto",
        "symbol": "BTC",
        "name": "Bitcoin",
        "source": "coingecko:bitcoin",
        "what_it_is": "unknown",
        "facts": [
          {
            "field": "price_usd",
            "value": "64000",
            "source": "coingecko:bitcoin",
            "as_of": "2026-12-17T12:00:00+00:00"
          }
        ],
        "disposition": "watch",
        "flip_if": "Pass if the 30-day change is missing on the next check.",
        "already_watched": null,
        "prior_thesis": null,
        "confidence": "low",
        "confidence_basis": "Quote present. Profile missing.",
        "thesis": "Liquid large-cap to revisit in a week.",
        "risks": ["Profile was not loaded."],
        "entry_criteria": "Revisit in seven days if a profile note exists."
      }
    ],
    "candidates": [
      {
        "asset_type": "crypto",
        "symbol": "BTC",
        "name": "Bitcoin",
        "thesis": "Liquid large-cap to revisit in a week.",
        "risks": ["Profile was not loaded."],
        "entry_criteria": "Revisit in seven days if a profile note exists.",
        "flip_if": "Pass if the 30-day change is missing on the next check.",
        "confidence": "low"
      }
    ],
    "gaps": ["watchlist was not checked"],
    "needs_more_research": false,
    "actions": [
      {"action_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789:0", "tool_name": "watchlist_add", "arguments": {"asset_type": "crypto", "symbol": "BTC", "coin_id": "bitcoin"}, "reason": "Save the bitcoin watch."},
      {"action_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789:1", "tool_name": "export_markdown", "arguments": {"title": "Bitcoin watch", "source_run_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789"}, "reason": "Write the brief."}
    ]
  },
  "actions": [{"action_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789:0", "tool_name": "watchlist_add", "arguments": {"asset_type": "crypto", "symbol": "BTC", "coin_id": "bitcoin"}, "reason": "Save the bitcoin watch.", "status": "proposed"}],
  "pending_interrupt": {
    "action_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789:0",
    "tool_name": "watchlist_add",
    "arguments": {"asset_type": "crypto", "symbol": "BTC", "coin_id": "bitcoin"},
    "reason": "Save the bitcoin watch."
  },
  "artifact_path": null,
  "error": null,
  "llm": {"provider": "grok", "model": "grok-4"},
  "estimate": {"prompt_tokens": 0, "method": "chars_div_4"},
  "usage": {"prompt_tokens": null, "completion_tokens": null},
  "checker": {
    "facts_filled": 1,
    "briefs_added": 0,
    "watches_demoted": 0,
    "export_inserted": false,
    "needs_more_research_forced_false": false
  }
}
```

The snapshot example abbreviates notes and arguments. Send and display the complete frozen arguments at approval. Render null `already_watched` as unknown.

## Routes

The client generates `id` with `uuid.uuid4().hex` and sends it on start. The same `id` is `runs.id` and the checkpoint `thread_id`.

| Method | Path | Request body | Success | Error |
| --- | --- | --- | --- | --- |
| `GET` | `/watchlist` | Optional `q`, `asset_type`, `offset`, `limit` | 200 `{items, has_more}` | 400 invalid filters |
| `POST` | `/runs` | `StartRun` | 200 snapshot | 409 `queue_full` inserts no row |
| `GET` | `/runs` | | 200 snapshot array | |
| `GET` | `/runs/{id}` | | 200 snapshot | 404 `not_found` |
| `GET` | `/runs/{id}/events` | | `text/event-stream` | 404 `not_found` |
| `POST` | `/runs/{id}/approval` | `Approval` | 200 snapshot | 409 `approval_mismatch` |
| `POST` | `/runs/{id}/delete` | empty | 204 complete or 202 cleanup pending | 409 `not_deletable` or 503 `delete_failed` |
| `POST` | `/runs/{id}/cancel` | empty | 200 snapshot | 409 `not_cancellable` |
| `POST` | `/runs/{id}/resume` | empty | 200 snapshot | 409 `not_resumable` or `queue_full` |
| `GET` | `/runs/{id}/export` | | 200 `text/markdown` | 404 `not_found` |

`POST /runs` when `id` already exists returns the current snapshot and does not enqueue another run. Apply that check before the queue cap.

The optional boolean `deep` defaults to false. Include depth in start retry identity. Deletion returns no snapshot. For 202, offer Retry cleanup using the same POST. The operator retries pending cleanup on restart.

When `auto_approve` is omitted, use `HERMES_AUTO_APPROVE`.

`POST /runs/{id}/approval` requires `{action_id, tool_name, approved}` from the displayed proposal and decision. Serialize check and consumption per run: both identifiers must match the current pending interrupt. A stale, already consumed or mismatched decision returns `409 approval_mismatch` without resuming. Pass `{action_id, approved}` to the graph once. For `export_markdown`, render `arguments.body_markdown` as text.

`POST /runs/{id}/cancel` cancels a queued run or the live task and sets `runs.status` to `cancelled`. The snapshot includes the in-flight call's `cancelled` code. A cancel during approval does not execute the pending write. `not_cancellable` applies when `status` is `completed`, `failed`, or `cancelled`.

`POST /runs/{id}/resume` accepts a run whose `stage` is `stopped`. Any other stage returns `not_resumable`. A full queue returns `queue_full` and leaves the row unchanged.

`GET /runs/{id}/export` reads the `artifact_path` stored on that run. It stays 404 until the export is approved and that path is set. It refuses a path outside `HERMES_DATA_DIR` with `invalid_input` and does not open the file. The client does not send a path.

`StartRun`:

```json
{"id": "a1b2c3d4e5f64789a0b1c2d3e4f56789", "goal": "Compare bitcoin and ethereum as a one-week watch.", "auto_approve": false}
```

`Approval`:

```json
{"action_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789:0", "tool_name": "watchlist_add", "approved": false}
```

Error body:

```json
{"ok": false, "error": {"code": "queue_full", "message": "The run queue is full."}}
```

| `error.code` | HTTP | When |
| --- | --- | --- |
| `queue_full` | 409 | Twenty runs are already queued |
| `not_found` | 404 | No `runs` row, or the export file is missing |
| `approval_mismatch` | 409 | No pending decision matches both `action_id` and `tool_name` |
| `delete_failed` | 503 | Could not commit deletion, check database access and retry |
| `not_deletable` | 409 | Research is unfinished or deletion is in progress |
| `not_cancellable` | 409 | Cancel called on a finished run |
| `not_resumable` | 409 | Resume called when `stage` is not `stopped` |
| `invalid_input` | 400 | Malformed JSON, empty `goal`, or an export path outside the data directory |
| `unauthorized` | 401 | Cookie and bearer token are both missing or wrong |
| `forbidden_host` | 403 | `Host` is not the bound address |
| `forbidden_origin` | 403 | `Origin` is present and not allowed |

## Events

`GET /runs/{id}/events` sends SSE. Event names are `snapshot` and `progress`. Each `data` value is one JSON object on a single line. `snapshot` data is a full snapshot from the Snapshot section. `progress` data is the progress event defined here. The page shows the latest `progress` event on the open run until the next `snapshot`.

| Field | Type |
| --- | --- |
| `event` | `tool.started`, `tool.finished`, `llm.started`, `llm.finished`, `node.started`, `node.finished` |
| `name` | string or omitted. Present on node events: `planner`, `researcher`, `analyst`, or `actor` |
| `tool_name` | string or omitted. Present on tool events |
| `step_id` | string or null |
| `ok` | `true`, `false`, or null while the call is in flight |
| `error_code` | string or omitted. Present when `ok` is `false`. A market-server code from `mcp.md`, or the runner codes `timeout` and `cancelled` |
| `duration_ms` | integer or omitted. Present when the call has finished |
| `prompt_tokens`, `completion_tokens` | integer or omitted. Present on `llm.finished` when the provider returned them |

Payloads and prompt text stay off this stream. A model call in flight is visible before the next snapshot.

Each connection starts with a snapshot and closes after a snapshot with null `queue_position` (paused, stopped or terminal). Reconnect after submitting a decision or resuming. The page refreshes the list every five seconds to pick up changes to other runs, or about once a second while any run is queued or executing so board progress can move.

```json
{"event": "tool.finished", "tool_name": "crypto_quote", "step_id": "quotes", "ok": true, "duration_ms": 120}
```

## Phase 8 Developer views

Label successful schema retries as recovered and expected interrupts as approval pauses. Exclude both from Issues. Show research failure separately from workflow status and show provider channels and sanitized error codes on tool spans.

| GET route | Result |
| --- | --- |
| `/runs/{id}/trace` | [Sanitized timeline](data.md#privacy) and accounting for one known run |
| `/observability/metrics` | [Operational metrics](evaluation.md#operational-metrics) with run summaries. Filter by `days` (1, 7 default, 30 or all), exact `status`, `model` and `tool`. A tool filter selects entire runs containing the tool. |
| `/evaluations` | Historical report summaries, newest first |
| `/evaluations/{id}` | Task metrics and timelines for a report timestamp without the JSON extension. Unknown IDs return 404. |

Use no-store responses. Developer is a display preference. Researcher mode and run snapshots remain unchanged. Load the trace on demand and refresh it on SSE progress, snapshots and reconnect. Show duration bars, nested calls, filters, linked requests, partial charges and approval waits. The Operations page links back to a run's trace. Evaluations compares tasks by ID, highlights pass-to-fail changes and shows latency and known cost deltas. Keep older results readable with unavailable fields marked. No paid evaluation starts from the UI.

Phase 8.1 matches the model filter against the initial model and each recorded model call, selecting whole runs. Display [partial history and timing](data.md#trace) on Developer screens. Metrics count runs with incomplete history and timing. A damaged trace that cannot be preserved blocks mutations for that thread with HTTP 409 `trace_blocked`. The report list keeps its array shape and returns the skipped file count in `X-Hermes-Unreadable-Reports`. Compare added, missing, recovered and regressed tasks, with baseline-only inspection. Show the reason when a cost delta is unavailable.

## Watchlist

Both modes offer a subdued orbital Watchlist. Filter stored rows by name, ticker or coin ID and optional asset type (crypto or equity). Read newest updates first, default offset 0 and limit 20 (1–100). Return stored watch fields including decoded risks, source run and update time. Send no-store. Show the original run when available. Research again prefills an editable draft using the saved identifier, resets automatic approval and requires submission. Confirm before replacing a different draft. There is no background monitoring.

## Auth and origin

Phase 9 adds Agent report to Researcher navigation and Run history / Agent evals tabs under Developer Evaluations. Authenticated read-only GET endpoints `/evaluations/benchmarks` and `/evaluations/reports` list newest first. Append a timestamp ID for detail. Serve no-store, return 404 for missing entries. Only CLI starts paid benchmarks.

Researcher opens the latest published report. Show a history selector, model choice, four plain-language measurements, a failure example when available and limitations. Technical details expand to methodology, denominators, comparisons and scenario results. Developer filters attempts by model, version and UTC date. Show provider errors separately, compare compatible baselines by task and repetition, inspect pre-check decisions and preview eligible summaries. Refresh reloads history and the current report.

Every `/runs`, `/watchlist`, `/observability` and `/evaluations` route requires the cookie or the header. `GET /` serves the built page and does not require them.

| Check | Rule |
| --- | --- |
| Cookie | Name `hermes_token`. `HttpOnly`, `SameSite=Strict`, `Path=/`. `GET /` sets it to the process token. |
| Header | `Authorization: Bearer <token>` with the same process token. |
| Token | Generated at `hermes serve` startup and printed once on stdout. It is not written to the JSON log. |
| `Host` | Must be `{HERMES_UI_HOST}:{HERMES_UI_PORT}`. Otherwise `forbidden_host`. |
| `Origin` | Absent, the serve origin, or `http://127.0.0.1:5173`. Any other value is `forbidden_origin`. |

The Vite dev server proxies `/runs`, `/watchlist`, `/observability` and `/evaluations` to `hermes serve` and sets the `Authorization` header from `VITE_HERMES_UI_TOKEN`.

## Files

| Path | Rule |
| --- | --- |
| `web/` | React, Vite, and TypeScript. Phase 7 onward. |
| `web/package-lock.json` | Commit it when `web/` exists. |
| `web/node_modules/`, `web/dist/` | Gitignored. |
| `web/dist` | When present, `hermes serve` serves it at `/`. |

Do not serve `HERMES_DATA_DIR` as static files.

## Out of scope

Accounts, cloud hosting, dragging cards, editing a plan, and trading. Those do not get routes or controls in this phase.
