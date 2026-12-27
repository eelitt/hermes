"""Read-only search, CoinGecko and Yahoo Finance MCP tools."""

import math
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from functools import wraps
from threading import Lock
from time import monotonic
from typing import Literal

import httpx
from fastmcp import FastMCP

from hermes.config import Settings, load_settings
from hermes.domain.models import error

COIN_ID = re.compile(r"[a-z0-9-]{1,80}")
SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")
READ = {"readOnlyHint": True, "destructiveHint": False}


def _publication(value: object) -> str | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value, UTC).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    try:
        try:
            stamp = datetime.fromisoformat(value)
        except ValueError:
            stamp = parsedate_to_datetime(value)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        return stamp.astimezone(UTC).isoformat()
    except (ValueError, OverflowError, TypeError):
        return None


class ProviderError(Exception):
    def __init__(self, code: str = "upstream") -> None:
        self.code = code


def _object(value: object) -> dict:
    if not isinstance(value, dict):
        raise ProviderError
    return value


def _rows(value: object) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ProviderError
    return value


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _number(value: object) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return value


def _now() -> str:
    return datetime.now(UTC).isoformat()


class MarketClient:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None) -> None:
        self.settings = settings
        self.transport = transport
        self.cache: dict[httpx.URL, tuple[float, dict, str]] = {}
        self.lock = Lock()

    def request(self, method: str, url: httpx.URL, **kwargs) -> dict:
        try:
            with httpx.Client(
                transport=self.transport, timeout=self.settings.tool_timeout_seconds
            ) as client:
                response = client.request(method, url, **kwargs)
            if response.status_code in (202, 403) and re.search(
                "captcha|challenge|anomaly", response.text, re.I
            ):
                raise ProviderError("access_challenge")
            response.raise_for_status()
            return _object(response.json())
        except httpx.HTTPStatusError as exc:
            code = {404: "not_found", 429: "rate_limited"}.get(exc.response.status_code, "upstream")
            raise ProviderError(code) from exc
        except httpx.TimeoutException as exc:
            raise ProviderError("timeout") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError from exc

    def coin(self, path: str, **params: str) -> tuple[dict, str]:
        url = httpx.URL(f"https://api.coingecko.com/api/v3/{path}", params=params)
        key = self.settings.coingecko_api_key
        headers = {"x-cg-demo-api-key": key} if key else {}
        with self.lock:
            now = monotonic()
            self.cache = {k: v for k, v in self.cache.items() if v[0] > now}
            if url not in self.cache:
                payload = self.request("GET", url, headers=headers)
                self.cache[url] = (monotonic() + 60, payload, _now())
            _, data, as_of = self.cache[url]
            return data, as_of

    def search(
        self, query: str, limit: int, news: bool = False, provider: str | None = None
    ) -> dict:
        if provider == "tavily" and not self.settings.tavily_api_key:
            raise ProviderError("invalid_input")
        if provider in (None, "tavily") and (key := self.settings.tavily_api_key):
            provider = "tavily"
            payload = self.request(
                "POST",
                httpx.URL("https://api.tavily.com/search"),
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "query": query,
                    "max_results": limit,
                    **({"topic": "news", "time_range": "month"} if news else {}),
                },
            )
            rows = _rows(payload.get("results"))
            url_key, snippet_key = "url", "content"
        else:
            from ddgs import DDGS
            from ddgs.exceptions import RatelimitException

            provider = provider or "ddgs"
            backend = "yahoo" if provider == "yahoo" else "duckduckgo"
            try:
                results = (
                    DDGS().news(query, backend=backend, timelimit="m", max_results=limit)
                    if news
                    else DDGS().text(query, backend=backend, max_results=limit)
                )
            except RatelimitException as exc:
                raise ProviderError("rate_limited") from exc
            except Exception as exc:
                raise _failure(exc) from exc
            rows = _rows(results)
            url_key, snippet_key = ("url" if news else "href"), "body"
        return {
            "provider": provider,
            "results": [
                {
                    "title": _text(row.get("title")),
                    "url": url,
                    **(
                        {"published_at": date}
                        if (date := _publication(row.get("published_date") or row.get("date")))
                        else {}
                    ),
                    "snippet": (_text(row.get(snippet_key)) or "")[:500],
                }
                for row in rows
                if (url := _text(row.get(url_key)))
            ][:limit],
        }


def _identity(coin: dict) -> dict:
    coin_id = _text(coin.get("id"))
    if not coin_id or not COIN_ID.fullmatch(coin_id):
        raise ProviderError
    return {
        "coin_id": coin_id,
        "symbol": _text(coin.get("symbol")),
        "name": _text(coin.get("name")),
    }


def _failure(exc: Exception) -> ProviderError:
    message = str(exc).casefold()
    if (
        isinstance(exc, TimeoutError)
        or "timeout" in type(exc).__name__.lower()
        or "timed out" in message
    ):
        return ProviderError("timeout")
    if any(s in message for s in ("captcha", "challenge", "anomaly.js", "202 accepted")):
        return ProviderError("access_challenge")
    if "no results" in message:
        return ProviderError("empty_results")
    if "ratelimit" in type(exc).__name__.lower() or "429" in message:
        return ProviderError("rate_limited")
    return ProviderError()


def _equity(symbol: str) -> dict:
    import yfinance as yf
    from yfinance.exceptions import YFRateLimitError

    try:
        info = yf.Ticker(symbol).info
    except YFRateLimitError as exc:
        raise ProviderError("rate_limited") from exc
    except Exception as exc:
        raise _failure(exc) from exc
    returned = _text(_object(info).get("symbol"))
    if not returned or not SYMBOL.fullmatch(returned.upper()):
        raise ProviderError
    return info | {"symbol": returned.upper()}


def _read(fn):
    @wraps(fn)
    def wrapped(**kwargs) -> dict:
        if "query" in kwargs and (not kwargs["query"].strip() or len(kwargs["query"]) > 500):
            return error("invalid_input", "Query must contain 1..500 characters")
        if "coin_id" in kwargs and not COIN_ID.fullmatch(kwargs["coin_id"]):
            return error("invalid_input", "Invalid CoinGecko ID")
        if "symbol" in kwargs:
            kwargs["symbol"] = kwargs["symbol"].upper()
            if not SYMBOL.fullmatch(kwargs["symbol"]):
                return error("invalid_input", "Invalid equity symbol")
        try:
            data = fn(**kwargs)
            if data.get("matches") == [] or data.get("results") == []:
                raise ProviderError("empty_results")
            return {"ok": True, "data": data}
        except ProviderError as exc:
            return error(exc.code, f"{fn.__name__} failed: {exc.code}")

    return wrapped


def create_server(settings: Settings, transport: httpx.BaseTransport | None = None) -> FastMCP:
    client = MarketClient(settings, transport)
    mcp = FastMCP("HermesMarket")

    @mcp.tool(annotations=READ)
    @_read
    def search_web(
        query: str,
        max_results: int = 5,
        news: bool = False,
        provider: Literal["ddgs", "tavily", "yahoo"] | None = None,
    ) -> dict:
        """Find web sources using Tavily, DuckDuckGo or Yahoo."""
        return client.search(query, min(8, max(1, max_results)), news, provider)

    @mcp.tool(annotations=READ)
    @_read
    def equity_search(query: str) -> dict:
        """Discover Yahoo Finance equity candidates by public issuer name or ticker."""
        import yfinance as yf

        try:
            rows = yf.Search(
                query,
                max_results=10,
                news_count=0,
                timeout=math.ceil(settings.tool_timeout_seconds),
            ).quotes
        except Exception as exc:
            raise _failure(exc) from exc
        matches = []
        for row in _rows(rows)[:10]:
            symbol = (_text(row.get("symbol")) or "").upper()
            name = _text(row.get("longname")) or _text(row.get("shortname"))
            exchange = _text(row.get("exchange")) or _text(row.get("exchDisp"))
            if row.get("quoteType") == "EQUITY" and SYMBOL.fullmatch(symbol) and name and exchange:
                match = dict(symbol=symbol, name=name[:200], exchange=exchange[:80])
                short = _text(row.get("shortname"))
                if short and short != name:
                    match["short_name"] = short[:200]
                matches.append(match)
        return {"matches": matches}

    @mcp.tool(annotations=READ)
    @_read
    def crypto_search(query: str) -> dict:
        """Look up CoinGecko IDs by name or ticker."""
        data, _ = client.coin("search", query=query)
        return {"matches": [_identity(row) for row in _rows(data.get("coins"))[:5]]}

    @mcp.tool(annotations=READ)
    @_read
    def crypto_quote(coin_id: str) -> dict:
        """Read USD price, market cap, volume and percentage changes."""
        coin, as_of = client.coin(f"coins/{coin_id}")
        market = _object(coin.get("market_data") or {})
        return {
            **_identity(coin),
            "price_usd": _number(_object(market.get("current_price") or {}).get("usd")),
            "market_cap": _number(_object(market.get("market_cap") or {}).get("usd")),
            "volume_24h": _number(_object(market.get("total_volume") or {}).get("usd")),
            "change_24h_pct": _number(market.get("price_change_percentage_24h")),
            "change_30d_pct": _number(market.get("price_change_percentage_30d")),
            "as_of": as_of,
        }

    @mcp.tool(annotations=READ)
    @_read
    def crypto_profile(coin_id: str) -> dict:
        """Read a coin's categories, description, homepage and genesis date."""
        coin, _ = client.coin(f"coins/{coin_id}")
        description = _text(_object(coin.get("description") or {}).get("en"))
        links = _object(coin.get("links") or {}).get("homepage") or []
        categories = coin.get("categories")
        return {
            **_identity(coin),
            "categories": [c for c in categories if _text(c)]
            if isinstance(categories, list)
            else None,
            "description": description[:1200] if description else None,
            "homepage": next((url for url in links if _text(url)), None)
            if isinstance(links, list)
            else None,
            "genesis_date": _text(coin.get("genesis_date")),
        }

    @mcp.tool(annotations=READ)
    @_read
    def equity_quote(symbol: str) -> dict:
        """Read the latest share price and currency."""
        info = _equity(symbol)
        price = _number(info.get("currentPrice"))
        return {
            "symbol": info["symbol"],
            "price": price if price is not None else _number(info.get("regularMarketPrice")),
            "currency": _text(info.get("currency")),
            "as_of": _now(),
        }

    @mcp.tool(annotations=READ)
    @_read
    def equity_profile(symbol: str) -> dict:
        """Read the sector, industry and company description."""
        info = _equity(symbol)
        summary = _text(info.get("longBusinessSummary"))
        return {
            "symbol": info["symbol"],
            "sector": _text(info.get("sector")),
            "industry": _text(info.get("industry")),
            "summary": summary[:1200] if summary else None,
        }

    @mcp.tool(annotations=READ)
    @_read
    def equity_snapshot(symbol: str) -> dict:
        """Read company name, valuation, trading volume and earnings metrics."""
        info = _equity(symbol)
        return {
            "symbol": info["symbol"],
            "short_name": _text(info.get("shortName")),
            "currency": _text(info.get("currency")),
            "market_cap": _number(info.get("marketCap")),
            "average_volume": _number(info.get("averageVolume")),
            "trailing_pe": _number(info.get("trailingPE")),
            "forward_pe": _number(info.get("forwardPE")),
            "revenue_growth": _number(info.get("revenueGrowth")),
            "profit_margin": _number(info.get("profitMargins")),
            "last_earnings_date": _text(info.get("lastEarningsDate")),
            "trailing_eps": _number(info.get("trailingEps")),
            "forward_eps": _number(info.get("forwardEps")),
            "as_of": _now(),
        }

    return mcp


def main() -> None:
    create_server(load_settings()).run()


if __name__ == "__main__":
    main()
