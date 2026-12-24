# Handoff

**Phase 9 implemented.** Rebuild `web/` after frontend changes and start `uv run hermes serve`. See [Agent benchmark](README.md#agent-benchmark) for the paid CLI. The live five-task `hermes eval` command remains separate.

## Next action

No further phase is scheduled. A paid benchmark is optional. No real results were published during implementation. Keep execution serialized and open a decision before starting [later work](docs/roadmap.md#later).

## Latest session · 2026-12-24

Researcher is the default view for research, approvals and Agent report. Developer adds technical details, Operations and Evaluations. The browser migrates the existing `hermes.ui.mode` preference from `normal` or `admin`. Both views share local authorization. API contracts and approval handling are unchanged.

Ruff, Pyright and the production web build passed. Offline `uv run --no-sync pytest` passed 68 tests with one optional exporter skip. Headless Edge verified preference migration, the live stream, pending approvals and navigation using synthetic runs at 1280 and 390 px. No paid calls. If the server predates Phase 9, stop it before syncing and restarting to load the benchmark routes.
