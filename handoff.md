# Handoff

**Phase 7 complete.** The [local operator UI](README.md#local-operator-ui) runs with `uv run hermes serve` after building `web/`. It shares the CLI runner, data directory and approval checkpoints.

## Next action

No further phase is scheduled. Open a decision before starting [later work](docs/roadmap.md#later). Keep execution serialized: OQ-10 verified only overlapping in-process reads.

## Latest session · 2026-12-19

Rewrote [future considerations](docs/future-considerations.md) in plain language with diagrams. The recommended hosted shape is unchanged: one always-on copy, an HTTPS front door, page and commands together, a lasting data disk, and an owner login. Local `hermes serve` is unchanged. Accounts and cloud hosting stay out of scope until the owner specs open that work.
