import json
from datetime import UTC, datetime

from hermes.graph.routing import ASSET_TOOLS, CRYPTO, EQUITY, Key
from hermes.graph.state import ResearchNote


def gap(key: Key, code: str) -> ResearchNote:
    step, tool, asset = key
    return ResearchNote(
        step_id=step,
        tool=tool,
        requested_asset=asset,
        code=code,
        kind="gap",
        source="researcher",
        claim=f"tool={tool} code={code}",
        retrieved_at=datetime.now(UTC),
    )


def _receipt(tool: str, code: str, data: dict, args: dict) -> str:
    result: dict = {"tool": tool, "code": code}
    entries = []
    if tool in ("crypto_search", "equity_search"):
        entries = data.get("matches", [])
        result["query"] = str(args.get("query", ""))[:60]
        result["match_count"] = len(entries)
    elif tool == "search_web":
        entries = [{k: row.get(k) for k in ("title", "url")} for row in data.get("results", [])]
    elif tool in ASSET_TOOLS and code == "ok":
        result["id"] = data.get("coin_id" if tool in CRYPTO else "symbol")
        entries = [key for key, value in data.items() if value is not None]
    compact = json.dumps(result, ensure_ascii=False)
    for i in range(len(entries)):
        candidate = json.dumps({**result, "items": entries[: i + 1]}, ensure_ascii=False)
        if len(candidate) > 500:
            break
        compact = candidate
    return compact


def project(key: Key, args: dict, envelope: dict) -> list[ResearchNote]:
    step, tool, asset = key
    data = envelope.get("data") or {}
    code = "ok" if envelope.get("ok") else (envelope.get("error") or {}).get("code") or "upstream"
    if code == "ok" and asset and tool in EQUITY and str(data.get("symbol")).upper() != asset:
        code = "identity_conflict"
    if code == "ok" and asset and tool in CRYPTO and data.get("coin_id") != asset:
        code = "identity_conflict"
    if (
        code == "ok"
        and tool == "search_web"
        and not any((row.get("snippet") or "").strip() for row in data.get("results", []))
    ):
        code = "empty_results"
    if code == "ok" and data.get("matches") == []:
        code = "empty_results"
    marker = gap(key, code)
    marker.metadata = {
        "step_id": step,
        "tool": tool,
        "requested_asset": asset,
        "code": code,
        "receipt": _receipt(tool, code, data, args),
    }
    if code != "ok":
        return [marker]
    marker.kind = "fact"
    marker.source = f"attempt:{tool}"
    notes = [marker]

    def fact(source: str, claim: str, **metadata) -> None:
        notes.append(
            ResearchNote(
                step_id=step,
                tool=tool,
                requested_asset=asset,
                code=code,
                source=source,
                claim=claim,
                retrieved_at=marker.retrieved_at,
                kind="fact",
                metadata=metadata,
            )
        )

    if tool in ASSET_TOOLS:
        source = f"coingecko:{data['coin_id']}" if tool in CRYPTO else f"yahoo:{data['symbol']}"
        identity = {k: data.get(k) for k in ("coin_id", "symbol", "name", "short_name", "as_of")}
        for field, value in data.items():
            if value is None or field == "as_of":
                continue
            if field == "categories":
                value = ", ".join(value)
            encoded = json.dumps(value)
            if field in ("description", "summary"):
                claim = value[:1200]
            else:
                claim = f"{field}={encoded}"
                if identity["as_of"]:
                    claim += f" as_of={identity['as_of']}"
            fact(source, claim, field=field, value=encoded, **identity)
    elif tool == "watchlist_list":
        for row in data["items"]:
            source = f"watchlist:{row['asset_type']}:{row['symbol'].upper()}"
            fact(
                source,
                f"thesis={row['thesis']}",
                coin_id=row.get("coin_id"),
                risks=row.get("risks", []),
                criteria=row.get("entry_criteria"),
                flip=row.get("flip_if"),
            )
        fact(
            "watchlist:list", "Watchlist coverage", keys=args.get("keys"), has_more=data["has_more"]
        )
    elif tool == "equity_search":
        for row in data["matches"]:
            fact(
                f"equity_search:{row['symbol']}",
                f"{row['name']} ({row['symbol']}, {row['exchange']})",
                **row,
            )
    elif tool == "crypto_search":
        for row in data["matches"]:
            fact(
                f"crypto_search:{row['coin_id']}",
                f"coin_id={row['coin_id']} symbol={row.get('symbol')} name={row.get('name')}",
                **row,
            )
    elif tool == "search_web":
        for row in data["results"]:
            fact(
                row["url"],
                row["snippet"][:500],
                title=row.get("title"),
                published_at=row.get("published_at"),
                news=bool(args.get("news")),
            )
    else:
        fact(tool, str(data.get("text", ""))[:1200])
    return notes


def membership(
    notes: list[ResearchNote], kind: str, symbol: str
) -> tuple[bool, ResearchNote | None]:
    target = f"watchlist:{kind}:{symbol.upper()}"
    covered = False
    for note in reversed(notes):
        if note.tool != "watchlist_list":
            continue
        if note.source == target:
            return True, note
        if note.source == "watchlist:list" and not note.metadata["has_more"]:
            keys = note.metadata["keys"]
            if keys is None or any(
                k["asset_type"] == kind and k["symbol"].upper() == symbol.upper() for k in keys
            ):
                covered = True
    return covered, None


def identities(notes: list[ResearchNote]) -> dict[str, dict]:
    sources = {}
    for n in notes:
        if n.tool not in ASSET_TOOLS or "field" not in n.metadata:
            continue
        item = sources.setdefault(
            n.source, {"asset_type": "crypto" if n.tool in CRYPTO else "equity"}
        )
        if symbol := n.metadata.get("symbol"):
            item["symbol"] = symbol.upper()
        if name := n.metadata.get("name") or n.metadata.get("short_name"):
            item["name"] = name
    return sources
