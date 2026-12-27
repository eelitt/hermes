import asyncio
import hashlib
import json
import re
from copy import deepcopy
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool, ToolException
from langchain_core.utils.function_calling import convert_to_openai_tool

from hermes.config import Settings
from hermes.graph import prompts
from hermes.graph.nodes.evidence import gap, identities, membership, project
from hermes.graph.nodes.quality import listing
from hermes.graph.routing import (
    CRYPTO,
    EQUITY,
    MAX_TURNS,
    Key,
    attempts,
    available,
    keys,
    outstanding,
    research_complete,
)
from hermes.graph.state import Plan, ResearchNote, State
from hermes.llm import record_usage
from hermes.mcp_runtime import UPSTREAM_READS
from hermes.tracing import llm_call, tool_call


def _schema(tool: BaseTool) -> dict:
    schema = deepcopy(convert_to_openai_tool(tool))
    params = schema["function"]["parameters"]
    params.setdefault("properties", {})["step_id"] = {
        "type": "string",
        "description": "Plan step for routing",
    }
    return schema


def _key(plan: Plan, name: str, args: dict, notes: list[ResearchNote]) -> Key:
    hint = args.pop("step_id", None)
    asset = None
    if name in CRYPTO:
        asset = args.get("coin_id")
    elif name in EQUITY:
        asset = str(args.get("symbol", "")).upper()
    candidates = [s for s in plan.steps if name in s.tool_names and (hint is None or s.id == hint)]
    matches = [s for s in candidates if (s.id, name, asset) in keys(s)]
    if (
        not matches
        and name in CRYPTO
        and asset
        and any(n.tool == "crypto_search" and n.metadata.get("coin_id") == asset for n in notes)
    ):
        matches = [s for s in candidates if s.asset is None]
        if len(matches) == 1:
            matches[0].asset = asset
    return (matches[0].id if len(matches) == 1 else "unplanned", name, asset)


async def _invoke(tool: BaseTool, args: dict, timeout: float) -> dict:
    try:
        async with asyncio.timeout(timeout):
            result = await tool.ainvoke(
                {"type": "tool_call", "name": tool.name, "id": "read", "args": args}
            )
        if isinstance(result, ToolMessage):
            if result.status == "error":
                return {"ok": False}
            if tool.name in UPSTREAM_READS:
                # Third-party MCP results do not use the owned servers' envelope.
                text = result.text
                if not text and isinstance(result.artifact, dict):
                    text = json.dumps(result.artifact.get("structured_content"))
                return {"ok": True, "data": {"text": text[:1200]}}
            if isinstance(result.artifact, dict) and "structured_content" in result.artifact:
                return result.artifact["structured_content"]
            if isinstance(result.content, str):
                return json.loads(result.content)
        return result if isinstance(result, dict) else {"ok": False}
    except TimeoutError:
        return {"ok": False, "error": {"code": "timeout"}}
    except (ToolException, ValueError, OSError, RuntimeError):
        return {"ok": False, "error": {"code": "upstream"}}


def _issuer(text: str) -> str:
    return " ".join(
        w
        for w in re.findall(r"\w+", text.casefold())
        if w not in {"inc", "corporation", "corp", "ltd", "plc", "company", "limited"}
    )


_US_EXCHANGES = {"NMS", "NYQ"}


def _search_rows(notes: list[ResearchNote]) -> list[dict]:
    return [
        n.metadata
        for n in notes
        if n.source.startswith("equity_search:") and n.metadata.get("exchange")
    ]


def _exact_match(query: str, row: dict) -> bool:
    if not row.get("exchange") or not _issuer(query):
        return False
    symbol, name = row["symbol"], row["name"]
    return query.upper() == symbol or _issuer(query) in {
        _issuer(name),
        _issuer(row.get("short_name") or ""),
    }


def _primary_row(query: str, notes: list[ResearchNote]) -> dict | None:
    rows = [row for row in _search_rows(notes) if _exact_match(query, row)]
    if not rows:
        return None
    if len({_issuer(row["name"]) for row in rows}) == 1:
        us = [row for row in rows if row.get("exchange") in _US_EXCHANGES]
        if len(us) == 1:
            return us[0]
    return rows[0] if len(rows) == 1 else None


def _lead_row(query: str, notes: list[ResearchNote]) -> dict | None:
    if lead := _primary_row(query, notes):
        return lead
    rows = _search_rows(notes)
    return rows[0] if len(rows) == 1 else None


def _candidate(query: str, notes: list[ResearchNote]) -> str | None:
    sources = {
        n.source
        for n in notes
        if n.tool == "search_web" and n.source.startswith(("https://", "http://"))
    }
    verified = set()
    for note in notes:
        if not note.source.startswith("equity_search:"):
            continue
        row = note.metadata
        symbol, name = row["symbol"], row["name"]
        if not row.get("exchange") or not _issuer(query):
            continue
        exact = _exact_match(query, row)
        if listing(notes, symbol, name, sources) and (
            exact or listing(notes, symbol, query, sources)
        ):
            verified.add(symbol)
    if verified:
        return next(iter(verified)) if len(verified) == 1 else None
    row = _primary_row(query, notes)
    return row["symbol"] if row else None


async def researcher(
    state: State, model: Any, reads: dict[str, BaseTool], settings: Settings
) -> dict:
    assert state["plan"] is not None
    plan = state["plan"].model_copy(deep=True)
    previous = state.get("notes", [])
    notes = previous.copy()
    used, turns = state["reads_used"], state["research_turns_used"]
    limit = settings.max_tool_calls
    provisional: list[ResearchNote] = []
    deep = bool(state.get("deep") and plan.news_query and "search_web" in reads)
    news: Key = ("recent-news", "search_web", None)
    primary: Key = ("primary", "search_web", None)
    events: Key = ("events", "search_web", None)
    previous_attempts = attempts(previous)
    topics: list[Key] = [news] if previous_attempts.get(news) != "ok" else []
    if deep:
        topics.extend(k for k in (primary, events) if k not in previous_attempts)
    successful = {
        n.metadata["request_id"] for n in notes if n.code == "ok" and "request_id" in n.metadata
    }

    def reserved_reads() -> int:
        seen = attempts(notes)
        market = {
            key for key in outstanding(plan, notes) if key[1] in EQUITY + CRYPTO and key not in seen
        }
        return len(market) + len(topics) * (2 if deep else 1)

    async def dispatch(
        key: Key,
        args: dict,
        model_id: str | None = None,
        *,
        ceiling: int | None = None,
        probe: bool = False,
        alternative: str | None = None,
    ) -> None:
        if key[1] not in reads:
            return
        news = bool(args.get("news"))
        for provider in available(notes, key[1], settings, news):
            params = args
            if key[1] == "search_web" and (
                settings.tavily_api_key or provider.startswith("yahoo.")
            ):
                params = {**args, "provider": provider.split(".")[0]}
                if alternative and not provider.startswith("ddgs."):
                    params["query"] = alternative
            if used >= (limit if ceiling is None else ceiling) or await attempt(
                key, params, provider, model_id, probe
            ):
                break
            if key[0] == "unplanned":
                break
            if (
                key[1] == "search_web"
                and ceiling is None
                and plan.news_query
                and not news
                and used >= limit - reserved_reads()
            ):
                break

    async def attempt(
        key: Key, args: dict, provider: str, model_id: str | None, probe: bool
    ) -> bool:
        nonlocal used
        # Search terms and exact membership keys matter even when the plan key is identical.
        normalized = args
        if key[1] in EQUITY:
            normalized = {**args, "symbol": key[2]}
        elif key[1] == "watchlist_list":
            normalized = {"limit": 20, "keys": None, **args}
        if probe:
            normalized = {**normalized, "provisional": True}
        request = json.dumps([key, normalized], sort_keys=True)
        request_id = hashlib.sha256(request.encode()).hexdigest()
        if request_id in successful:
            return True
        used += 1
        with tool_call(
            key[1], step_id=key[0], model_id=model_id, research_round=state["research_rounds"] + 1
        ) as call:
            result = await _invoke(reads[key[1]], args, settings.tool_timeout_seconds)
            projected = project(key, args, result)
            ok = projected[0].code == "ok"
            code = None if ok else projected[0].code
            projected[0].metadata["provider"] = provider
            payload = result["data"] if ok else {"code": code}
            if ok and probe:
                # The trace can surface numeric fields before the issuer is confirmed.
                payload = {
                    "provisional_symbol": key[2],
                    "short_name": (payload.get("short_name") or "")[:200],
                }
                provisional.extend(projected)
                projected = projected[:1]
                projected[0].metadata["provisional"] = True
                projected[0].metadata["receipt"] = json.dumps(payload, ensure_ascii=False)
            call.update(
                ok=ok,
                provider=provider,
                error_code=code,
                payload=payload,
            )
        if projected[0].code == "ok":
            successful.add(request_id)
            projected[0].metadata["request_id"] = request_id
        notes.extend(projected)
        return ok

    watch_step = next(
        (s.id for s in plan.steps if "watchlist_list" in s.tool_names),
        plan.steps[0].id if plan.steps else "watchlist",
    )
    watch = (watch_step, "watchlist_list", None)
    if used < limit and not any(
        n.source.startswith("watchlist:") or "tool=watchlist_list " in n.claim for n in notes
    ):
        await dispatch(watch, {})

    company = plan.company_query
    investigation_limit = limit
    if company:
        discovery = next(s for s in plan.steps if "equity_search" in s.tool_names)
        targets = [s for s in plan.steps if set(EQUITY).intersection(s.tool_names)]
        target = targets[0] if targets else discovery
        web = next(s for s in plan.steps if "search_web" in s.tool_names)
        search_key = (discovery.id, "equity_search", None)
        web_key = (web.id, "search_web", None)
        if attempts(notes).get(search_key) != "ok":
            await dispatch(search_key, {"query": company})
        lead = _lead_row(company, notes)
        term = f"{company} official stock listing"
        if lead:
            exchange = {"NMS": "Nasdaq", "NYQ": "NYSE"}.get(lead["exchange"], lead["exchange"])
            term = f"{company} {lead['symbol']} {exchange}"
        if attempts(notes).get(web_key) != "ok":
            await dispatch(web_key, {"query": term}, alternative=f"{company} stock ticker")
        if lead and not _candidate(company, notes) and used < limit - 2:
            await dispatch(
                (target.id, "equity_snapshot", lead["symbol"]),
                {"symbol": lead["symbol"]},
                probe=True,
            )
        # Keep quote, profile and snapshot available once a candidate is known.
        if _candidate(company, notes):
            investigation_limit = used
        else:
            # Preserve background and news even if the model requests a large batch.
            investigation_limit = min(used + 2, limit - 2)
    elif deep:
        backgrounds = {s.asset for s in plan.steps if s.asset} or {None}
        remaining = sum(
            ("background", "search_web", a) not in previous_attempts for a in backgrounds
        )
        investigation_limit = max(used, limit - 2 * (len(topics) + remaining))

    async def fetch_named() -> None:
        reserve = 1 if plan.news_query else 0
        for step in plan.steps:
            if plan.company_query and any(name in EQUITY for name in step.tool_names):
                continue
            for key in keys(step):
                if key[2] and key not in attempts(notes) and used < limit - reserve:
                    field = "symbol" if key[1] in EQUITY else "coin_id"
                    await dispatch(key, {field: key[2]})

    # Named assets get quote, profile and snapshot before optional model turns.
    if not company:
        await fetch_named()

    tools = [reads["search_web"]] if company else reads.values()
    bound = model.bind_tools([_schema(tool) for tool in tools])
    while used < investigation_limit and turns < MAX_TURNS:
        if (
            used == limit - 1
            and plan.news_query
            and not any(n.step_id == "recent-news" for n in notes)
        ):
            break
        pending = outstanding(plan, notes)
        if company:
            if _candidate(company, notes) or not available(notes, "search_web", settings):
                break
        elif research_complete(plan, notes) or (
            pending and not any(available(notes, name, settings) for _, name, _ in pending)
        ):
            break
        context = {
            "plan": plan.model_dump(),
            "outstanding": outstanding(plan, notes),
            "receipts": [n.metadata["receipt"] for n in notes if "receipt" in n.metadata],
            "reads_left": investigation_limit - used,
            "turns_left": MAX_TURNS - turns,
        }
        turns += 1
        try:
            with llm_call() as call_info:
                async with asyncio.timeout(settings.model_timeout_seconds):
                    response = await bound.ainvoke(
                        [
                            SystemMessage(content=prompts.researcher(settings)),
                            HumanMessage(content=state["goal"]),
                            HumanMessage(content=json.dumps(context)),
                        ]
                    )
                record_usage(call_info, response)
        except TimeoutError:
            notes.append(gap(("researcher", "model", None), "timeout"))
            continue
        if not response.tool_calls:
            break
        before = used
        batch_requests = set()
        for call in response.tool_calls:
            if used >= investigation_limit:
                break
            name, args = call["name"], dict(call["args"])
            if company:
                term = args.get("query")
                if name != "search_web" or not isinstance(term, str) or not term.strip():
                    continue
                if term.casefold().strip() in batch_requests:
                    continue
                batch_requests.add(term.casefold().strip())
                await dispatch(
                    web_key, {"query": term}, call_info.get("span_id"), ceiling=investigation_limit
                )
                if _candidate(company, notes):
                    break
                continue
            if name not in reads:
                notes.append(gap(("unplanned", name, None), "disallowed"))
                continue
            if name in CRYPTO + EQUITY:
                field = "coin_id" if name in CRYPTO else "symbol"
                if not isinstance(args.get(field), str) or not args[field]:
                    notes.append(gap(("unplanned", name, None), "invalid_input"))
                    continue
            if name == "search_web":
                args.pop("provider", None)
            key = _key(plan, name, args, notes)
            if name in EQUITY and key[0] == "unplanned":
                continue
            if name == "search_web" and plan.news_query:
                if used >= limit - reserved_reads():
                    continue
            if (
                plan.news_query
                and used == limit - 1
                and (key[0] == "unplanned" or key in attempts(notes))
                and not any(n.step_id == "recent-news" for n in notes)
            ):
                continue
            fingerprint = json.dumps([key, args], sort_keys=True)
            if fingerprint in batch_requests:
                continue
            batch_requests.add(fingerprint)
            await dispatch(
                key, args, call_info.get("span_id"), ceiling=investigation_limit if deep else None
            )
        if used == before:
            break

    if company:
        symbol = _candidate(company, notes)
        if symbol and all(s.asset in (None, symbol) for s in targets):
            target.asset = symbol
            target.tool_names = list(dict.fromkeys([*target.tool_names, *EQUITY]))
            for tool in EQUITY:
                if (
                    tool == "equity_snapshot"
                    and provisional
                    and provisional[0].requested_asset == symbol
                ):
                    provisional[0].metadata.pop("provisional")
                    notes.extend(provisional[1:])
                elif used < limit:
                    await dispatch((target.id, tool, symbol), {"symbol": symbol})
            plan.steps = [
                step
                for step in plan.steps
                if step is target
                or not (
                    step.asset in (None, symbol)
                    and step.tool_names
                    and set(step.tool_names) <= set(EQUITY)
                )
            ]
        else:
            notes.append(gap(("issuer", "equity_search", None), "unconfirmed"))

    await fetch_named()

    missing = []
    for item in identities(notes).values():
        if not item.get("symbol"):
            continue
        key_data = {"asset_type": item["asset_type"], "symbol": item["symbol"]}
        if key_data not in missing and not membership(notes, item["asset_type"], item["symbol"])[0]:
            missing.append(key_data)
    if missing and used < limit:
        await dispatch(watch, {"keys": missing})

    if plan.news_query and "search_web" in reads:
        subjects = [
            (step.asset, "crypto_profile" in step.tool_names) for step in plan.steps if step.asset
        ]
        if not subjects:
            subjects = [(None, any("crypto_profile" in s.tool_names for s in plan.steps))]
        searches: list[tuple[Key, str, str, str]] = []
        for asset, crypto in subjects:
            key: Key = ("background", "search_web", asset)
            if key in previous_attempts or any(
                n.requested_asset == asset
                and n.metadata.get("field") in ("description", "summary")
                and n.claim.strip()
                for n in notes
            ):
                continue
            focus = (
                "official project network token utility"
                if crypto
                else "company products services revenue business overview"
            )
            if company:
                focus = "business overview"
            query = asset if asset and len(subjects) > 1 else plan.news_query
            query = query[:420]
            alt = "whitepaper" if crypto else "business model"
            searches.append((key, f"{query} {focus}", f"{query} {alt}", f"{query} overview"))

        subject = plan.news_query[:420]
        crypto_only = all(crypto for _, crypto in subjects)
        aerospace = any(
            (n.metadata.get("field") in {"summary", "industry"} or n.step_id == "background")
            and re.search(r"\b(aerospace|rockets?|satellites?|spacecraft)\b", n.claim, re.I)
            for n in notes
        )
        if crypto_only:
            terms = {
                news: ("", "network news", "protocol announcements"),
                primary: ("official documentation", "whitepaper", "developer documentation"),
                events: ("upcoming upgrades", "network upgrade dates", "protocol release schedule"),
            }
        else:
            terms = {
                news: ("", "company news", "earnings news"),
                primary: ("investor relations", "regulatory filings", "annual report"),
                events: (
                    "upcoming events",
                    "launch schedule" if aerospace else "earnings date",
                    "earnings date" if aerospace else "investor calendar",
                ),
            }
        for key in topics:
            first, alternative, retry = terms[key]
            searches.append(
                (
                    key,
                    f"{subject} {first}".strip(),
                    f"{subject} {alternative}",
                    f"{subject} {retry}",
                )
            )

        for i, (key, term, alternative, _) in enumerate(searches):
            later = len(searches) - i - 1
            # With a small saved budget, give each later topic one chance before a fallback.
            ceiling = limit - later if deep else limit
            if not deep and key[0] == "background":
                ceiling = limit - len(topics)
            args = {"query": term, **({"news": True} if key == news else {})}
            await dispatch(key, args, ceiling=ceiling, alternative=alternative)
        if deep:
            seen = attempts(notes)
            empty = [
                (key, retry) for key, _, _, retry in searches if seen.get(key) == "empty_results"
            ]
            for i, (key, retry) in enumerate(empty):
                if used >= limit:
                    break
                args = {"query": retry, **({"news": True} if key == news else {})}
                later = len(empty) - i - 1
                await dispatch(key, args, ceiling=max(used + 1, limit - later))

    latest = attempts(notes)
    for step in plan.steps:
        planned = keys(step)
        absent = [key for key in planned if key not in latest]
        for key in absent:
            if not any(
                (n.step_id, n.tool, n.requested_asset) == key and n.code == "not_called"
                for n in notes
            ):
                notes.append(gap(key, "not_called"))
        done = (
            all(latest.get(k) == "ok" for k in planned)
            if planned
            else any(
                n.step_id == step.id and n.kind == "fact" and "receipt" not in n.metadata
                for n in notes
            )
        )
        step.status = (
            "done" if done else "failed" if any(k in latest for k in planned) else "skipped"
        )
        if (
            "equity_search" in step.tool_names
            and not step.asset
            and not _candidate(plan.company_query or "", notes)
        ):
            step.status = "failed"
    if used >= limit:
        notes.append(gap(("researcher", "reads", None), "budget_exhausted"))
    if turns >= MAX_TURNS:
        notes.append(gap(("researcher", "turns", None), "budget_exhausted"))
    return {
        "plan": plan,
        "notes": notes[len(previous) :],
        "research_rounds": state["research_rounds"] + 1,
        "reads_used": used,
        "research_turns_used": turns,
    }
