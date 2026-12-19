# Handoff

**Phase 0 complete.** Python 3.12 package, lockfile, CLI help, settings and offline tests are in place. No research commands yet.

## Next action

Implement [Phase 1: domain and local server](docs/roadmap.md#phase-1--domain-and-local-server) using the Phase 1 reading path in [AGENTS.md](AGENTS.md).

- Blockers: none.

## Latest session · 2026-12-19

`uv sync`, Ruff, Pyright and all four offline tests passed. OQ-11 resolved: the SQLite saver blocked unregistered model reconstruction with and without `.env`. Call `load_settings()` before checkpoint imports.
