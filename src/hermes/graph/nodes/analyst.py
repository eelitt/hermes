import json
import re
from datetime import UTC, datetime, timedelta
from textwrap import shorten
from typing import Any
from urllib.parse import urlsplit

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError

from hermes.config import Settings
from hermes.domain.models import NoteSave, WatchAdd
from hermes.graph import prompts
from hermes.graph.nodes import quality
from hermes.graph.nodes.evidence import identities, membership
from hermes.graph.nodes.planner import export_action
from hermes.graph.routing import CRYPTO, EQUITY, MAX_TURNS, attempts, can_retry, keys
from hermes.graph.state import (
    CRYPTO_FIELDS,
    EQUITY_FIELDS,
    Analysis,
    Article,
    AssetBrief,
    BriefProse,
    Draft,
    DraftWithNote,
    Finding,
    ProposedAction,
    ResearchNote,
    SnapshotFact,
    State,
    WatchCandidate,
)
from hermes.llm import structured, validation_code
from hermes.tracing import benchmark_decision, checker_applied


def _article(note: ResearchNote) -> Article | None:
    try:
        url = urlsplit(note.source)
        host = url.hostname
    except ValueError:
        return None
    if not host or url.scheme not in {"https", "http"} or url.username is not None:
        return None
    published = None
    recent = False
    if raw := note.metadata.get("published_at"):
        try:
            stamp = datetime.fromisoformat(raw)
            if stamp.tzinfo and stamp <= note.retrieved_at:
                published = stamp.astimezone(UTC).isoformat()
                recent = note.retrieved_at - stamp <= timedelta(days=30)
        except (ValueError, TypeError, OverflowError):
            pass
    return Article(
        title=(note.metadata.get("title") or host)[:250],
        url=note.source,
        publisher=host,
        category=quality.category(host, note.source, note.metadata.get("title") or ""),
        published_at=published,
        retrieved_at=note.retrieved_at,
        recent=recent,
    )


def _evidence(notes: list[ResearchNote]) -> tuple[list[dict], dict[str, Article]]:
    evidence = []
    articles: dict[str, Article] = {}
    # Give each query one excerpt before filling remaining slots by source quality.
    groups: dict[tuple, list[ResearchNote]] = {}
    ordinary = []
    for n in notes:
        if n.tool == "search_web" and n.kind == "fact" and not n.source.startswith("attempt:"):
            groups.setdefault((n.step_id, n.requested_asset), []).append(n)
        else:
            ordinary.append(n)

    def rank(note: ResearchNote) -> int:
        article = _article(note)
        if not article:
            return 5
        return {"Official": 0, "Reporting": 1, "Unclassified": 2, "Commentary": 3}[article.category]

    for group in groups.values():
        group.sort(key=rank)
    first = [group[0] for group in groups.values()]
    extra = sorted([n for group in groups.values() for n in group[1:]], key=rank)
    snippets = news = 0
    for note in [*ordinary, *first, *extra]:
        if note.source.startswith("attempt:"):
            continue
        item = note.model_dump(mode="json", exclude={"metadata", "retrieved_at"})
        if note.tool == "search_web" and note.kind == "fact":
            if snippets >= 8 or (note.metadata.get("news") and news >= 5):
                continue
            article = _article(note)
            if not article:
                continue
            snippets += 1
            news += int(bool(note.metadata.get("news")))
            item["article"] = article.model_dump(mode="json")
            if article.recent or note.source not in articles:
                articles[note.source] = article
        evidence.append(item)
    return evidence, articles


def _summary(draft: Draft) -> None:
    if re.search(
        r"\b(?:watchlist intent|save intent|no (?:explicit )?watchlist|auto.approv\w*|"
        r"passed (?:as|because|due to|for lack)|disposition[: ]+(?:pass|watch)|"
        r"(?:missing|no) (?:explicit )?save request|awaiting approval|export_markdown)\b",
        draft.summary,
        re.I,
    ):
        raise ValueError("Summarize research only. Remove workflow and save decisions.")


def _findings(
    state: State, draft: Draft, briefs: list[AssetBrief]
) -> tuple[list[Finding], list[Article], list[str]]:
    plan = state["plan"]
    assert plan
    notes = state["notes"]
    evidence, articles = _evidence(notes)
    today = max((n.retrieved_at for n in notes), default=datetime.now(UTC)).date()
    subjects = {b.source: b.symbol for b in briefs}
    for step in plan.steps:
        if step.asset:
            source = ("yahoo:" if "equity_quote" in step.tool_names else "coingecko:") + step.asset
            subjects.setdefault(source, step.asset)
    if not subjects and plan.news_query:
        subjects[plan.news_query] = plan.news_query
    profiles = {
        n.source
        for n in notes
        if n.metadata.get("field") in ("description", "summary") and n.claim.strip()
    }
    valid = {b.source for b in briefs} | articles.keys()
    issues = []
    findings = []
    headlines = set()
    urls = set()
    for item in draft.findings:
        if not item.text.strip() or not set(item.sources) <= valid:
            issues.append("A finding was omitted because its source could not be verified.")
            continue
        item = item.model_copy(deep=True)
        item.sources = list(dict.fromkeys(item.sources))
        if item.asset not in subjects:
            matches = [
                src
                for src, label in subjects.items()
                if src in item.sources or item.asset in (label, src.partition(":")[2])
            ]
            item.asset = (
                matches[0]
                if len(matches) == 1
                else next(iter(subjects))
                if len(subjects) == 1
                else None
            )
        if (
            item.asset
            and any(ref in subjects and ref != item.asset for ref in item.sources)
            and item.topic != "comparison"
        ):
            issues.append("A finding cited a different asset and was omitted.")
            continue
        if item.topic in {"context", "bull", "bear"} and subjects and not item.asset:
            continue
        if item.topic == "context" and not any(
            ref in articles or ref in profiles for ref in item.sources
        ):
            continue
        if item.topic in {"bull", "bear"}:
            if not (item.impact or "").strip() or not (item.signal or "").strip():
                continue
            item.basis = "interpretation"
        if item.topic == "event":
            if not quality.dated_event(item, evidence, today):
                issues.append(
                    "An event was omitted because its upcoming date could not be confirmed."
                )
                continue
            item.basis = "speculation" if item.timing == "estimated" else "reported"
        item.warning = quality.warning(item, articles)
        if item.topic == "news":
            item.basis = "reported"
            article = articles.get(item.sources[0])
            if not article or not article.recent or len(item.sources) != 1:
                continue
            title = " ".join(article.title.casefold().split())
            if title in headlines or article.url in urls:
                continue
            headlines.add(title)
            urls.add(article.url)
        findings.append(item)
    if "context" in plan.topics:
        for subject, label in subjects.items():
            covered = {f.topic for f in findings if f.asset == subject}
            if "context" not in covered:
                brief = next((b for b in briefs if b.source == subject), None)
                if brief and brief.what_it_is.strip() and brief.what_it_is != "unknown":
                    findings.append(
                        Finding(
                            topic="context",
                            asset=subject,
                            basis="reported",
                            text=brief.what_it_is,
                            sources=[subject],
                        )
                    )
                else:
                    issues.append(f"No sourced introduction was available for {label}.")
            missing = [side for side in ("bull", "bear") if side not in covered]
            if missing:
                issues.append(f"{label} lacks a supported {' and '.join(missing)} case.")
    used = {ref for item in findings for ref in item.sources}
    sources = [a for url, a in articles.items() if url in used]
    sources.sort(key=lambda a: a.published_at or "", reverse=True)
    findings.sort(
        key=lambda f: articles[f.sources[0]].published_at or "" if f.topic == "news" else "",
        reverse=True,
    )
    findings.sort(key=lambda f: f.event_date or "" if f.topic == "event" else "")
    labels = {
        "context": "what the company or project does",
        "catalyst": "potential catalysts",
        "risk": "key risks",
        "valuation": "valuation",
        "monitor": "monitoring points",
        "comparison": "the requested comparison",
    }
    for topic in plan.topics:
        if topic == "context" and subjects:
            continue
        if not any(f.topic == topic for f in findings):
            if topic == "news":
                issues.append("No relevant dated news could be verified for the past 30 days.")
            else:
                issues.append(f"Available evidence was insufficient to assess {labels[topic]}.")
    if plan.verify_identity and (not briefs or any(not b.identity_checked for b in briefs)):
        issues.insert(0, "The requested identity could not be cross-checked against web sources.")
    if plan.exclusions:
        issues.append(
            "Parts of the request fell outside supported public equity and crypto research."
        )
    if draft.identity_conflicts or any(n.code == "identity_conflict" for n in notes):
        issues.insert(
            0, "The ticker and issuer could not be matched. Verify the asset before relying on it."
        )
    latest = attempts(notes)
    for (_, tool, asset), code in latest.items():
        if code != "ok" and tool == "search_web":
            issues.append("Some web sources could not be checked. Recent events may be missing.")
        if code != "ok" and tool == "equity_snapshot":
            issues.append(f"{asset} market data was incomplete. Valuation metrics may be missing.")
    for brief in briefs:
        crypto = brief.asset_type == "crypto"
        if not quality.priced(
            [n for n in notes if n.source == brief.source],
            "crypto_quote" if crypto else "equity_quote",
            "price_usd" if crypto else "price",
        ):
            issues.append(f"{brief.symbol} has no verified price for this research.")
        if brief.what_it_is == "unknown" and not any(
            f.asset == brief.source and f.topic == "context" for f in findings
        ):
            issues.append(f"Profile information for {brief.symbol} was unavailable.")
    if any(
        n.code == "not_called"
        and n.tool in EQUITY + CRYPTO
        and (n.step_id, n.tool, n.requested_asset) not in latest
        for n in notes
    ):
        issues.append("Some planned market checks were not completed.")
    if not briefs:
        issues.insert(0, "No market snapshot could be confirmed.")
    if plan.save_requested and not any(b.disposition == "watch" for b in briefs):
        issues.append("No eligible watchlist save could be prepared from this evidence.")
    if plan.note_requested and (not isinstance(draft, DraftWithNote) or not draft.note):
        issues.append("The requested note could not be prepared.")
    if draft.gaps and not issues:
        issues.append("Some requested evidence could not be confirmed.")
    return findings, sources, list(dict.fromkeys(issues))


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
    articles = _evidence(notes)[1] if plan.verify_identity else {}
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
        conflict = source in draft.identity_conflicts or any(
            n.requested_asset == identifier and n.code == "identity_conflict" for n in notes
        )
        unverified = plan.verify_identity and not quality.listing(
            notes, symbol, identity.get("name", ""), articles
        )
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
                identity_checked=complete and not conflict and not unverified,
                symbol=symbol,
                name=identity.get("name", "unknown"),
                facts=facts,
                already_watched=bool(row) if covered else None,
                prior_risks=row.metadata.get("risks", []) if row else [],
                prior_criteria=row.metadata.get("criteria") if row else None,
                prior_flip=row.metadata.get("flip") if row else None,
                prior_thesis=row.claim.removeprefix("thesis=") if row else None,
            )
            for b in choices
        ]
        selected = options[0]
        for option in options:
            if option.disposition != "watch":
                continue
            if unverified or conflict:
                demotions[source] = "identity_conflict"
                break
            if not plan.save_requested:
                demotions[source] = "missing_save_intent"
                break
            if not complete:
                demotions[source] = "missing_identity"
                break
            if not quality.priced(evidence, tools[0], "price_usd" if crypto else "price"):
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
        profile = next(
            (
                n.claim.strip()
                for n in evidence
                if n.metadata["field"] == ("description" if crypto else "summary")
                and n.claim.strip()
            ),
            None,
        )
        if not profile:
            selected.what_it_is = "unknown"
        elif selected.what_it_is.strip().casefold() in {"", "unknown", "unknown."}:
            selected.what_it_is = shorten(profile, width=300, placeholder="...")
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
    findings, articles, limitations = _findings(state, draft, briefs)
    missing_topic = any(not any(f.topic == t for f in findings) for t in plan.topics)
    analysis = Analysis(
        findings=findings,
        articles=articles,
        limitations=limitations,
        summary=draft.summary,
        briefs=briefs,
        candidates=candidates,
        gaps=list(dict.fromkeys(gaps)),
        needs_more_research=(draft.needs_more_research or missing_topic)
        and can_retry(state, settings),
        actions=actions,
    )
    return analysis, demotions


async def analyst(state: State, model: Any, settings: Settings, run_id: str) -> dict:
    plan = state["plan"]
    assert plan
    context = {"plan": plan.model_dump(), "evidence": _evidence(state["notes"])[0]}
    context["research_date"] = datetime.now(UTC).date().isoformat()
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
            _summary,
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
