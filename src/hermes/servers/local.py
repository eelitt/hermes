import asyncio
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from fastmcp import FastMCP
from fastmcp.tools import Tool, ToolResult
from pydantic import ValidationError

from hermes.config import load_settings
from hermes.domain import db
from hermes.domain.models import Export, Input, NoteSave, WatchAdd, WatchList, error


def export_markdown(data_dir: Path, request: Export) -> dict:
    directory = data_dir / "exports"
    path = directory / f"{request.source_run_id}.md"
    if path.is_reserved() or directory.is_symlink() or directory.is_junction():
        return error("invalid_input", "Invalid export location")
    directory.mkdir(exist_ok=True)
    content = request.body_markdown.encode("utf-8")
    with NamedTemporaryFile(dir=directory, delete_on_close=False) as temp:
        temp.write(content)
        temp.flush()
        os.fsync(temp.fileno())
        temp.close()
        try:
            # A hard link publishes the complete file only if the destination is absent.
            os.link(temp.name, path)
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or path.read_bytes() != content:
                return error("invalid_input", "Export destination already has different content")
    return {"ok": True, "data": {"path": str(path)}}


def _tool[T: Input](
    data_dir: Path,
    name: str,
    model: type[T],
    handler: Callable[[Path, T], dict],
    *,
    read: bool = False,
) -> Tool:
    # Validate the flat MCP arguments here so invalid requests use the Hermes envelope.
    class LocalTool(Tool):
        async def run(self, arguments: dict[str, Any]) -> ToolResult:
            try:
                request = model.model_validate(arguments)
            except ValidationError as exc:
                issue = exc.errors(include_input=False)[0]
                field = ".".join(map(str, issue["loc"]))
                result = error(
                    "invalid_input", f"{field}: {issue['msg']}" if field else issue["msg"]
                )
            else:
                try:
                    result = await asyncio.to_thread(handler, data_dir, request)
                except (OSError, sqlite3.Error):
                    result = error("upstream", "Local storage operation failed")
            return ToolResult(structured_content=result)

    return LocalTool.model_validate(
        {
            "name": name,
            "parameters": model.model_json_schema(),
            "annotations": {"readOnlyHint": read, "destructiveHint": not read},
        }
    )


def create_server(data_dir: Path) -> FastMCP:
    data_dir = data_dir.resolve()
    db.initialize(data_dir)
    mcp = FastMCP("HermesLocal")
    mcp.add_tool(_tool(data_dir, "watchlist_list", WatchList, db.watchlist_list, read=True))
    mcp.add_tool(_tool(data_dir, "watchlist_add", WatchAdd, db.write))
    mcp.add_tool(_tool(data_dir, "note_save", NoteSave, db.write))
    mcp.add_tool(_tool(data_dir, "export_markdown", Export, export_markdown))
    return mcp


def main() -> None:
    create_server(load_settings().data_dir).run()


if __name__ == "__main__":
    main()
