import json
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from fastmcp import Client, FastMCP
from fastmcp.client.group import ClientGroup

from hermes.config import Settings, load_settings
from hermes.mcp_runtime import READ_TOOLS, WRITE_TOOLS
from hermes.servers import local, market

pytestmark = pytest.mark.asyncio


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HERMES_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("COINGECKO_API_KEY", raising=False)
    yield load_settings()
    assert not (tmp_path / "data").exists()


async def call(server: FastMCP, tool: str, **args) -> dict:
    result = await server.call_tool(tool, args)
    assert isinstance(result.structured_content, dict)
    return result.structured_content


async def test_owned_catalog(settings: Settings, tmp_path: Path) -> None:
    from langchain.mcp import MCPAdapter

    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"id": "bitcoin"}))
    servers = {
        "market": market.create_server(settings, transport),
        "local": local.create_server(tmp_path / "local"),
    }
    group = ClientGroup({name: Client(server) for name, server in servers.items()})
    async with MCPAdapter(group) as adapter:
        tools = await adapter.list_tools()
        discovered = {tool.name for tool in tools}
        reads = READ_TOOLS - {"watchlist_list"}
        assert READ_TOOLS.isdisjoint(WRITE_TOOLS)
        assert discovered == {f"market_{name}" for name in reads} | {
            f"local_{name}" for name in WRITE_TOOLS | {"watchlist_list"}
        }
        assert {name.partition("_")[2] for name in discovered} == READ_TOOLS | WRITE_TOOLS
        quote = next(tool for tool in tools if tool.name == "market_crypto_quote")
        message = await quote.ainvoke(
            {"type": "tool_call", "name": quote.name, "id": "test", "args": {"coin_id": "bitcoin"}}
        )
        assert message.artifact["structured_content"]["data"]["coin_id"] == "bitcoin"
        for server in servers.values():
            for tool in await server.list_tools():
                assert tool.annotations is not None
                assert tool.annotations.read_only_hint == (tool.name in READ_TOOLS)
                assert tool.annotations.destructive_hint == (tool.name in WRITE_TOOLS)


async def test_search_providers(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    ddgs = Mock()
    monkeypatch.setattr("ddgs.DDGS", ddgs)
    ddgs.return_value.text.return_value = [
        {"title": "Site", "href": "https://example.org", "body": "a" * 520}
    ] * 2
    http = Mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [{"title": "News", "url": "https://example.org", "content": "b" * 520}]
                * 9
            },
        )
    )
    server = market.create_server(settings, httpx.MockTransport(http))
    data = (await call(server, "search_web", query="bitcoin", max_results=0))["data"]
    assert data == {
        "provider": "ddgs",
        "results": [{"title": "Site", "url": "https://example.org", "snippet": "a" * 500}],
    }
    ddgs.return_value.text.assert_called_once_with("bitcoin", backend="duckduckgo", max_results=1)
    http.assert_not_called()

    settings.tavily_api_key = "test-only"
    data = (await call(server, "search_web", query="bitcoin", max_results=99))["data"]
    assert data["provider"] == "tavily"
    assert len(data["results"]) == 8 and data["results"][0]["snippet"] == "b" * 500
    request = http.call_args.args[0]
    assert request.method == "POST" and request.url.host == "api.tavily.com"
    assert request.headers["Authorization"] == "Bearer test-only"
    assert json.loads(request.content) == {"query": "bitcoin", "max_results": 8}
    http.return_value = httpx.Response(429)
    assert (await call(server, "search_web", query="q"))["error"]["code"] == "rate_limited"
    ddgs.assert_called_once()


async def test_coin_lookup_and_cache(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Mock(return_value=1)
    monkeypatch.setattr(market, "monotonic", clock)
    settings.coingecko_api_key = "demo"
    payload = {
        "id": "returned",
        "symbol": "btc",
        "market_data": {
            "current_price": {"usd": 123},
            "market_cap": {"usd": 456},
            "total_volume": {"usd": 789},
            "price_change_percentage_24h": 0,
            "price_change_percentage_30d": -3.5,
        },
        "description": {"en": "a" * 1300},
        "categories": ["Payments"],
        "links": {"homepage": ["", "https://example.org"]},
    }
    http = Mock(return_value=httpx.Response(200, json=payload))
    server = market.create_server(settings, httpx.MockTransport(http))
    quote = (await call(server, "crypto_quote", coin_id="requested"))["data"]
    assert datetime.fromisoformat(quote["as_of"]).tzinfo
    assert quote == {
        "coin_id": "returned",
        "name": None,
        "symbol": "btc",
        "price_usd": 123,
        "market_cap": 456,
        "volume_24h": 789,
        "change_24h_pct": 0,
        "change_30d_pct": -3.5,
        "as_of": quote["as_of"],
    }
    request = http.call_args.args[0]
    assert request.url.path == "/api/v3/coins/requested"
    assert request.headers["x-cg-demo-api-key"] == "demo"
    clock.return_value = 60
    profile = (await call(server, "crypto_profile", coin_id="requested"))["data"]
    assert profile == {
        "coin_id": "returned",
        "name": None,
        "symbol": "btc",
        "description": "a" * 1200,
        "categories": ["Payments"],
        "homepage": "https://example.org",
        "genesis_date": None,
    }
    assert (await call(server, "crypto_quote", coin_id="requested"))["data"] == quote
    http.assert_called_once()
    clock.return_value = 61
    http.return_value = httpx.Response(200, json={"id": "returned"})
    empty = (await call(server, "crypto_quote", coin_id="requested"))["data"]
    assert empty["price_usd"] is None and empty["symbol"] is None
    assert http.call_count == 2


async def test_coin_search_and_errors(settings: Settings) -> None:
    http = Mock(
        side_effect=[
            httpx.Response(429),
            httpx.Response(404),
            httpx.Response(502),
            httpx.ConnectError("offline"),
            httpx.Response(200, text="not JSON"),
            httpx.Response(200, json={"coins": [{"id": f"id-{i}"} for i in range(7)]}),
            httpx.Response(200, json={"symbol": "BTC"}),
        ]
    )
    server = market.create_server(settings, httpx.MockTransport(http))
    for code in ("rate_limited", "not_found", "upstream", "upstream", "upstream"):
        assert (await call(server, "crypto_search", query="AI"))["error"]["code"] == code
    matches = (await call(server, "crypto_search", query="AI"))["data"]["matches"]
    assert matches == [{"coin_id": f"id-{i}", "name": None, "symbol": None} for i in range(5)]
    request = http.call_args.args[0]
    assert request.url.params["query"] == "AI"
    assert "x-cg-demo-api-key" not in request.headers
    for name in ("crypto_quote", "crypto_profile"):
        assert (await call(server, name, coin_id="btc"))["error"]["code"] == "upstream"


async def test_equity_fields(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    ticker = Mock()
    monkeypatch.setattr("yfinance.Ticker", ticker)
    ticker.return_value.info = {
        "symbol": "abc",
        "currency": "USD",
        "currentPrice": 42,
        "sector": "Tech",
        "longBusinessSummary": "x" * 1300,
        "marketCap": 100,
        "averageVolume": 30,
        "volume": 22,
        "trailingPE": 12,
        "forwardPE": 8,
        "revenueGrowth": 0.2,
        "profitMargins": 0.1,
        "trailingEps": 3,
        "forwardEps": 4,
    }
    server = market.create_server(settings)
    quote = (await call(server, "equity_quote", symbol="brk-b"))["data"]
    ticker.assert_called_once_with("BRK-B")
    assert quote == {"symbol": "ABC", "price": 42, "currency": "USD", "as_of": quote["as_of"]}
    assert datetime.fromisoformat(quote["as_of"]).tzinfo
    profile = (await call(server, "equity_profile", symbol="brk-b"))["data"]
    assert profile == {"symbol": "ABC", "sector": "Tech", "industry": None, "summary": "x" * 1200}
    snapshot = (await call(server, "equity_snapshot", symbol="brk-b"))["data"]
    assert snapshot == {
        "symbol": "ABC",
        "short_name": None,
        "currency": "USD",
        "market_cap": 100,
        "average_volume": 30,
        "trailing_pe": 12,
        "forward_pe": 8,
        "revenue_growth": 0.2,
        "profit_margin": 0.1,
        "last_earnings_date": None,
        "trailing_eps": 3,
        "forward_eps": 4,
        "as_of": snapshot["as_of"],
    }
    ticker.return_value.info = {"symbol": "abc", "currentPrice": float("nan")}
    assert (await call(server, "equity_quote", symbol="abc"))["data"]["price"] is None
    ticker.return_value.info = {"currentPrice": 1}
    for name in ("equity_quote", "equity_profile", "equity_snapshot"):
        assert (await call(server, name, symbol="abc"))["error"]["code"] == "upstream"
    ticker.side_effect = RuntimeError("provider failed")
    assert (await call(server, "equity_quote", symbol="abc"))["error"]["code"] == "upstream"


async def test_invalid_requests_never_reach_providers(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = Mock(side_effect=AssertionError("unexpected provider call"))
    monkeypatch.setattr("yfinance.Ticker", provider)
    monkeypatch.setattr("ddgs.DDGS", provider)
    server = market.create_server(settings, httpx.MockTransport(provider))
    for name, args in [
        ("search_web", {"query": "x" * 501}),
        ("search_web", {"query": "x" + " " * 500}),
        ("crypto_search", {"query": " "}),
        ("crypto_quote", {"coin_id": "BTC"}),
        ("crypto_profile", {"coin_id": "../x"}),
        ("equity_quote", {"symbol": "1abc"}),
        ("equity_profile", {"symbol": "a/b"}),
        ("equity_snapshot", {"symbol": "a" * 11}),
    ]:
        assert (await call(server, name, **args))["error"]["code"] == "invalid_input"
    provider.assert_not_called()


async def test_news_dates_are_provider_supplied(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    ddgs = Mock()
    monkeypatch.setattr("ddgs.DDGS", ddgs)
    item = {"title": "Launch", "url": "https://example.org/news", "body": "A new launch"}
    ddgs.return_value.news.return_value = [
        item | {"date": 1767225600},
        item | {"date": "yesterday"},
    ]
    result = await call(market.create_server(settings), "search_web", query="launch", news=True)
    dated, unknown = result["data"]["results"]
    assert dated["published_at"] == "2026-01-01T00:00:00+00:00"
    assert "published_at" not in unknown
    settings.tavily_api_key = "test-only"

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["topic"] == "news" and payload["time_range"] == "month"
        return httpx.Response(
            200,
            json={
                "results": [
                    item | {"content": "Launch", "published_date": "Thu, 01 Jan 2026 00:00:00 GMT"}
                ]
            },
        )

    server = market.create_server(settings, httpx.MockTransport(handler))
    result = await call(server, "search_web", query="launch", news=True)
    assert result["data"]["results"][0]["published_at"] == dated["published_at"]


async def test_equity_discovery(settings: Settings, monkeypatch: pytest.MonkeyPatch):
    import yfinance as yf

    stock = dict(symbol="msft", quoteType="EQUITY", longname="Microsoft Corp", exchange="NMS")
    search = Mock(
        return_value=Mock(quotes=[stock, stock | {"quoteType": "ETF"}, stock | {"symbol": "!"}])
    )
    monkeypatch.setattr(yf, "Search", search)
    server = market.create_server(settings)
    assert not (await call(server, "equity_search", query=" "))["ok"] and not search.called
    result = await call(server, "equity_search", query="Microsoft")
    assert result["data"]["matches"] == [dict(symbol="MSFT", name="Microsoft Corp", exchange="NMS")]
    stock["shortname"] = "Microsoft"
    result = await call(server, "equity_search", query="Microsoft")
    assert result["data"]["matches"][0]["short_name"] == "Microsoft"


@pytest.mark.parametrize("news", [False, True])
async def test_yahoo_search_backend(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, news: bool
):
    ddgs = Mock()
    monkeypatch.setattr("ddgs.DDGS", ddgs)
    search = ddgs.return_value.news if news else ddgs.return_value.text
    search.return_value = [{"url" if news else "href": "https://example.org", "body": "Evidence"}]
    result = await call(
        market.create_server(settings), "search_web", query="Orbit", provider="yahoo", news=news
    )
    assert result["data"]["provider"] == "yahoo"
    assert search.call_args.kwargs["backend"] == "yahoo"


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (TimeoutError(), "timeout"),
        (RuntimeError("HTTP 202 challenge"), "access_challenge"),
        (RuntimeError("No results found"), "empty_results"),
        (RuntimeError("secret"), "upstream"),
    ],
)
async def test_search_diagnostics(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, exc: Exception, code: str
):
    import ddgs

    monkeypatch.setattr(ddgs, "DDGS", Mock(side_effect=exc))
    result = await call(market.create_server(settings), "search_web", query="Orbit")
    assert result["error"]["code"] == code and "secret" not in str(result)
