import json
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError

from hermes.config import Settings
from hermes.domain.models import NoteSave, WatchAdd
from hermes.graph import prompts
from hermes.graph.nodes.evidence import identities, membership
from hermes.graph.nodes.planner import export_action
from hermes.graph.routing import CRYPTO, EQUITY, MAX_TURNS, attempts, can_retry, keys
from hermes.graph.state import (
    CRYPTO_FIELDS,
    EQUITY_FIELDS,
    Analysis,
    AssetBrief,
    BriefProse,
    Draft,
    DraftWithNote,
    ProposedAction,
    ResearchNote,
    SnapshotFact,
    State,
    WatchCandidate,
)
from hermes.llm import structured, validation_code
from hermes.tracing import benchmark_decision, checker_applied


def _evidence(notes: list[ResearchNote]) -> list[dict]:
    evidence = []
    snippets = 0
    for note in notes:
        if note.source.startswith("attempt:"):
            continue
        if note.tool == "search_web" and note.kind == "fact":
            snippets += 1
            if snippets > 8:
                continue
        evidence.append(note.model_dump(mode="json", exclude={"metadata", "retrieved_at"}))
    return evidence


def _fallback(source: str, tools: tuple[str, ...], present: set[str]) -> BriefProse:
    basis = ", ".join(f"{t}: {'present' if t in present else 'missing'}" for t in tools)
    return BriefProse(
        source=source,
        what_it_is="unknown",
        disposition="pass",
        flip_if="Unknown.",
        confidence="low",
        confidence_basis=basis,
        thesis=None,
        risks=[],
        entry_criteria=None,
    )


def _candidate(brief: AssetBrief, run_id: str, index: int) -> WatchAdd:
    fields = brief.model_dump(include=set(WatchCandidate.model_fields))
    if brief.asset_type == "crypto":
        fields["coin_id"] = brief.source.partition(":")[2]
    return WatchAdd.model_validate(
        {**fields, "source_run_id": run_id, "action_id": f"{run_id}:{index}"}
    )


def check(
    state: State, draft: Draft, settings: Settings, run_id: str
) -> tuple[Analysis, dict[str, str]]:
    plan = state["plan"]
    assert plan
    notes = state["notes"]
    gaps = [*plan.exclusions, *draft.gaps]
    for note in notes:
        if note.kind == "gap":
            gaps.append(
                f"{note.step_id} {note.requested_asset or ''} {note.claim}".replace("  ", " ")
            )
    briefs: list[AssetBrief] = []
    candidates: list[WatchCandidate] = []
    actions: list[ProposedAction] = []
    demotions = {}
    assets = identities(notes)
    order = dict.fromkeys([b.source for b in draft.briefs if b.source in assets] + list(assets))
    for source in order:
        identity = assets[source]
        kind = identity["asset_type"]
        identifier = source.partition(":")[2]
        symbol = identity.get("symbol", identifier)
        crypto = kind == "crypto"
        tools = CRYPTO if crypto else EQUITY
        evidence = [n for n in notes if n.source == source and n.tool in tools]
        present = {n.tool for n in evidence}
        latest = {n.metadata["field"]: n.metadata for n in evidence}
        facts = [
            SnapshotFact.model_validate(
                {
                    "field": field,
                    "source": source,
                    "value": latest[field]["value"],
                    "as_of": latest[field]["as_of"],
                }
            )
            for field in (CRYPTO_FIELDS if crypto else EQUITY_FIELDS)
            if field in latest
        ]
        complete = "symbol" in identity and "name" in identity
        if not complete:
            gaps.append(f"{source}: missing symbol or name")
        covered, row = membership(notes, kind, symbol) if "symbol" in identity else (False, None)
        if not covered:
            gaps.append(f"{source}: watchlist membership unknown")
        if row and crypto and row.metadata.get("coin_id") != identifier:
            gaps.append(f"{source}: ticker conflict for {symbol}")
            row = None
        choices = [b for b in draft.briefs if b.source == source] or [
            _fallback(source, tools, present)
        ]
        options = [
            AssetBrief(
                **b.model_dump(),
                asset_type=kind,
                symbol=symbol,
                name=identity.get("name", "unknown"),
                facts=facts,
                already_watched=bool(row) if covered else None,
                prior_thesis=row.claim.removeprefix("thesis=") if row else None,
            )
            for b in choices
        ]
        selected = options[0]
        for option in options:
            if option.disposition != "watch":
                continue
            if not plan.save_requested:
                demotions[source] = "missing_save_intent"
                break
            if not complete:
                demotions[source] = "missing_identity"
                break
            if tools[0] not in present:
                demotions[source] = "missing_quote"
                break
            try:
                watch = _candidate(option, run_id, len(actions))
            except ValidationError as exc:
                demotions[source] = validation_code(exc)
                continue
            demotions.pop(source, None)
            selected = option
            args = watch.model_dump(exclude_none=True)
            candidates.append(WatchCandidate.model_validate(args))
            actions.append(
                ProposedAction(
                    action_id=watch.action_id,
                    tool_name="watchlist_add",
                    arguments=args,
                    reason=f"Watch {symbol}",
                )
            )
            break
        if source in demotions:
            selected.disposition = "pass"
        if selected.disposition == "pass":
            selected.thesis = selected.entry_criteria = None
            selected.risks = []
        if ("description" if crypto else "summary") not in latest:
            selected.what_it_is = "unknown"
        briefs.append(selected)

    if plan.note_requested:
        content = draft.note if isinstance(draft, DraftWithNote) else None
        args = content.model_dump() if content else {}
        try:
            saved = NoteSave.model_validate(
                {
                    **args,
                    "source_run_id": run_id,
                    "action_id": f"{run_id}:{len(actions)}",
                }
            )
        except ValidationError:
            gaps.append("Requested note is missing or invalid")
        else:
            actions.append(
                ProposedAction(
                    action_id=saved.action_id,
                    tool_name="note_save",
                    arguments=saved.model_dump(),
                    reason="Save requested note",
                )
            )
    actions.append(export_action(run_id, len(actions), draft.export_title))
    analysis = Analysis(
        summary=draft.summary,
        briefs=briefs,
        candidates=candidates,
        gaps=list(dict.fromkeys(gaps)),
        needs_more_research=draft.needs_more_research and can_retry(state, settings),
        actions=actions,
    )
    return analysis, demotions


async def analyst(state: State, model: Any, settings: Settings, run_id: str) -> dict:
    plan = state["plan"]
    assert plan
    context = {"plan": plan.model_dump(), "evidence": _evidence(state["notes"])}
    context["remaining"] = {
        "rounds": settings.max_research_rounds - state["research_rounds"],
        "reads": settings.max_tool_calls - state["reads_used"],
        "turns": MAX_TURNS - state["research_turns_used"],
    }
    try:
        draft = await structured(
            model,
            DraftWithNote if plan.note_requested else Draft,
            [
                SystemMessage(content=prompts.analyst()),
                HumanMessage(content=state["goal"]),
                HumanMessage(content=json.dumps(context)),
            ],
        )
    except ValueError as exc:
        return {"error": str(exc)}
    original = [b.source for b in draft.briefs]
    analysis, demotions = check(state, draft, settings, run_id)
    if settings._benchmark_provider:
        seen = attempts(state["notes"])
        missing = sorted(
            {
                f"{tool}:{asset}"
                for step in plan.steps
                for step_id, tool, asset in keys(step)
                if asset and seen.get((step_id, tool, asset)) != "ok"
            }
        )
        benchmark_decision(
            sources=original,
            checked_sources=[b.source for b in analysis.briefs],
            gaps=draft.missing_evidence,
            missing=missing,
            requested=draft.needs_more_research,
            routed=analysis.needs_more_research,
            eligible=can_retry(state, settings),
            demoted=len(demotions),
        )
    proposed = {b.source for b in draft.briefs}
    checker_applied(
        demotions=demotions,
        facts_filled=sum(len(b.facts) for b in analysis.briefs),
        briefs_added=sum(b.source not in proposed for b in analysis.briefs),
        watches_demoted=len(demotions),
        export_inserted=True,
        needs_more_research_forced_false=(
            draft.needs_more_research and not analysis.needs_more_research
        ),
    )
    return {"analysis": analysis}
