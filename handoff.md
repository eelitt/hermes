# Handoff

## Before you begin

Read [AGENTS.md](AGENTS.md) for repository rules and task-specific reading paths, then [open-questions.md](open-questions.md) for unresolved decisions. Skip anything already in context. Continue with the snapshot below.

## Current state

**Research limitation cleanup (2026-12-27).** Company-name plans now drop guessed tickers and extra unbound equity snapshot steps. After a listing is bound, leftover equity-only steps for that symbol are removed. The checker reports market gaps only when a confirmed asset still lacks the read, splits listing-search failures from news failures, and no longer adds a generic planned-research-failed notice. Identity still stays unchecked without a planned listing excerpt.

**Next action.** Restart the operator when idle, then rerun `research tesla. risks and catalysts.` if a live check is wanted. The existing pending SPCX export still awaits its owner's decision.

**This session.** Implemented planner and researcher step cleanup, checker limitation repairs, Tesla regression tests, and owner-spec updates. Ruff, Pyright, 151 offline tests, Node tests and the web build passed. A live paid Tesla rerun was not run. Earlier same-issuer listing work passed Ruff, Pyright and 148 offline tests.
