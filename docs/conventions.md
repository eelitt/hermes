# Conventions

Owner: day-to-day implementation rules. Last updated: 2026-12-27.

For coding workflow follow [CLAUDE.md](../CLAUDE.md).

## Packaging

- Project name and import package: `hermes`.
- Build backend: hatchling, src layout.
- Requires Python `>=3.12,<3.13`.
- Console script: `hermes = "hermes.cli:app"`.
- Commit `uv.lock`. Do not commit `.venv`.

Use the package names and lower bounds in [Locked stack](tech-stack.md#locked-stack). Exclude Phase 7 packages from the initial install. Add `pytest`, `pytest-asyncio`, `ruff` and `pyright` as dev dependencies.

Ruff: line length 100, select `E`, `F`, `I`, `UP`, `B`. Pyright: `typeCheckingMode = "basic"`, `include = ["src", "tests", "evals"]`.

## Configuration

`hermes.config.Settings` is a `pydantic_settings.BaseSettings` with `env_prefix="HERMES_"` and `env_file=".env"`. Field names map to the variables in `.env.example`.

`XAI_API_KEY`, `TAVILY_API_KEY`, `COINGECKO_API_KEY`, `EDGAR_USER_AGENT`, `GITHUB_PERSONAL_ACCESS_TOKEN`, and `LANGGRAPH_STRICT_MSGPACK` use their unprefixed names because they belong to other tools as well.

Before importing checkpoint code, set `LANGGRAPH_STRICT_MSGPACK=true` in the process environment, even without `.env`. Reject an explicit false setting. A value on `Settings` alone does not configure LangGraph.

`HERMES_MAX_TOOL_CALLS` defaults to eight dispatched research reads across all rounds. Deep runs use the independent `HERMES_DEEP_MAX_TOOL_CALLS` setting (1 to 20, default 20). Freeze the effective limit in graph state for resume. Separately cap researcher model turns at eight per run (fixed, not a new setting). Neither limit includes actor writes. `HERMES_MAX_RESEARCH_ROUNDS` defaults to two. See [routing](graph.md#routing).

A run fails at startup when `XAI_API_KEY` or `HERMES_LLM_MODEL` is empty, and the message names the missing variable. Tests may load `Settings` with both empty. The market server still starts when `TAVILY_API_KEY` and `COINGECKO_API_KEY` are empty.

`HERMES_LLM_REASONING_EFFORT` defaults to `medium`. `get_chat_model()` passes it to Grok as `reasoning_effort`.

`HERMES_MODEL_TIMEOUT_SECONDS` defaults to 60. `HERMES_TOOL_TIMEOUT_SECONDS` defaults to 30. Phase 0 lists both, and `HERMES_LLM_REASONING_EFFORT`, on `Settings`. The researcher enforces the timeouts in Phase 4.

## Code

- Type public functions. Prefer pydantic models at boundaries and ordinary Python inside a function.
- Graph nodes return a partial state dict.
- Logging uses the standard library logger named `hermes`. Level comes from `HERMES_LOG_LEVEL`. Each event is one JSON object, appended to `data/logs/hermes.jsonl` and written to stderr. Event names and fields are in `data.md`. Library code does not call `print`. The CLI uses Typer echo for the user summary.
- Prompt strings live in `hermes.graph.prompts` and do not interpolate the goal, notes, or tool payloads.
- Raise a dedicated `HermesError` for expected failures at the CLI boundary. Tool code returns the error envelope from `mcp.md` instead of raising for upstream faults.
- Comments explain a constraint that the code cannot say by itself, such as a rate-limit or a checkpoint setting. Leave the rest to names.

## Phase 9 benchmark CLI

`uv run hermes benchmark --model grok:MODEL_ID --model openai:MODEL_ID` runs the [fixed benchmark](evaluation.md#fixed-agent-benchmark). Supply one or more distinct models. Use `XAI_API_KEY` and/or `OPENAI_API_KEY` for selected providers. Confirm the paid scenario count interactively. Use positive `--repeats` (default 1) and optional positive `--limit` to run a prefix privately. Exit nonzero on task failures or incomplete execution.

## Verification

Run from the repository root (PowerShell on Windows) once Phase 0 exists:

```powershell
uv sync
uv run ruff check
uv run pyright
uv run pytest
node --test web/comparisons.test.mjs
npm.cmd --prefix web run build
```

Use `uv run ruff format` for formatting. Keep `uv run pytest -m live` separate from offline checks. See [test requirements](evaluation.md#unit-tests-that-must-exist).

## Phase 8 configuration

`HERMES_PRICING_FILE` optionally names a JSON file like [pricing.example.json](../pricing.example.json). Use exact model names with USD per million `input`, optional `cached_input` (defaults to input) and `output` tokens. Tool rates are USD per dispatch. Rates must be finite and nonnegative. Missing or invalid pricing leaves the affected charge unknown.

Validate each rate on load. Warn once per invalid entry using the group and one-based position, keeping names and values private. Retain valid rates.

Set `HERMES_OTEL_ENABLED=true` to enable OTLP/HTTP with the `observability` dependency group. Golden runs additionally require `HERMES_OTEL_EVAL_ENABLED=true`. Both default to false. Support `OTEL_SERVICE_NAME` (hermes), `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` and `OTEL_EXPORTER_OTLP_TRACES_HEADERS` from environment or .env. Keep headers private. See the [transport boundary](architecture.md#observability-boundary).

## CLI surface

`run`, `resume` and `trace` include known, reported and estimated USD charges, unpriced call counts and incomplete usage warnings. `trace` adds per-call diagnostics and links tool calls to the requesting model sequence.

Prefix the commands below with `uv run`, e.g. `uv run hermes run "Compare bitcoin and ethereum as a one-week watch."`

| Command | Behavior |
| --- | --- |
| `hermes run GOAL [--thread ID] [--yes] [--deep]` | New run. `--deep` selects deeper sourcing. `--yes` enables auto-approval for complete research on that run only. Partial exports require explicit approval on start and resume. Print reasons for partial and insufficient evidence. Prints the thread id, trace path, provider, model, and estimate against actual tokens. When the plan is out of scope, also print the refusal reason |
| `hermes resume THREAD_ID [--yes]` | Continue a pending decision or stopped thread. Bind a decision to the displayed action ID. Replay unresolved approved writes without prompting. Prints the same diagnosis fields as `run` |
| `hermes watchlist` | Print domain rows. Read-only |
| `hermes trace THREAD_ID` | Read-only diagnosis from the trace file: status, error, provider, model, estimate against actual tokens, per-node tokens and schema errors, failed tools, and checker edits. Does not open a checkpoint and does not call a tool. Works while `serve.lock` is held |
| `hermes eval [--limit N]` | Run the golden harness |
| `hermes serve` | Phase 7. Bind `HERMES_UI_HOST` and `HERMES_UI_PORT` and serve `ui.md`. Refuse a non-loopback host. Print the process token once on stdout. Do not write that token to the JSON log |

Generate thread ids with `uuid.uuid4().hex` when `--thread` is omitted. Validate supplied IDs against `^[A-Za-z0-9_-]{1,80}$` before opening any run path or inserting a row. A new run cannot reuse an existing ID.

## Dependencies

Add a library only when an owner doc names it. If implementation needs something new, add the decision row first. HTTP calls from market servers go through one small client wrapper per server so tests can substitute a transport.

## Documentation edits

Update the owner doc named in `docs/README.md` when behavior changes. Keep `docs/idea.md` historical. A new MCP tool updates `mcp.md`, the allowlist, and the catalog test together.
