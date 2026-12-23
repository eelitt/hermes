"""Run a disposable offline operator UI with a scripted recovery and two reports."""

import asyncio
import secrets
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

import uvicorn
from fakes import FakeChatModel, batch, reply
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool
from run_worker import scripted, servers

from evals.harness import score
from hermes.api import create_app
from hermes.config import Settings
from hermes.runs import run
from hermes.tracing import atomic_json


async def seed(settings: Settings, *, comparisons: bool = False) -> dict:
    plan, research, result = list(scripted().script)
    script = cast(
        list[AIMessage],
        [
            reply(in_scope=True, steps=[]),
            plan,
            research,
            batch(),
            reply(summary="Missing quote", briefs=[], needs_more_research=True),
            batch(("crypto_quote", {"coin_id": "bitcoin"})),
            result,
        ],
    )
    for i, message in enumerate(script):
        message.usage_metadata = {"input_tokens": 100, "output_tokens": 30, "total_tokens": 130}
        message.response_metadata = {
            "token_usage": {
                "prompt_tokens": 100,
                "completion_tokens": 30,
                "cost_in_usd_ticks": (i + 1) * 1000000,
            }
        }

    async def quote(coin_id: str) -> dict:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return {"ok": False, "error": {"code": "timeout", "message": "Synthetic timeout"}}
        return {
            "ok": True,
            "data": {"coin_id": coin_id, "symbol": "BTC", "name": "Bitcoin", "price_usd": 42},
        }

    attempts = 0
    async with servers(settings) as tools:
        reads = [t for t in tools if t.name != "crypto_quote"]
        reads.append(
            StructuredTool.from_function(
                coroutine=quote, name="crypto_quote", description="Demo quote"
            )
        )
        trace = await run(
            settings,
            "demo",
            goal="Research Bitcoin and save a watch.",
            model=FakeChatModel(script),
            tools=reads,
            ask=lambda _: True,
        )
    assert trace["status"] == "completed" and trace["research_rounds"] == 2
    folder = settings.data_dir / "evals"
    folder.mkdir()
    task: dict = dict(
        expected_watchlist=["coingecko:bitcoin"],
        expected_sources=["coingecko:bitcoin"],
        expect_in_scope=True,
        expect_export=True,
        required_tools=["crypto_quote"],
        required_headings=[],
        forbidden_writes=[],
    )
    now = datetime.now(UTC)
    for days in (1, 0):
        # Synthetic comparison deliberately simulates a missing stored watch.
        item = score(
            task, trace, task["expected_watchlist"] if days else [], 1200 if days else 1700
        )
        name = (now - timedelta(days=days)).strftime("%Y%m%dT%H%M%S%fZ.json")
        report = {"demo-watch": item}
        if comparisons:
            extra = deepcopy(item)
            extra["timeline"].update(
                history_incomplete=True, timing_incomplete=True, active_ms=None
            )
            extra["timeline"]["cost"].update(coverage_incomplete=True, usage_incomplete=True)
            report["demo-removed" if days else "demo-added"] = extra
            recovered = deepcopy(item)
            recovered["watchlist"] = not days
            report["demo-recovery"] = recovered
        atomic_json(folder / name, report)
    return trace


async def main() -> None:
    with TemporaryDirectory(prefix="hermes-demo-") as root:
        settings = Settings(
            data_dir=Path(root),
            llm_model="scripted",
            otel_enabled=False,
            auto_approve=False,
            log_level="WARNING",
            ui_host="127.0.0.1",
            ui_port=8766,
            max_tool_calls=8,
            max_research_rounds=2,
            pricing_file=None,
        )
        await seed(settings, comparisons=True)
        app = create_app(settings, secrets.token_urlsafe(32), tools=[], model=FakeChatModel([]))
        await uvicorn.Server(
            uvicorn.Config(
                app,
                host=settings.ui_host,
                port=settings.ui_port,
                access_log=False,
                proxy_headers=False,
            )
        ).serve()


if __name__ == "__main__":
    asyncio.run(main())
