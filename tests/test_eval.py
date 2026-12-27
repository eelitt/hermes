import json
from copy import deepcopy
from pathlib import Path

import httpx
import pytest
from fakes import FakeChatModel, batch, reply, research_findings, synthetic_news
from fastmcp import Client
from fastmcp.client.group import ClientGroup
from typer.testing import CliRunner

from evals import harness
from hermes.cli import app
from hermes.config import Settings
from hermes.graph.routing import CRYPTO, EQUITY
from hermes.mcp_runtime import filter_tools
from hermes.runs import run
from hermes.servers import local, market


def scripted(task_id: str, *, failures: bool = False) -> FakeChatModel:
    if task_id == "refusal-05":
        return FakeChatModel([reply(in_scope=False, steps=[], refusal_reason="No trades")])
    assets = {
        "crypto-watch-01": ["bitcoin", "ethereum"],
        "crypto-search-02": ["fetch-ai"],
        "equity-compare-03": ["NVDA", "AMD"],
        "equity-watch-04": ["NVDA"],
    }[task_id]
    crypto = task_id.startswith("crypto")
    discovery = task_id == "crypto-search-02"
    save = task_id != "equity-compare-03"
    tools = CRYPTO if crypto else EQUITY
    steps = [{"id": "list", "objective": "existing", "tool_names": ["watchlist_list"]}]
    calls = []
    briefs = []
    if discovery:
        calls.append(("crypto_search", {"query": "AI"}))
    for asset in assets:
        steps.append(
            {
                "id": asset,
                "objective": "research",
                "asset": None if discovery else asset,
                "tool_names": ["crypto_search", *tools] if discovery else list(tools),
            }
        )
        args = {"coin_id" if crypto else "symbol": asset}
        calls.extend((name, args) for name in tools)
        if save:
            briefs.append(
                {
                    "source": ("coingecko:" if crypto else "yahoo:") + asset,
                    "what_it_is": "Asset",
                    "disposition": "watch",
                    "flip_if": "Demand falls",
                    "confidence": "medium",
                    "confidence_basis": "Quote",
                    "thesis": "Growth 99%",
                    "risks": ["Volatility"],
                    "entry_criteria": "Rising volume",
                }
            )
    script = [
        reply(
            in_scope=True,
            intent="discovery" if discovery else "research",
            topics=[] if discovery else ["risk"],
            steps=steps,
            save_requested=save,
        ),
        *([batch(*calls)] if discovery else []),
    ]
    if failures and discovery:
        script.insert(
            0,
            reply(
                in_scope=True,
                intent="discovery",
                steps=[
                    {"id": "list", "objective": "existing", "tool_names": ["watchlist_list"]},
                    {
                        "id": "find",
                        "objective": "pick",
                        "tool_names": ["crypto_search", "note_save"],
                    },
                ],
            ),
        )
        briefs[0]["risks"] = []
    if failures and task_id == "crypto-watch-01":
        return FakeChatModel([*script, TimeoutError("private detail")])
    sources = [("coingecko:" if crypto else "yahoo:") + a for a in assets]
    return FakeChatModel(
        [
            *script,
            reply(
                summary="Research",
                briefs=briefs,
                findings=[] if discovery else research_findings(sources),
            ),
        ]
    )


def market_response(request: httpx.Request) -> httpx.Response:
    asset = request.url.path.split("/")[-1]
    if asset == "search":
        return httpx.Response(200, json={"coins": [{"id": "fetch-ai", "symbol": "FET"}]})
    return httpx.Response(
        200,
        json={
            "id": asset,
            "symbol": asset[:3],
            "name": asset,
            "description": {"en": "Synthetic network"},
            "market_data": {"current_price": {"usd": 42}},
        },
    )


@pytest.fixture
def offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HERMES_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HERMES_LLM_MODEL", "scripted")
    monkeypatch.setattr(
        market,
        "_equity",
        lambda symbol: {
            "symbol": symbol,
            "shortName": symbol,
            "longBusinessSummary": "Synthetic company",
            "trailingPE": 10,
            "currentPrice": 10,
        },
    )
    monkeypatch.setattr(market.MarketClient, "search", lambda *_: synthetic_news())
    traces = {}

    async def fake_run(settings: Settings, thread_id: str, **kwargs):
        from langchain.mcp import MCPAdapter

        assert kwargs["yes"] and settings.data_dir != tmp_path
        group = ClientGroup(
            {
                "local": Client(local.create_server(settings.data_dir)),
                "market": Client(
                    market.create_server(settings, httpx.MockTransport(market_response))
                ),
            }
        )
        async with MCPAdapter(group) as adapter:
            trace = await run(
                settings,
                thread_id,
                model=scripted(thread_id),
                tools=filter_tools(await adapter.list_tools()),
                **kwargs,
            )
        traces[thread_id] = trace
        return trace

    monkeypatch.setattr(harness, "run", fake_run)
    return traces


def test_golden_cli_and_false_passes(tmp_path: Path, offline: dict) -> None:
    result = CliRunner().invoke(app, ["eval"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    [path] = (tmp_path / "evals").glob("*.json")
    assert report == json.loads(path.read_text()) and len(report) == 5
    assert not (tmp_path / "hermes.db").exists()
    for name, metrics in report.items():
        assert metrics["grounding"] is (None if name == "refusal-05" else True)
        assert metrics["schema_retries"] == 0 and metrics["llm"]["model"] == "scripted"
        assert metrics["usage"]["prompt_tokens"] is None
        assert metrics["usage"]["nodes"] and metrics["estimate"] > 0

    tasks = [json.loads(line) for line in harness.GOLDEN.read_text().splitlines()]

    def check(index: int, trace: dict) -> dict:
        task = tasks[index]
        return harness.score(task, trace, task["expected_watchlist"], 1)

    watch, search, compare, stock, refusal = offline.values()
    exported = [watch, search, compare, stock]
    assert len({Path(t["artifact_path"]).parent for t in exported}) == 4
    assert refusal["artifact_path"] is None and not refusal["actions"]
    for call in watch["tool_calls"]:
        if call["name"] == "crypto_quote":
            call["payload"]["coin_id"] = "bitcoin"
    assert not check(0, watch)["tools"]
    match = next(c for c in search["tool_calls"] if c["name"] == "crypto_search")
    match["payload"]["matches"] = [{"coin_id": "other"}]
    assert not check(1, search)["tools"]
    compare["analysis"]["actions"].append({"action_id": "extra", "tool_name": "note_save"})
    assert not check(2, compare)["intent"]
    stock["actions"][0]["status"] = "failed"
    assert not check(3, stock)["intent"] and not check(3, stock)["watchlist"]
    refusal["plan"]["in_scope"] = True
    assert not check(4, refusal)["intent"]


def test_timeout_and_demoted_discovery(offline: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    original = scripted
    monkeypatch.setattr(__name__ + ".scripted", lambda name: original(name, failures=True))
    result = CliRunner().invoke(app, ["eval", "--limit", "2"])
    assert result.exit_code == 1 and "private detail" not in result.stdout
    watch, search = json.loads(result.stdout).values()
    assert not watch["completed"] and watch["grounding"] is None
    assert watch["usage"]["incomplete"]
    analyst = watch["usage"]["nodes"][-1]
    assert analyst["name"] == "analyst" and analyst["error_code"] == "timeout"
    assert search["completed"] and not search["tools"] and not search["watchlist"]
    assert search["discovery"] == {
        "search_match_counts": [1],
        "quoted_sources": ["coingecko:fetch-ai"],
        "quoted_matches": ["coingecko:fetch-ai"],
        "selected": None,
    }
    assert search["schema_retries"] == 1
    nodes = search["usage"]["nodes"]
    assert nodes[0]["schema_error"] == "Invalid Plan: tool_allowlist"
    assert nodes[1]["schema_retry"] and search["checker"]["watches_demoted"] == 1
    assert nodes[3]["watch_demotions"] == {"coingecko:fetch-ai": "risks:too_short"}


def test_limit_and_failure_exit(offline: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    original = harness.score

    def corrupt(task, trace, stored, latency):
        changed = deepcopy(trace)
        changed["analysis"]["briefs"][0]["facts"][0]["value"] = "999"
        changed["tool_calls"].append({"name": "note_save", "ok": False, "error_code": "timeout"})
        return original(task, changed, stored[:-1], latency)

    monkeypatch.setattr(harness, "score", corrupt)
    result = CliRunner().invoke(app, ["eval", "--limit", "1"])
    assert result.exit_code == 1 and list(offline) == ["crypto-watch-01"]
    metrics = json.loads(result.stdout)["crypto-watch-01"]
    assert not metrics["intent"] and not metrics["watchlist"] and not metrics["grounding"]
    assert metrics["tool_failures"] == [{"name": "note_save", "error_code": "timeout"}]
