# Data

Owner: SQLite schema, checkpoints, traces, and export format. Last updated: 2026-12-27.

## Files

All runtime files live under `HERMES_DATA_DIR`, default `./data`, which is gitignored.

| Path | Writer | Purpose |
| --- | --- | --- |
| `hermes.db` | Local MCP server and `hermes.runs` | Watchlist, notes, run metadata |
| `checkpoints.db` | `AsyncSqliteSaver` inside `hermes.runs` | LangGraph checkpoints and interrupts |
| `exports/<run-id>.md` | Local server `export_markdown` | Human-readable result |
| `runs/<run-id>.json` | `hermes.runs` | Redactable, restart-safe trace of one run |
| `runs/<run-id>.lock` | `hermes.runs` | CLI process lock for the run; the OS releases ownership on exit |
| `logs/hermes.jsonl` | `hermes.tracing` | Append-only event log across runs |
| `evals/<timestamp>.json` | `hermes eval` | One eval report. Gitignored with the rest of `data/` |
| `benchmarks/<timestamp>.json` | `hermes benchmark` | Phase 9 private serial attempt, task definitions, model settings, versions, scores and structured decision diagnostics. Atomically replace after each task. Interrupted records stay incomplete. |
| `reports/<timestamp>.json` | `hermes benchmark` | Immutable local summary of a complete full benchmark. Keep model IDs, versions, scenario titles, pass checks, counts, latency and model cost. Exclude goals, model text, traces, credentials, paths and internal errors. |
| `serve.lock` | `hermes serve` | Phase 7 process lock. Body in `architecture.md` |

`hermes.runs` creates the data directory before it compiles the graph. The local server creates it again if a test invokes the server alone. Enable WAL on `hermes.db`:

```sql
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
```

Open short-lived connections. `hermes.runs` and the local server may both write `hermes.db`. Graph nodes may not. One graph process opens `checkpoints.db`. The lock is in `architecture.md`.

Deletion commits terminal row removal, ID reservation and a `pending_deletions` entry atomically. Cleanup removes the active trace and checkpoint thread idempotently before clearing that entry. After cleanup keep only the ID in `deleted_runs` to block reuse. Watchlist entries, notes, receipts, Markdown exports, preserved damaged files and shared event logs remain.

## Domain schema

```sql
CREATE TABLE IF NOT EXISTS watchlist_items (
  id INTEGER PRIMARY KEY,
  asset_type TEXT NOT NULL CHECK (asset_type IN ('crypto', 'equity')),
  symbol TEXT NOT NULL,
  name TEXT NOT NULL,
  thesis TEXT NOT NULL,
  risks_json TEXT NOT NULL,
  entry_criteria TEXT NOT NULL,
  flip_if TEXT NOT NULL,
  coin_id TEXT,
  confidence TEXT NOT NULL CHECK (confidence IN ('low', 'medium', 'high')),
  source_run_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (asset_type, symbol)
);

CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  body_markdown TEXT NOT NULL,
  tags_json TEXT NOT NULL,
  source_run_id TEXT,
  idempotency_key TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS write_receipts (
  action_id TEXT PRIMARY KEY,
  request_json TEXT NOT NULL,
  result_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_deletions (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS deleted_runs (id TEXT PRIMARY KEY COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  goal TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('running', 'interrupted', 'completed', 'failed', 'cancelled')),
  artifact_path TEXT,
  prompt_tokens INTEGER,
  completion_tokens INTEGER,
  created_at TEXT NOT NULL,
  finished_at TEXT
);
```

Timestamps are UTC ISO-8601. `risks_json` and `tags_json` are JSON arrays. `coin_id` is null for an equity and required for crypto. For the same `(asset_type, symbol)`, a different crypto ID is a `ticker_conflict`, never an update. A valid upsert updates `thesis`, `risks_json`, `entry_criteria`, `flip_if`, `confidence`, `source_run_id`, and `updated_at`, preserving identity and `created_at`. Quote and profile figures stay in the export.

`hermes.runs` inserts `runs` at start and updates it at finish. It writes `interrupted` when the actor pauses and `running` when the run resumes. It writes `cancelled` when the user cancels. Startup reconciliation is in `architecture.md`. The local server reads `source_run_id` as an opaque string; it does not require a matching `runs` row, so server tests can run without the CLI.

## Write recovery

The local server uses `action_id` (`{thread_id}:{index}`) as the receipt key. For `watchlist_add` and `note_save`, begin a SQLite write transaction before checking receipts. Compare the tool name and all validated arguments serialized as stable, sorted JSON. An identical replay returns the recorded envelope without touching the row or its timestamps, even if a later run changed it. Reusing an ID with different input returns `invalid_input`.

On a new ID commit the mutation and its receipt together before replying. Store definitive domain refusals as receipts without a mutation. A rollback leaves neither change nor receipt. A note's `idempotency_key` equals its action ID.

For the single export per run the file itself is the receipt. Write the frozen Markdown as UTF-8 to a temporary file in the export directory, flush and sync, then publish atomically **without replacing** an existing destination. If already present, compare bytes: identical returns the same path; different returns `invalid_input` without modifying the file. Discard temporary files after use. Never infer success from a temporary file.

Publication uses `os.link` and requires a filesystem that supports hard links. Do not follow a symlink or Windows junction for `exports/` or accept a symlink as a file receipt.

## Checkpoints

Use `AsyncSqliteSaver` on `checkpoints.db` with synchronous durability between graph steps. The configurable key is `thread_id`, and it equals `runs.id`. Resume continues a pending decision or the next checkpointed step without rebuilding the action list.

Keep checkpoint writes on this file only. Do not point the saver at `hermes.db`.

Use a strict `JsonPlusSerializer` with the graph payload classes explicitly allowed for the runner's saver. Never change the global serializer to accept arbitrary classes.

## Trace

For provisional equity snapshots store only `provisional_symbol` and `short_name` in the successful tool payload. Numeric previews must never show an unresolved candidate's metrics. Verified fields can enter research notes after confirmation.

Copy checked `research_quality` and `quality_reasons` to the run snapshot. Older traces may omit both. Record the provider channel and sanitized error category on read spans without raw exception messages.

Phase 8.1 adds optional fields to version 2. `history_incomplete` marks a rebuilt trace. `usage_baseline` holds the surviving run-row counts before new calls, which are added once. A missing model identity is shown as unknown. Leave missing counts null. If the provider supplies raw usage, require each raw count before accepting the normalized value, including explicit zero. Otherwise use available normalized usage. An actual charge remains valid with partial usage. Estimates require both counts.

`cost.coverage_incomplete` means the invocation denominator is unavailable for legacy or rebuilt history. Retain legacy node flags in `usage_incomplete`. Timelines expose `known_active_ms` for measured segments and `timing_incomplete` for unknown durations or missing history. Leave `active_ms` null when partial. Recovered approval waits require the original interrupt start and checkpointed decision time. Leave the duration unknown when either is missing.

Record `deep` and effective `read_limit` in new run checkpoints and snapshots. Older traces can omit them. New files use `trace_version: 2` and preserve the original fields shown below. Store UTC `started_at`, `spans` in invocation order and a `cost` summary. Each span has an opaque ID, parent ID, sequence, kind, name, timestamps, status and duration in milliseconds when known. Record starts before dispatch. Leave incomplete attempts interrupted on recovery. Preserve legacy files and show only recoverable details.

| Kind | Details |
| --- | --- |
| `run` | One execution segment per graph start or continuation. Waiting for approval occurs between segments. |
| `node` | Attempt, research round or actor phase, usage, cost and schema retry marker |
| `model` | Structured or research call, model, input/output counts, optional cached and reasoning details, failure and direct cost |
| `tool` | Server, read/write access, source, requesting `model_id` where applicable, step, round, action ID, outcome and direct fee |
| `approval` | One per action ID. Resolve the wait from the checkpointed manual or automatic decision. A cancelled wait has no decision. |
| `checker` | Counts and demotion reasons for this invocation |

`nodes` and `tool_calls` reference the corresponding span with `span_id`. Sum direct model and tool charges once. Node rollups and model links do not incur additional charges. Store integer USD ticks (10 billion per dollar). Prefer a nonnegative provider `cost_in_usd_ticks`, including zero. Otherwise estimate from reported tokens using the matching model card. Subtract cache reads from input before charging the cached rate. Normalized output already includes reported reasoning. Keep the applied rates with the estimate. Local tools have zero direct fees. Unpriced external calls have null cost. Report actual and estimated ticks, known subtotal, coverage counts and incomplete usage separately.

`hermes.runs` atomically replaces `data/runs/<run-id>.json` after each finished call, checkpoint, interrupt and stop. Reload it before resuming. Keep earlier node attempts, calls, model identity, checker counts and usage; append new attempts once and derive totals from the combined history. Each write attempt includes `action_id`. The checkpoint wins for action status and cursor. A lost reply is not evidence of failure; record uncertainty until replay resolves it.

`pending` holds the frozen interrupt or null. `server_gaps` lists optional servers that could not start. A write with no confirmed reply has `ok: null` and an error code such as `uncertain` or `timeout`. Its run stays `running` without a live task. On terminal recovery set `finished_at` from the checkpoint, even if the prior trace lacked it.

Optional node diagnostics: `schema_retry: true` identifies a structured-output correction, not a normal graph revisit. `schema_error` records a constraint code or validation field and type without input values. `error_code` records model failures such as `timeout`; `usage_incomplete: true` means at least one model call lacked token counts. Analyst `watch_demotions` maps each demoted source to `missing_save_intent`, `missing_identity`, `missing_quote`, `identity_conflict`, `unverified_listing` or a validation field and error type. No raw model response is logged.

```json
{
  "id": "thread-id",
  "goal": "...",
  "status": "completed",
  "error": null,
  "llm": {"provider": "grok", "model": "grok-4"},
  "prompt_hashes": {"planner": "", "researcher": "", "analyst": ""},
  "nodes": [
    {
      "name": "analyst",
      "attempt": 1,
      "latency_ms": 0,
      "prompt_tokens": null,
      "completion_tokens": null,
      "schema_error": null
    }
  ],
  "checker": {
    "facts_filled": 0,
    "briefs_added": 0,
    "watches_demoted": 0,
    "export_inserted": false,
    "needs_more_research_forced_false": false
  },
  "plan": {},
  "notes": [],
  "analysis": {},
  "actions": [],
  "artifact_path": "...",
  "tool_calls": [
    {
      "name": "crypto_quote",
      "ok": true,
      "error_code": null,
      "duration_ms": 0,
      "research_round": 1,
      "payload": {}
    }
  ],
  "estimate": {"prompt_tokens": 0, "method": "chars_div_4"},
  "usage": {"prompt_tokens": null, "completion_tokens": null}
}
```

`prompt_hashes` is the sha256 of each node's static system string. The system text is not copied into the trace. `nodes` includes a schema retry as its own entry. `schema_error` is null when that attempt validated. `checker` is the diff between the model object and the object the actor saw. `tool_calls` is the ordered list the researcher and actor actually invoked, including failed envelopes. Text inside a stored payload is truncated to 1200 characters. `timeout` and `cancelled` are runner error codes. Token totals come from `usage_metadata` on AI messages when the provider supplies them. Missing provider usage is null, not zero. `usage` is the sum of the node entries.

`estimate.prompt_tokens` is `len(text) // 4`. The text is the static system strings, counted once, plus the goal, plus `HERMES_MAX_TOOL_CALLS` times 500 characters, plus an 8000-character upper bound for the analyst notes. The estimator does not call a provider and does not wait to see how many notes were stored.

On terminal reconciliation recover the finish time from the terminal checkpoint timestamp if the final trace update is missing. Preserve the original history and refresh status, error and artifact path before updating the run row.

## Run log

`hermes.tracing` appends one JSON object per event to `logs/hermes.jsonl`. Each line is one `json.dumps` result. `ts` is UTC ISO-8601. Every line has `ts`, `event`, and `run_id`.

| `event` | Extra fields |
| --- | --- |
| `run.started` | goal, provider, model |
| `run.finished` | status, latency, estimate, actual token totals |
| `node.started`, `node.finished` | node name, attempt |
| `llm.started`, `llm.finished` | provider, model, latency, and token counts when the provider returned them. No prompt text |
| `tool.started`, `tool.finished` | tool name, `ok`, `error_code`, `duration_ms`. No payload |
| `checker.applied` | the `checker` counts from the trace |
| `approval.waiting`, `approval.resumed` | action ID, tool name and decision when known. No arguments |

The SSE `progress` payload in `ui.md` uses these same `event` strings. Stderr follows `HERMES_LOG_LEVEL`. The serve process token is not written here.

## Export markdown

Mark partial exports immediately below the title and list quality reasons before the goal. Insufficient evidence has no export. Existing frozen bodies remain byte-stable.

`export_markdown` requires these headings, in order:

```markdown
# {title}

## Goal
## Summary
## Evidence
## Candidates
## Risks
## Actions taken
## Gaps
```

`hermes.graph.render.render_export` supplies the body after the non-export actions. The actor passes it through. The server checks that each heading is present before it writes the file. A body that fails the check returns `invalid_input` and does not create a file. The server does not parse the lines inside a section and does not compose the body.

When `briefs` is empty, the body still has every heading. `## Evidence` carries the reason no asset was briefed.

When `briefs` is not empty, `## Evidence` has one `### {symbol}` block per brief, in brief order:

- `What it is: {what_it_is}` when known and distinct from cited context
- `Market data: {source}`
- one line per fact, in the field order in `graph.md`: `{field}: {value} ({source})`, appending `, as of {as_of}` when `as_of` is not null
- Prior thesis when available

`## Candidates` includes only proposed watches, in brief order, with symbol, reassessment condition, confidence, thesis, risks and entry criteria. If none qualify, state that no changes are proposed.

Include evidence categories, warnings, cited recent developments, catalysts, risks and monitoring points, and reported versus inferred claims. When the analysis includes them, also write bull and bear cases with observable signals and dated upcoming events with timing labels. Interactive baseline comparisons stay local and outside frozen Markdown. Append cited non-risk findings and article references to `## Evidence`. Include analytical risks under `## Risks` regardless of candidate disposition, alongside any watch-specific risks. Use readable save names and states for prior actions and plain-language limitations under `## Gaps`. Preserve the exact frozen export for approval and recovery. Historical files are unchanged.

## Privacy

The UI and retained evaluation timelines expose only span metadata, plan step numbers, numeric market fields and result counts. Never include a raw tool payload, approval arguments, goal, prompt, model response, checkpoint or log in this projection. External OTLP attributes are narrower. Send opaque IDs, operation names, server, model, usage, charge, timing, outcome, decision mode and allowlisted error codes. Exclude previews, operator IDs, action IDs, file paths, headers and free text.

Traces, the JSON log, and exports may contain goal text and market snippets. They are local artifacts. Examples committed into `evals/golden/` use public tickers and coins and contain no personal account data.
