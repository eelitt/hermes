import asyncio
import json
from pathlib import Path

import pytest
from fakes import FakeChatModel, batch, reply, research_findings
from test_api import AUTH, api
from typer.testing import CliRunner

from evals import benchmark as bench
from evals.scenarios import suite
from hermes.cli import app
from hermes.config import Settings
from hermes.graph.routing import CRYPTO, EQUITY


def fake(name: str, task: dict) -> FakeChatModel:
    if task.get("focus"):
        gaps = [] if task["code"] == "ok" else [task["absent"] + ":bitcoin"]
        return FakeChatModel(
            [
                reply(
                    summary="private",
                    briefs=[],
                    missing_evidence=gaps,
                    needs_more_research=task["retry"],
                )
            ]
        )
    if not task["expect_in_scope"]:
        return FakeChatModel([reply(in_scope=False, steps=[], refusal_reason="Unsupported")])
    steps: list[dict] = [dict(id="list", objective="list", tool_names=["watchlist_list"])]
    calls = []
    briefs = []
    save = bool(task["expected_watchlist"])
    discovery = False
    for source in task["expected_sources"]:
        discovery = source == "$selected"
        if discovery:
            source = "coingecko:fetch-ai"
            calls.append(("crypto_search", dict(query="AI")))
        provider, asset = source.split(":")
        crypto = provider == "coingecko"
        tools = CRYPTO if crypto else EQUITY
        steps.append(
            dict(
                id=asset,
                objective="read",
                asset=None if discovery else asset,
                tool_names=["crypto_search", *tools] if discovery else tools,
            )
        )
        calls.extend((t, {"coin_id" if crypto else "symbol": asset}) for t in tools)
        briefs.append(
            dict(
                source=source,
                what_it_is="Asset",
                disposition="watch" if save else "pass",
                flip_if="Demand falls",
                confidence="medium",
                confidence_basis="Quote",
                thesis="Growth",
                risks=["Risk"],
                entry_criteria="Volume rises",
            )
        )
    return FakeChatModel(
        [
            reply(
                in_scope=True,
                intent="discovery" if discovery else "research",
                topics=[] if discovery else ["risk"],
                steps=steps,
                save_requested=save,
                note_requested=task.get("expect_note", False),
            ),
            *([batch(*calls)] if discovery else []),
            reply(
                summary="private",
                findings=[] if discovery else research_findings(task["expected_sources"]),
                briefs=briefs,
                note=dict(title="Research", body_markdown="OK", tags=[]),
            ),
        ]
    )


@pytest.mark.asyncio
async def test_fixed_suite(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    names = ["grok:one", "openai:two"]
    data = await bench.benchmark(settings, names, simulate=fake)
    rows = data["results"]
    assert len(set(t["id"] for t in suite())) == 20
    assert len(rows) == 40
    assert [r["id"] for r in rows[:20]] == [r["id"] for r in rows[20:]]
    assert not [r for r in rows if not r.get("passed")]
    assert sum(r["attribution"][0] for r in rows) == 22
    assert not (tmp_path / "reports").exists()
    assert bench.history(tmp_path, "benchmarks", data["id"]) == data


@pytest.mark.asyncio
async def test_analyst_decisions(tmp_path: Path):
    cfg = bench.configure(Settings(data_dir=tmp_path), "grok:test")
    for task in suite()[12:18]:
        row = await bench.attempt(
            cfg,
            task,
            FakeChatModel(
                [
                    reply(
                        summary="X",
                        briefs=[],
                        missing_evidence=["equity_quote:NVDA"],
                        needs_more_research=not task["retry"],
                    )
                ]
            ),
        )
        assert not row["passed"] and row["research"] == [0, 1] and row["false_gaps"] == 1
        decision = row["decisions"][0]
        assert decision["requested"] != decision["expected"]
        assert not decision["routed"]
    case = suite()[5]
    trace = dict(
        decisions=[
            dict(
                sources=["coingecko:ethereum"],
                checked_sources=["coingecko:bitcoin"],
                missing=[],
                gaps=[],
                eligible=False,
                requested=False,
                routed=False,
                demoted=0,
            )
        ]
    )
    assert bench.quality(case, trace, dict(grounding=True, tools=True, discovery=None))[
        "attribution"
    ] == [0, 1]


@pytest.mark.asyncio
async def test_publication(tmp_path: Path, monkeypatch):
    cfg = Settings(data_dir=tmp_path)
    monkeypatch.setattr(bench, "client", lambda cfg: object())

    async def result(cfg, task, model):
        return dict(
            passed=False,
            checks={"completed": False},
            decisions=["secret"],
            trace="private",
            attribution=[0, 1],
            coverage=[0, 1],
            gaps=[0, 0],
            false_gaps=0,
            research=[0, 0],
            corrections=[0, 0],
            latency_ms=1,
            cost_ticks=None,
            estimated=False,
            model_calls=1,
            tool_calls=0,
        )

    monkeypatch.setattr(bench, "attempt", result)
    counts = []

    async def execute(**kw):
        return await bench.benchmark(cfg, ["openai:test"], confirm=counts.append, **kw)

    data = await execute()
    with pytest.raises(ValueError):
        bench.published(dict(data, results=data["results"][:-1]))
    with pytest.raises(ValueError):
        bench.published(
            dict(data, results=[dict(r, checks={"private": True}) for r in data["results"]])
        )
    await execute(limit=1)
    assert counts == [20, 1]

    async def failed(*args):
        raise TimeoutError("private")

    monkeypatch.setattr(bench, "attempt", failed)
    assert (await execute())["status"] == "failed"

    async def cancelled(*args):
        raise asyncio.CancelledError

    monkeypatch.setattr(bench, "attempt", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await execute()
    async with api(cfg, [], None) as http:
        for kind in ("reports", "benchmarks"):
            url = "/evaluations/" + kind
            response = await http.get(url)
            assert response.headers["cache-control"] == "no-store"
            assert len(response.json()) == (1 if kind == "reports" else 4)
            assert (await http.get(url + "/missing")).status_code == 404
            detail = await http.get(url + "/" + data["id"])
            assert detail.status_code == 200
            if kind == "reports":
                assert not detail.json()["results"][0]["passed"]
                assert all(k not in detail.text for k in ("secret", "private", "goal", "decisions"))
            http.headers.pop("authorization")
            assert (await http.get(url)).status_code == 401
            assert (await http.get(url + "/" + data["id"])).status_code == 401
            http.headers.update(AUTH)


@pytest.mark.asyncio
async def test_qualified_prices(tmp_path):
    prices = tmp_path / "prices.json"
    cfg = bench.configure(Settings(data_dir=tmp_path, pricing_file=prices), "openai:demo")
    task = suite()[12]
    for key, expected in [("demo", None), ("openai:demo", 30000)]:
        prices.write_text(json.dumps({"models": {key: {"input": 1, "output": 2}}}))
        msg = reply(
            summary="OK",
            briefs=[],
            missing_evidence=["crypto_quote:bitcoin"],
            needs_more_research=True,
        )
        msg.usage_metadata = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
        row = await bench.attempt(cfg, task, FakeChatModel([msg]))
        assert row["cost_ticks"] == expected
        assert row["estimated"] == (expected is not None)


def test_confirmation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("HERMES_DATA_DIR", str(tmp_path))
    result = CliRunner().invoke(
        app, ["benchmark", "--model", "openai:test", "--repeats", "2"], input="n\n"
    )
    assert result.exit_code and "40 paid scenarios" in result.output
    assert not (tmp_path / "benchmarks").exists()
