# Handoff

## Before you begin

Read [AGENTS.md](AGENTS.md) for repository rules and task-specific reading paths, then [open-questions.md](open-questions.md) for unresolved decisions. Skip anything already in context. Continue with the snapshot below.

## Current state

**Analyst prompt shortened (2026-12-27).** The analyst system prompt keeps the same research, citation, watch and retry rules, with duplicate orders removed and colliding field rules named. Checker behavior from the earlier 2026-12-27 fixes is unchanged: research stays complete when a profile snapshot exists without a verified price; a missing price still blocks a watch.

**Next action.** Restart the operator when idle so a new run uses this prompt. The existing pending SPCX export still awaits its owner's decision.

**This session.** Shortened `prompts.analyst()`. Ruff, Pyright and 135 offline tests passed. Node tests, the web build and a live paid rerun were not run. Earlier this day, checker fixes passed those Node and web checks.
