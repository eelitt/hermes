from pathlib import Path
from unittest.mock import patch

import pytest
from fastmcp import Client, FastMCP
from fastmcp.client.group import ClientGroup

from hermes.config import Settings
from hermes.mcp_runtime import READ_TOOLS, WRITE_TOOLS, _config, open_tools
from hermes.servers import local, market

pytestmark = pytest.mark.asyncio


async def test_filtered_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    settings = Settings(data_dir=tmp_path)
    github = FastMCP("fake github")
    edgar = FastMCP("fake edgar")

    @github.tool
    def search_repositories() -> str:
        return "found"

    @github.tool
    def create_repository() -> str:
        raise AssertionError

    @github.tool
    def watchlist_add() -> str:
        raise AssertionError

    @edgar.tool
    def secedgar_dataframe_query() -> str:
        raise AssertionError

    @edgar.tool
    def secedgar_get_snapshot() -> str:
        return "snapshot"

    market_server = market.create_server(settings)

    @market_server.tool
    def note_save() -> str:
        raise AssertionError

    group = ClientGroup(
        {
            "market": Client(market_server),
            "local": Client(local.create_server(tmp_path)),
            "github": Client(github),
            "edgar": Client(edgar),
        }
    )
    with patch.object(ClientGroup, "from_config", return_value=group):
        async with open_tools(settings) as (tools, gaps):
            assert gaps == []
            by_name = {t.name: t for t in tools}
            assert len(tools) == len(by_name)
            assert by_name.keys() == READ_TOOLS | WRITE_TOOLS | {
                "github_search_repositories",
                "edgar_secedgar_get_snapshot",
            }
            assert "found" in str(await by_name["github_search_repositories"].ainvoke({}))
            assert "snapshot" in str(await by_name["edgar_secedgar_get_snapshot"].ainvoke({}))
            assert "items" in str(await by_name["watchlist_list"].ainvoke({}))
    assert not any(client.is_connected() for client in group.clients.values())


async def test_optional_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EDGAR_USER_AGENT", raising=False)
    monkeypatch.delenv("GITHUB_PERSONAL_ACCESS_TOKEN", raising=False)
    settings = Settings(data_dir=tmp_path)
    assert set(_config(settings).mcpServers) == {"market", "local"}
    settings.edgar_user_agent = "Hermes test@example.invalid"
    settings.github_personal_access_token = "placeholder"
    servers = _config(settings).to_dict()["mcpServers"]
    assert servers["local"]["env"]["HERMES_DATA_DIR"] == str(tmp_path)
    assert servers["edgar"]["env"]["EDGAR_USER_AGENT"] == settings.edgar_user_agent
    assert servers["github"]["env"] == {"GITHUB_PERSONAL_ACCESS_TOKEN": "placeholder"}
    assert "placeholder" not in str(servers["github"]["args"])

    failed = Client(FastMCP("unavailable"))
    group = ClientGroup({"local": Client(local.create_server(tmp_path)), "github": failed})
    with (
        patch.object(ClientGroup, "from_config", return_value=group),
        patch.object(failed, "list_tools", side_effect=RuntimeError("placeholder")),
    ):
        async with open_tools(settings) as (tools, gaps):
            assert gaps == ["github"]
            assert {t.name for t in tools} == WRITE_TOOLS | {"watchlist_list"}
    assert not failed.is_connected()
