# Handoff

**Phase 8.1 complete.** After building `web/`, use `uv run hermes serve` or try the [offline demo](README.md#inspect-costs-and-execution) with `uv run python tests/observability_demo.py`.

## Next action

No further phase is scheduled. Open a decision before starting [later work](docs/roadmap.md#later). Keep execution serialized. OQ-10 verified only overlapping in-process reads.

## Latest session · 2026-12-23

The runner preserves malformed traces in private `.corrupt` files, recovers available counts from SQLite and reconciles active runs from checkpoints. An inaccessible backup blocks mutations for that thread. Decision timestamps survive replay. Older decisions without reliable timing remain untimed.

Admin labels partial accounting and timing. Operations matches every recorded model. Evaluations uses atomic reports, shows skipped-file counts, compares task sets and suppresses cost deltas with incomplete coverage. The offline demo includes a regression, recovery, added and missing tasks and incomplete history.

Ruff, Pyright and the web build passed. Offline pytest passed 64 tests with the observability group and 63 with one exporter skip after restoring default dependencies. Headless Edge verified Admin navigation, trace inspection, comparison labels, baseline-only inspection and the 390 px mobile layout. No paid provider calls or live golden evaluations were run.
