# Handoff

**Phase 7 complete.** The [local operator UI](README.md#local-operator-ui) runs with `uv run hermes serve` after building `web/`. It shares the CLI runner, data directory and approval checkpoints.

## Next action

No further phase is scheduled. Open a decision before starting [later work](docs/roadmap.md#later). Keep execution serialized: OQ-10 verified only overlapping in-process reads.

## Latest session · 2026-12-19

The operator page now defaults to a plain-language Normal view, with an Admin toggle stored in `localStorage`. Board cards show a per-column progress bar and animate when a snapshot moves them. Offline preview on a temporary directory and delayed fake model confirmed Normal approvals, Admin raw fields, and a card moving from Analyzing to Awaiting approval to Done. No paid calls. The user's live `hermes serve` was left running.

Web production build, Ruff, and the API and tracing tests passed. Rebuild `web/` and reload the page to see the toggle.
