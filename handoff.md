# Handoff

## Before you begin

Read [AGENTS.md](AGENTS.md) for repository rules and task-specific reading paths, then [open-questions.md](open-questions.md) for unresolved decisions. Skip anything already in context. Continue with the snapshot below.

## Current state

**Research quality and recovery.** Standard research defaults to eight reads. Deep research (UI or CLI `--deep`) defaults to twelve. Reports include per-asset context, source labels, supported cases and dated events. The operator compares compatible reports locally. Confirmed terminal deletion keeps independent saves and retries unfinished cleanup.

**Next action.** Restart the operator when idle and refresh. Review fresh standard and deep reports for sourcing quality. Legacy equities without checked identity cannot serve as comparison baselines. No further phase is scheduled.

**This session.** Ruff, Pyright, offline pytest (91 passed, one skipped), three Node comparison tests, web build with typecheck and diff checks passed. Synthetic Edge checks covered desktop Researcher and mobile Developer comparisons, journal, events and deletion before final cleanup-message and label edits. No live model, provider or paid benchmark runs. Earlier checks covered web-only reports and watchlist review.
