from fakes import FakeChatModel, reply
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool

from hermes.config import Settings
from hermes.graph.builder import build_graph
from hermes.graph.routing import CRYPTO, EQUITY
from hermes.mcp_runtime import READ_TOOLS, WRITE_TOOLS

GOAL = "SENTINEL-42 quote Orbit assets, watch, save note and place an order"
CONFIG: RunnableConfig = {"configurable": {"thread_id": "test"}}
WATCH = {"id": "list", "objective": "existing", "tool_names": ["watchlist_list"]}
BTC = {"id": "btc", "asset": "bitcoin", "objective": "research", "tool_names": list(CRYPTO)}
ETH = BTC | {"id": "eth", "asset": "ethereum"}
STOCK = {"id": "nv", "asset": "NVDA", "objective": "research", "tool_names": list(EQUITY)}
QUOTE = ("crypto_quote", {"coin_id": "bitcoin"})
PROFILE = ("crypto_profile", {"coin_id": "bitcoin"})
COIN = {"coin_id": "bitcoin", "symbol": "btc", "name": "Bitcoin"}
PROSE = {
    "source": "coingecko:bitcoin",
    "what_it_is": "Digital asset.",
    "disposition": "watch",
    "flip_if": "Volume drops.",
    "confidence": "medium",
    "confidence_basis": "Quote and profile.",
    "thesis": "Up 77%",
    "risks": ["Volatility"],
    "entry_criteria": "Stable demand",
}
NOTE = {"title": "Research", "body_markdown": "My note", "tags": ["test"]}
EMPTY = {"items": [], "has_more": False}
FAILED = {"ok": False, "error": {"code": "rate_limited"}}
ISSUER = {"id": "issuer", "objective": "Verify listing", "tool_names": ["search_web"]}
RESEARCH = "research spacex stock."
UPSTREAM = {"ok": False, "error": {"code": "upstream", "message": "secret"}}
UNSUPPORTED = "SpaceX is privately held and has no publicly traded stock."
TESLA_GOAL = "research tesla. risks and catalysts."
TESLA_MATCHES = [
    dict(symbol="TSLA", name="Tesla, Inc.", exchange="NMS"),
    dict(symbol="TSLA.TO", name="Tesla, Inc.", exchange="TOR", short_name="TESLA CDR (CAD HEDGED)"),
]
TESLA_STEP = {
    "id": "tesla-research",
    "objective": "research risks and catalysts",
    "tool_names": ["equity_search"],
}
TESLA_PROSE = {
    "source": "yahoo:TSLA",
    "what_it_is": "unknown",
    "disposition": "pass",
    "flip_if": "Unknown.",
    "confidence": "low",
    "confidence_basis": "Quote, profile and snapshot.",
    "thesis": None,
    "risks": [],
    "entry_criteria": None,
}
TESLA_GUESSED_STEPS = (
    {"id": "es1", "objective": "search equity for tesla", "tool_names": ["equity_search"]},
    {
        "id": "ep1",
        "asset": "TSLA",
        "objective": "profile tesla equity",
        "tool_names": ["equity_profile", "equity_quote", "equity_snapshot"],
    },
    {"id": "esnap1", "objective": "snapshot tesla equity", "tool_names": ["equity_snapshot"]},
    {"id": "sw1", "objective": "web search risks catalysts tesla", "tool_names": ["search_web"]},
)


def plan(*steps, **flags):
    flags.setdefault(
        "intent",
        "research"
        if flags.get("topics")
        else "price"
        if any(s.get("asset") for s in steps)
        else "discovery",
    )
    return reply(in_scope=True, steps=[WATCH, *steps], **flags)


def draft(*briefs, **extras):
    return reply(summary="Inference: 123", briefs=briefs, **extras)


class Reads:
    def __init__(self, **responses):
        self.calls = []
        self.responses = {"watchlist_list": [EMPTY]} | responses

    def tool(self, name: str) -> StructuredTool:
        async def invoke(**kwargs) -> dict:
            self.calls.append((name, kwargs))
            data = self.responses[name].pop(0)
            if isinstance(data, Exception):
                raise data
            return data if "ok" in data else {"ok": True, "data": data}

        return StructuredTool.from_function(
            coroutine=invoke,
            name=name,
            description=name,
            args_schema={"type": "object", "properties": {}},
        )

    async def run(self, settings: Settings, model: FakeChatModel) -> dict:
        graph = build_graph(
            [self.tool(n) for n in READ_TOOLS | WRITE_TOOLS], model=model, settings=settings
        )
        return await graph.ainvoke({"goal": GOAL}, CONFIG)


def tesla_reads(*, listing: dict | None, news: bool = True) -> Reads:
    from fakes import synthetic_news

    searches: list[dict] = [listing] if listing else [{"results": []}, {"results": []}]
    if news:
        searches.append(synthetic_news())
    return Reads(
        equity_search=[dict(matches=TESLA_MATCHES)],
        equity_quote=[dict(symbol="TSLA", price=393.52, currency="USD")],
        equity_profile=[dict(symbol="TSLA", summary="Electric vehicles and energy storage.")],
        equity_snapshot=[
            dict(symbol="TSLA", short_name="Tesla, Inc.", market_cap=1_000_000, currency="USD")
        ],
        search_web=searches,
    )
