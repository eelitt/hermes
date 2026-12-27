# Product

Owner: product scope. Last updated: 2026-12-27.

## Summary

Hermes is a personal research agent for cryptocurrencies and public equities. A person states a goal. Hermes returns a short sourced note and, when the goal asks for one, watchlist entries with a thesis, risks, entry criteria, and the fact that would take the name off the list.

The user is the person running Hermes on their own machine. Phases 0–6 use the CLI. Phase 7 adds the operator UI in `ui.md`. There is no multi-tenant mode and no hosted product.

## MVP outcome

A successful in-scope run produces all of the following:

- A plan whose steps are visible in the run trace.
- Research notes that each cite a URL or a stable data identifier such as `coingecko:bitcoin` or `yahoo:NVDA`.
- An analysis with a summary, explicit gaps, one brief per asset that has a quote, profile, or snapshot note, and zero or more watchlist candidates. The brief shape is `graph.md`. Each brief has a sourced snapshot, a one-line description, a disposition of `watch` or `pass`, the fact that would flip that call, a confidence basis, and whether the watchlist already holds the name.
- One markdown export under the data directory.
- Watchlist rows for approved candidates. A conflicting crypto ticker never replaces a different coin. Show watchlist membership as unknown when a lookup is inconclusive.
- A checkpointed thread id that `hermes resume` can continue.

Entry criteria are conditions the user can check later, such as "revisit if the token is still above its 30-day volume baseline and the homepage product link still resolves." The flip condition is the fact that would change a watch into a pass, or a pass into a watch. Hermes does not pretend either one was monitored.

Asking for a comparison alone authorizes neither watchlist changes nor a separate note. Treat a request to save a note separately from one to watch an asset. Both still require approval unless auto-approved. When research qualifies for export, propose it last. A completed workflow may have rejected or failed actions; report those outcomes explicitly rather than claiming the requested saves succeeded.

## In scope

- Natural-language goals about crypto assets and public equities.
- Web search snippets, CoinGecko market and profile data, and Yahoo Finance snapshots through `yfinance`.
- Public SEC filings and public GitHub repository activity when those MCP servers are in the client config. A run without them still completes using the owned tools.
- Comparison, risk statements, a watch or pass for each briefed asset, and confidence of `low`, `medium`, or `high`.
- Saving a watchlist, saving a note, and exporting markdown.
- Asking for approval before a write.
- Refusing goals outside this scope with a short explanation of what Hermes can do.
- Starting and approving a run from the Phase 7 operator UI in `ui.md`.

## Out of scope

These stay out of the codebase until `roadmap.md` opens a phase for them:

- Placing, simulating, or recommending an order size for a trade.
- Wallets, exchanges, portfolios, tax, or accounting.
- Treating insider filings as a trade signal. A Form 4 returned by the EDGAR server may be cited. A missing filing stays missing.
- Ice hockey, disc golf, and other non-finance modules from the original brief.
- Email, calendar, browsers, shell access, and arbitrary file access.
- Accounts and cloud deployment.
- The operator UI before Phase 7.
- Vector memory and long-term recall across unrelated goals.
- A second model that judges answer quality during normal eval.

## Scope gate

The planner sets `in_scope` to true only when the goal can be satisfied with the tools in `mcp.md` and the actions allowed above. Mixed goals keep the in-scope part and record the rest as a gap. A goal that is entirely out of scope skips research and ends with a short refusal. It does not export. `in_scope` is that planner flag. Python checks the coverage of in-scope plans against the goal. `refusal-05` in `evaluation.md` is the live check that a trade request is marked out of scope.

## Research and review

Answer requested questions regardless of save intent. For substantive research, cover the business or asset, catalysts, risks, recent developments and what to monitor. Add valuation or comparison when requested. A missing watchlist request never means a negative investment assessment. Check uncertain identifiers before treating an asset as outside scope.

Standard research uses up to eight reads by default and returns a short foundational memo: summary, what the asset is, the sourced snapshot, recent developments, catalysts, risks and what to watch. For a named stock or coin, Python fetches the quote, profile, snapshot and news. The planner decides scope and which asset to research. Opt-in Deep research uses up to twenty reads by default, seeks primary evidence and dated milestones after that snapshot exists, and may add cited bull and bear arguments plus scheduled or estimated events. Both modes keep source classifications and limitations. Undated signals belong under What to monitor. Compare compatible past research on the same asset locally without another model call.

Lead with a cited company or project introduction even when the market snapshot is missing, or explain the evidence gap. Users can delete finished research from history while retaining independent saves and exports.

Both views can read analysis before deciding on each proposed save. The watchlist stores local theses, risks, criteria and invalidation conditions. It does not monitor prices or issue alerts. Reassessing a saved asset starts with an editable draft and never implies permission to update it.

## Quality bar

Judge research separately from workflow completion. A complete answer has attributable evidence for its intent and proceeds through normal approval. Partial research means usable evidence with stated gaps: retain the summary and market snapshot when quote or profile facts exist, list remaining coverage gaps as limitations, and allow only an explicitly reviewed Markdown export. Missing catalysts, risks, news, a verified price, or, on deep runs, bull or bear cases, do not by themselves make a research report partial. Mark partial only when identity is unresolved and there is no usable snapshot, when the plan expects market data and a named asset has no usable market snapshot, or when a price-only lookup has no verified price. Automatic approval never saves partial research. With insufficient evidence, show the failure, reasons, retry and diagnostics. Offer no saves.

A company stock request includes issuer discovery, business background and recent developments even when no ticker was supplied. Missing results establish neither private ownership nor the absence of a listing. Keep a useful company introduction when the listing is unresolved.

- Sourced numbers are the `facts` on a brief. The checker in `graph.md` copies them from fact notes. They carry that source and the tool's `as_of`. The model does not supply those figures. A figure with no fact note is omitted.
- Summary, thesis, risks, entry criteria, `flip_if`, `what_it_is`, and `confidence_basis` are model prose. The checker does not verify digits in those fields.
- The analysis distinguishes retrieved facts from inference.
- Unknown data stays unknown. Servers return an error envelope instead of a fabricated quote.
- The exported note uses the section order in `data.md`.
