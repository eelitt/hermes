"""One process in the restart test, with no external services."""

import asyncio
import os
import sys
from contextlib import asynccontextmanager

import httpx
from fakes import FakeChatModel, batch, reply
from fastmcp import Client
from fastmcp.client.group import ClientGroup
from langchain_core.tools import BaseTool

from hermes import runs
from hermes.config import Settings, load_settings
from hermes.graph.nodes import actor
from hermes.mcp_runtime import filter_tools
from hermes.servers import local, market


def scripted() -> FakeChatModel:
    plan = reply(
        in_scope=True,
        save_requested=True,
        steps=[
            {"id": "watch", "objective": "Check", "tool_names": ["watchlist_list"]},
            {
                "id": "btc",
                "asset": "bitcoin",
                "objective": "Research",
                "tool_names": ["crypto_quote", "crypto_profile"],
            },
        ],
    )
    plan.usage_metadata = {"input_tokens": 12, "output_tokens": 7, "total_tokens": 19}
    return FakeChatModel(
        [
            plan,
            batch(
                ("crypto_quote", {"coin_id": "bitcoin"}), ("crypto_profile", {"coin_id": "bitcoin"})
            ),
            batch(),
            reply(
                summary="Sourced",
                briefs=[
                    {
                        "source": "coingecko:bitcoin",
                        "what_it_is": "Asset",
                        "disposition": "watch",
                        "thesis": "Demand",
                        "risks": ["Risk"],
                        "entry_criteria": "Check volume",
                        "confidence": "medium",
                        "confidence_basis": "Quote",
                        "flip_if": "Demand falls",
                    }
                ],
            ),
        ]
    )


@asynccontextmanager
async def servers(settings: Settings):
    from langchain.mcp import MCPAdapter

    coin = {
        "id": "bitcoin",
        "name": "Bitcoin",
        "symbol": "btc",
        "market_data": {"current_price": {"usd": 42}},
    }
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=coin))
    group = ClientGroup(
        {
            "local": Client(local.create_server(settings.data_dir)),
            "market": Client(market.create_server(settings, transport)),
        }
    )
    async with MCPAdapter(group) as adapter:
        yield filter_tools(await adapter.list_tools())


async def main(mode: str) -> None:
    settings = load_settings()
    if mode == "reconcile":
        # Reconciliation must not need a provider key, an adapter or a model.
        result = await runs.run(settings, "restart")
        assert result["status"] == "completed"
        return
    if mode == "before":

        async def crash(*args):
            os._exit(81)

        actor._execute = crash
    if mode == "lost":
        original = BaseTool.ainvoke

        async def lost(self, *args, **kwargs):
            result = await original(self, *args, **kwargs)
            if self.name == "watchlist_add":
                raise TimeoutError
            return result

        BaseTool.ainvoke = lost
    if mode == "finish":
        update = runs._update_row

        def stop(root, data):
            if data["status"] == "completed":
                os._exit(82)
            update(root, data)

        runs._update_row = stop

    decision = None
    if mode in ("before", "finish"):
        decision = {"action_id": "restart:0" if mode == "before" else "restart:1", "approved": True}
    async with servers(settings) as tools:
        result = await runs.run(
            settings,
            "restart",
            goal="Watch bitcoin" if mode == "start" else None,
            model=scripted() if mode == "start" else FakeChatModel([]),
            tools=tools,
            decision=decision,
        )
    assert result["status"] == ("running" if mode == "lost" else "interrupted")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
