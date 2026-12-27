"""MCP server discovery and the graph's tool boundary."""

import asyncio
import re
import sys
from collections.abc import AsyncIterator, Iterable
from contextlib import AsyncExitStack, asynccontextmanager

from fastmcp.client.elicitation import ElicitResult
from fastmcp.client.group import ClientGroup
from fastmcp.mcp_config import MCPConfig, StdioMCPServer
from langchain_core.tools import BaseTool

from hermes.config import Settings

READ_TOOLS = frozenset(
    {
        "search_web",
        "crypto_search",
        "crypto_quote",
        "crypto_profile",
        "equity_quote",
        "equity_profile",
        "equity_snapshot",
        "equity_search",
        "watchlist_list",
    }
)

WRITE_TOOLS = frozenset({"watchlist_add", "note_save", "export_markdown"})

UPSTREAM_READS = frozenset(
    {
        "edgar_secedgar_company_search",
        "edgar_secedgar_search_filings",
        "edgar_secedgar_get_filing",
        "edgar_secedgar_get_snapshot",
        "edgar_secedgar_get_insider_transactions",
        "github_search_repositories",
        "github_get_file_contents",
        "github_list_commits",
        "github_get_commit",
        "github_list_releases",
        "github_get_latest_release",
        "github_get_release_by_tag",
    }
)

_OWNED = {
    "market": READ_TOOLS - {"watchlist_list"},
    "local": WRITE_TOOLS | {"watchlist_list"},
}


def tool_server(name: str) -> str:
    return next(
        (server for server, names in _OWNED.items() if name in names), name.partition("_")[0]
    )


def filter_tools(tools: Iterable[BaseTool]) -> list[BaseTool]:
    kept = []
    for tool in tools:
        server, _, name = tool.name.partition("_")
        if name in _OWNED.get(server, ()):
            # The adapter coroutine retains the original namespaced route.
            kept.append(tool.model_copy(update={"name": name}))
        elif tool.name in UPSTREAM_READS:
            kept.append(tool)
    return kept


def _config(settings: Settings) -> MCPConfig:
    config = MCPConfig()
    for name in _OWNED:
        env = {"PYTHONUTF8": "1"}
        if name == "local":
            env["HERMES_DATA_DIR"] = str(settings.data_dir.resolve())
        else:
            env["TAVILY_API_KEY"] = settings.tavily_api_key
            env["COINGECKO_API_KEY"] = settings.coingecko_api_key
        config.add_server(
            name,
            StdioMCPServer(
                command=sys.executable,
                args=["-m", f"hermes.servers.{name}"],
                env=env,
                keep_alive=False,
            ),
        )
    if re.fullmatch(r"Hermes [^\s@]+@[^\s@]+\.[^\s@]+", settings.edgar_user_agent):
        config.add_server(
            "edgar",
            StdioMCPServer(
                command="npx.cmd" if sys.platform == "win32" else "npx",
                args=["-y", "@cyanheads/secedgar-mcp-server@0.23.1"],
                env={"EDGAR_USER_AGENT": settings.edgar_user_agent, "MCP_TRANSPORT_TYPE": "stdio"},
                keep_alive=False,
            ),
        )
    if settings.github_personal_access_token:
        config.add_server(
            "github",
            StdioMCPServer(
                command="github-mcp-server",
                args=["stdio", "--read-only", "--toolsets=repos"],
                env={"GITHUB_PERSONAL_ACCESS_TOKEN": settings.github_personal_access_token},
                keep_alive=False,
            ),
        )
    return config


async def _decline(*_: object) -> ElicitResult:
    return ElicitResult(action="decline")


@asynccontextmanager
async def open_tools(settings: Settings) -> AsyncIterator[tuple[list[BaseTool], list[str]]]:
    from langchain.mcp import MCPAdapter

    members = dict(ClientGroup.from_config(_config(settings)).clients)
    gaps = []
    async with AsyncExitStack() as stack:
        # Group startup is all-or-nothing. Keep successful optional sessions open;
        # an explicit elicitation handler prevents MCPAdapter cloning them.
        for name, client in list(members.items()):
            if name in _OWNED:
                continue
            client.set_elicitation_callback(_decline)
            try:
                async with asyncio.timeout(settings.tool_timeout_seconds):
                    await stack.enter_async_context(client)
                    await client.list_tools()
            except Exception:
                gaps.append(name)
                del members[name]
        async with MCPAdapter(ClientGroup(members)) as adapter:
            yield filter_tools(await adapter.list_tools()), gaps
