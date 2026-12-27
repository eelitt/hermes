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
    PlanStep,
    ProposedAction,
    ResearchNote,
    SnapshotFact,
    State,
    WatchCandidate,
)
from hermes.llm import structured, validation_code
from hermes.mcp_runtime import UPSTREAM_READS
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
            if not n.claim.strip():
                continue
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
            if not article or not note.claim.strip():
                continue
            snippets += 1
            news += int(bool(note.metadata.get("news")))
            item["article"] = article.model_dump(mode="json")
            if article.recent or note.source not in articles:
                articles[note.source] = article
        evidence.append(item)
    return evidence, articles


_WORKFLOW = re.compile(
    r"\b(?:watchlist intent|save intent|no (?:explicit )?watchlist|auto.approv\w*|"
    r"passed (?:as|because|due to|for lack)|disposition[: ]+(?:pass|watch)|"
    r"(?:missing|no) (?:explicit )?save request|awaiting approval|export_markdown)\b",
    re.I,
)


def _summary(draft: Draft) -> None:
    if _WORKFLOW.search(draft.summary):
        raise ValueError("Summarize research only. Remove workflow and save decisions.")


def _research_summary(text: str) -> str:
    kept = [
        part.strip()
        for part in re.split(r"(?<=[.!?])\s+", text.strip())
        if part.strip() and not _WORKFLOW.search(part)
    ]
    return " ".join(kept) or "See the sourced findings below."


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
        if not state.get("deep") and item.topic in {"bull", "bear", "event"}:
            continue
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
            if state.get("deep"):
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
    if draft.identity_conflicts or any(n.code == "identity_conflict" for n in notes):
        issues.insert(
            0, "The ticker and issuer could not be matched. Verify the asset before relying on it."
        )
    latest = attempts(notes)
    latest_web: dict[tuple[str, str | None], ResearchNote] = {}
    for note in notes:
        if note.tool == "search_web" and "receipt" in note.metadata:
            latest_web[note.step_id, note.requested_asset] = note
    for note in latest_web.values():
        if note.code == "ok":
            continue
        if note.step_id == "recent-news":
            issues.append("Recent news could not be checked. Recent events may be missing.")
        else:
            issues.append("The listing or background web search could not be checked.")
    for (_, tool, asset), code in latest.items():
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
        and not _market_done(notes, n.tool, n.requested_asset)
        for n in notes
    ):
        issues.append("Some planned market checks were not completed.")
    if not briefs:
        issues.insert(0, "No market snapshot could be confirmed.")
    return findings, sources, list(dict.fromkeys(issues))


def _market_done(notes: list[ResearchNote], tool: str, asset: str | None) -> bool:
    return any(
        n.tool == tool
        and n.code == "ok"
        and "receipt" in n.metadata
        and (asset is None or n.requested_asset == asset)
        for n in notes
    )


def _workflow_limits(
    state: State, draft: Draft, briefs: list[AssetBrief], issues: list[str]
) -> None:
    plan = state["plan"]
    assert plan
    if plan.exclusions:
        issues.append(
            "Parts of the request fell outside supported public equity and crypto research."
        )
    if plan.save_requested and not any(b.disposition == "watch" for b in briefs):
        issues.append("No eligible watchlist save could be prepared from this evidence.")
    if plan.note_requested and (not isinstance(draft, DraftWithNote) or not draft.note):
        issues.append("The requested note could not be prepared.")
    if draft.gaps and not issues:
        issues.append("Some requested evidence could not be confirmed.")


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


def _market(notes: list[ResearchNote]) -> bool:
    if quality.priced(notes, "equity_quote", "price") or quality.priced(
        notes, "crypto_quote", "price_usd"
    ):
        return True
    fields = {*CRYPTO_FIELDS, *EQUITY_FIELDS, "description", "summary"} - {
        "currency",
        "price",
        "price_usd",
    }
    return any(
        n.tool in CRYPTO + EQUITY
        and n.metadata.get("field") in fields
        and str(n.metadata.get("value", "")).strip() not in ("", '""', "null", "[]")
        for n in notes
    )


def _brief_snapshot(brief: AssetBrief) -> bool:
    return bool(brief.facts or (brief.what_it_is.strip() and brief.what_it_is != "unknown"))


def _snapshot(notes: list[ResearchNote], briefs: list[AssetBrief]) -> bool:
    return _market(notes) or any(_brief_snapshot(brief) for brief in briefs)


def _listing_sources(notes: list[ResearchNote]) -> set[str]:
    return {
        n.source
        for n in notes
        if n.tool == "search_web" and n.source.startswith(("https://", "http://"))
    }


def _step_source(step: PlanStep) -> str:
    crypto = "crypto_quote" in step.tool_names
    return ("coingecko:" if crypto else "yahoo:") + (step.asset or "")


def _failure(state: State) -> Analysis | None:
    plan, notes = state["plan"], state["notes"]
    assert plan
    if plan.intent == "discovery" and any(
        n.step_id != "unplanned"
        and n.kind == "fact"
        and n.claim.strip()
        and (
            n.source.startswith(("crypto_search:", "equity_search:"))
            or n.source in UPSTREAM_READS
            or (
                n.source.startswith("watchlist:")
                and n.source != "watchlist:list"
                and len(plan.steps) == 1
            )
        )
        for n in notes
    ):
        return None
    planned = [n for n in notes if n.step_id != "unplanned" or not plan.steps]
    if plan.company_query:
        planned = [
            n
            for n in planned
            if n.tool != "search_web"
            or plan.company_query.casefold()
            in f"{n.metadata.get('title', '')} {n.claim}".casefold()
        ]
    if _market(planned) or _evidence(planned)[1]:
        return None
    reasons = []
    if any(n.tool == "search_web" for n in notes):
        reasons.append("Web search unavailable or returned no usable sources")
    if plan.verify_identity:
        reasons.append("Stock listing unconfirmed")
    if any(n.code == "identity_conflict" for n in notes):
        reasons.append("The ticker or asset identifier did not match.")
    reasons.append("No usable market data")
    summary = (
        "Hermes could not verify the listing or retrieve sufficient company information "
        f"for {plan.company_query}."
        if plan.company_query
        else "Hermes could not retrieve enough sourced evidence to answer this request."
    )
    return Analysis(
        research_quality="insufficient_evidence",
        quality_reasons=reasons,
        summary=summary,
        limitations=reasons,
        briefs=[],
        candidates=[],
        actions=[],
        needs_more_research=False,
        gaps=[n.claim for n in notes if n.kind == "gap"],
    )


_PRIVATE = re.compile(
    r"\b(privately|private[- ](?:company|firm|ownership)|(?:is|remains|still) private|"
    r"unlisted|no publicly|not (?:a )?(?:public(?:ly)?|listed)|does not trade|"
    r"no (?:stock|listing|public (?:shares|stock)))\b",
    re.I,
)


def check(
    state: State, draft: Draft, settings: Settings, run_id: str
) -> tuple[Analysis, dict[str, str]]:
    plan = state["plan"]
    assert plan
    notes = state["notes"]
    if failure := _failure(state):
        return failure, {}
    unsupported = bool(_PRIVATE.search(draft.model_dump_json()))
    if unsupported:
        draft = draft.model_copy(deep=True)
        draft.summary = "Listing status requires independent confirmation."
        draft.findings = [f for f in draft.findings if not _PRIVATE.search(f.model_dump_json())]
        draft.briefs = [b for b in draft.briefs if not _PRIVATE.search(b.model_dump_json())]
        draft.gaps = []
        draft.export_title = "Hermes research"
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
    listing_sources = _listing_sources(notes) if plan.verify_identity else set()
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
            notes, symbol, identity.get("name", ""), listing_sources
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
            if conflict:
                demotions[source] = "identity_conflict"
                break
            if unverified:
                demotions[source] = "unverified_listing"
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
    snapshot = _snapshot(notes, briefs)
    identity_unresolved = bool(
        (plan.verify_identity and (not briefs or any(not b.identity_checked for b in briefs)))
        or draft.identity_conflicts
        or any(n.code == "identity_conflict" for n in notes)
    )
    if unsupported:
        limitations.append("An unsupported listing assertion was removed.")
    if (
        (plan.intent == "research" or plan.topics)
        and "valuation" in plan.topics
        and not any(
            n.metadata.get("field")
            in ("market_cap", "trailing_pe", "forward_pe", "trailing_eps", "forward_eps")
            for n in notes
        )
    ):
        limitations.append("No valuation metrics could be verified.")
    reasons = []
    expects_market = (
        plan.intent in {"price", "research"}
        or any(step.asset for step in plan.steps)
        or any(set(step.tool_names) & set(CRYPTO + EQUITY) for step in plan.steps)
    )
    if expects_market and not _market(notes):
        reasons.append("No usable market data")
        limitations.append("No usable market data")
    if expects_market:
        for step in plan.steps:
            if not step.asset:
                continue
            source = _step_source(step)
            asset_notes = [n for n in notes if n.requested_asset == step.asset]
            brief = next((b for b in briefs if b.source == source), None)
            if not _market(asset_notes) and not (brief and _brief_snapshot(brief)):
                reasons.append(f"No usable market data for {step.asset}.")
            elif plan.intent == "price" and not quality.priced(
                asset_notes,
                "crypto_quote" if "crypto_quote" in step.tool_names else "equity_quote",
                "price_usd" if "crypto_quote" in step.tool_names else "price",
            ):
                reasons.append(f"No verified price for {step.asset}.")
    if identity_unresolved and not snapshot:
        if plan.verify_identity and (not briefs or any(not b.identity_checked for b in briefs)):
            reasons.append("Stock listing unconfirmed")
        if draft.identity_conflicts or any(n.code == "identity_conflict" for n in notes):
            reasons.append(
                "The ticker and issuer could not be matched. Verify the asset before relying on it."
            )
    if plan.intent == "discovery" and not briefs:
        for note in notes:
            if (
                note.kind == "fact"
                and not note.source.startswith("attempt:")
                and note.source != "watchlist:list"
                and note.claim.strip()
                and note.tool != "search_web"
                and note.step_id != "unplanned"
                and (note.tool != "watchlist_list" or len(plan.steps) == 1)
            ):
                findings.append(
                    Finding(
                        topic="context",
                        text=note.claim[:700],
                        sources=[note.source],
                        basis="reported",
                    )
                )
    missing_topic = any(not any(f.topic == t for f in findings) for t in plan.topics)
    if (
        plan.intent == "discovery"
        and plan.save_requested
        and not snapshot
        and not any(
            b.identity_checked
            and quality.priced(
                [n for n in notes if n.source == b.source],
                "crypto_quote" if b.asset_type == "crypto" else "equity_quote",
                "price_usd" if b.asset_type == "crypto" else "price",
            )
            for b in briefs
        )
    ):
        reasons.append("No verified match with a usable quote.")
    limitations = list(dict.fromkeys(limitations))
    if reasons:
        actions = [export_action(run_id, 0, "Partial research")]
        candidates = []
        for brief in briefs:
            brief.disposition = "pass"
            brief.thesis = brief.entry_criteria = None
            brief.risks = []
        if not findings and not _market(notes):
            available = _evidence(notes)[1]
            for n in notes:
                if (
                    n.source in available
                    and n.claim.strip()
                    and (
                        not plan.company_query
                        or plan.company_query.casefold()
                        in f"{n.metadata.get('title', '')} {n.claim}".casefold()
                    )
                ):
                    articles.append(available.pop(n.source))
                    findings.append(
                        Finding(topic="context", text=n.claim, sources=[n.source], basis="reported")
                    )
    _workflow_limits(state, draft, briefs, limitations)
    analysis = Analysis(
        research_quality="partial" if reasons else "complete",
        quality_reasons=list(dict.fromkeys(reasons)),
        findings=findings,
        articles=articles,
        limitations=list(dict.fromkeys(limitations)),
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
    if failure := _failure(state):
        return {"analysis": failure, "error": "Insufficient evidence"}
    context = {"plan": plan.model_dump(), "evidence": _evidence(state["notes"])[0]}
    context["deep"] = bool(state.get("deep"))
    context["research_date"] = datetime.now(UTC).date().isoformat()
    context["remaining"] = {
        "rounds": settings.max_research_rounds - state["research_rounds"],
        "reads": settings.max_tool_calls - state["reads_used"],
        "turns": MAX_TURNS - state["research_turns_used"],
    }
    checks = 0

    def check_draft(draft: Draft) -> None:
        nonlocal checks
        checks += 1
        try:
            _summary(draft)
        except ValueError:
            if checks < 2:
                raise
            draft.summary = _research_summary(draft.summary)

    try:
        draft = await structured(
            model,
            DraftWithNote if plan.note_requested else Draft,
            [
                SystemMessage(content=prompts.analyst()),
                HumanMessage(content=state["goal"]),
                HumanMessage(content=json.dumps(context)),
            ],
            check_draft,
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
