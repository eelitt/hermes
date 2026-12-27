# Handoff

## Before you begin

Read [AGENTS.md](AGENTS.md) for repository rules and task-specific reading paths, then [open-questions.md](open-questions.md) for unresolved decisions. Skip anything already in context. Continue with the snapshot below.

## Current state

**Graph test split (2026-12-27).** Shared graph fixtures and helpers now live in `tests/conftest.py` and `tests/graph_helpers.py`. Planner repairs, analyst checker cases, company-identity runs, and the remaining graph cases moved to `test_planner.py`, `test_analyst.py`, `test_identity.py`, and a shorter `test_graph.py`. The same 71 graph cases still run.

**Next action.** Restart the operator when idle, then rerun `research tesla. risks and catalysts.` if a live check is wanted. The existing pending SPCX export still awaits its owner's decision.

**This session.** Split the graph tests, extracted shared helpers, and recorded the new test files in `docs/evaluation.md` and `docs/architecture.md`. Ruff, Pyright, and 151 offline tests passed after the split. Node tests and the web build were not rerun. A live paid Tesla rerun was not run. Earlier research limitation cleanup passed Ruff, Pyright, 151 offline tests, Node tests and the web build.
