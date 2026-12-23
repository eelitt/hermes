# Hermes documentation

Use [AGENTS.md](../AGENTS.md) for startup and phase reading paths, [CLAUDE.md](../CLAUDE.md) for coding workflow. Read the relevant contract below; keep code and its owner spec aligned in the same change.

Last updated: 2026-12-23.

| Document | Owns |
| --- | --- |
| [product.md](product.md) | Who Hermes is for, what a successful run produces, what is out of scope |
| [architecture.md](architecture.md) | Repository map, processes, trust boundaries, run lifecycle |
| [tech-stack.md](tech-stack.md) | Locked libraries, minimum versions, rejected options, decision log |
| [graph.md](graph.md) | Agent roles, state schema, routing, structured output, human approval |
| [mcp.md](mcp.md) | Server process model, tool names, inputs, outputs, errors |
| [data.md](data.md) | Domain schema, checkpoints, traces, cost accounting and export files |
| [evaluation.md](evaluation.md) | Golden tasks, operational metrics and test coverage |
| [conventions.md](conventions.md) | Packaging, config, logging, quality commands |
| [roadmap.md](roadmap.md) | Phase order and exit criteria |
| [ui.md](ui.md) | Operator page, dashboards, snapshot and HTTP routes |

## Optional background

[Stack rationale](stack-rationale.md) explains tradeoffs in plain language. [History](archive/pre-implementation.md) records previous sessions and resolved questions. [Future considerations](future-considerations.md) records scaling, authorization, and hosting options that are not yet in scope. None of these override the specs. Skip them for routine implementation.

## Maintenance

Write these documents so an agent can implement from them. `stack-rationale.md` is the one narrative doc. Leave it in plain language.

- Keep each fact in one owner doc. Other docs link to it.
- Use the identifiers the code will use: command names, route paths, JSON fields, status strings, file paths, and setting names.
- State behavior as rules an agent can check. Prefer a table or a fenced schema over a paragraph.
- Keep a prohibition next to the behavior it constrains.
- Leave history and motivation in the decision log or in `stack-rationale.md`.
- When a dependency's API has moved, update `tech-stack.md` and the affected contract. Do not leave a compatibility shim in the docs.
- Date a doc when its normative content changes.
