# Open questions

No pending owner decisions. Existing specs apply until changed. Only the named phase exit depends on each check.

| Due | ID | Evidence needed |
| --- | --- | --- |
| 0 | OQ-11 | Clean process: verify actual strict checkpoint loading with and without `.env`. |
| 4 | OQ-8 | Windows `uv run`: verify stdio startup, including configured EDGAR and GitHub and one unavailable optional server. |
| 4 | OQ-12 | Restart tests: one logical write, continuous trace and correct final run row with SQLite checkpoints and receipts. |
| 7 | OQ-10 | Test overlapping runs on one `MCPAdapter`. Serialize execution until resolved. |

Add real gaps with the next unused ID (next: OQ-15; advance on use). Ask the owner for choices; verify technical checks. On resolution, update the owner spec and move the dated result to [history](docs/archive/pre-implementation.md#resolved-questions). Planned work belongs in the roadmap.
