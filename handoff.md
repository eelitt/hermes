# Handoff

**Phase 3 complete.** The graph reaches checked proposals and prepares the first action. No writes are dispatched. The CLI still provides help only.

## Next action

Implement [Phase 4: resumable runs](docs/roadmap.md#phase-4--runs-a-person-can-resume) using the Phase 4 reading path in [AGENTS.md](AGENTS.md). Extend the actor past preparation. Map transport names to the graph's unprefixed names in `mcp_runtime`.

- Blockers: none. Verify OQ-8 and OQ-12 before Phase 4 exit.

## Latest session · 2026-12-19

Ruff, Pyright and 26 offline tests passed. Scripted graph tests include both in-process servers, per-asset retries, both budgets, evidence projection, mixed intent, refusal and prompt separation. Grok schemas bound offline; no live calls.
