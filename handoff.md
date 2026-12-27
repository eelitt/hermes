# Handoff

## Before you begin

Read [AGENTS.md](AGENTS.md) for repository rules and task-specific reading paths, then [open-questions.md](open-questions.md) for unresolved decisions. Skip anything already in context. Continue with the snapshot below.

## Current state

**Thin planner and researcher (2026-12-27).** Rank 5 is in place. The planner decides scope and which asset or company to research. Python fills missing intent, core topics and named-asset tools, then fetches quote, profile, snapshot and, on research runs, news before optional searches. Price-only lookups still skip news. Company discovery still refuses to quote an unresolved listing. Deep searches wait until the core snapshot exists. Listing rules and the analyst excerpt window are unchanged.

**Next action.** Restart the operator when idle so a new run uses this control plane. The existing pending SPCX export still awaits its owner's decision.

**This session.** Implemented the thin planner and researcher, updated the owner specs and decision log, and adjusted planner, researcher, tracing and observability tests. Ruff, Pyright, 129 offline tests, three Node tests and the web build passed. A live paid rerun was not started.
