import asyncio
from pathlib import Path

import pytest
from fakes import FakeChatModel, reply
from fastmcp import Client, FastMCP
from fastmcp.client.group import ClientGroup

from hermes.graph.builder import build_graph
from hermes.mcp_runtime import filter_tools


@pytest.mark.asyncio
async def test_shared_adapter_routes_overlapping_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from langchain.mcp import MCPAdapter

    monkeypatch.chdir(tmp_path)
    local = FastMCP("local")
    first_started = asyncio.Event()
    release_first = asyncio.Event()

    @local.tool
    async def watchlist_list() -> dict:
        if not first_started.is_set():
            first_started.set()
            await release_first.wait()
            symbol = "NVDA"
        else:
            symbol = "MSFT"
        row = {"asset_type": "equity", "symbol": symbol, "thesis": symbol}
        return {"ok": True, "data": {"items": [row], "has_more": False}}

    async with MCPAdapter(ClientGroup({"local": Client(local)})) as adapter:
        tools = filter_tools(await adapter.list_tools())

        async def run(thread_id: str) -> dict:
            step = {"id": "list", "objective": "review", "tool_names": ["watchlist_list"]}
            model = FakeChatModel(
                [
                    reply(in_scope=True, intent="discovery", steps=[step]),
                    reply(summary="Watchlist", briefs=[]),
                ]
            )
            graph = build_graph(tools, model=model)
            return await graph.ainvoke(
                {"goal": "Review my watchlist"}, {"configurable": {"thread_id": thread_id}}
            )

        # Force replies out of order: the first handler waits for the second graph.
        async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
            first = tasks.create_task(run("first"))
            await first_started.wait()
            second = await run("second")
            release_first.set()

    cases = [(first.result(), "first", "NVDA"), (second, "second", "MSFT")]
    for result, thread_id, symbol in cases:
        assert result["reads_used"] == 1
        rows = [n.source for n in result["notes"] if n.source.startswith("watchlist:equity:")]
        assert rows == [f"watchlist:equity:{symbol}"]
        (proposal,) = result["actions"]
        assert proposal.action_id == f"{thread_id}:0" and proposal.status == "proposed"
