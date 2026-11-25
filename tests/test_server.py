"""The tools as an MCP client sees them."""

from __future__ import annotations

import json

from dataverse_curator_mcp.config import Settings
from dataverse_curator_mcp.server import build_server

from .conftest import URL, search_item


def _payload(result) -> dict:
    """The structured result of a tool call, from either SDK generation."""
    if isinstance(result, tuple):  # SDK 1.x: (content, structured)
        content, structured = result
        return structured if structured is not None else json.loads(content[0].text)
    structured = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    return structured if structured is not None else json.loads(result.content[0].text)


def _is_error(result) -> bool:
    return bool(getattr(result, "is_error", False) or getattr(result, "isError", False))


async def test_read_only_tools_by_default():
    server = build_server(Settings(url=URL))
    tools = {tool.name: tool for tool in await server.list_tools()}

    assert set(tools) == {"search_datasets", "get_dataset", "check_metadata_quality", "collection_report"}
    for tool in tools.values():
        hints = tool.annotations
        assert getattr(hints, "read_only_hint", getattr(hints, "readOnlyHint", None)) is True


async def test_draft_tool_only_when_enabled():
    server = build_server(Settings(url=URL, api_token="secret", allow_drafts=True))
    tools = {tool.name: tool for tool in await server.list_tools()}

    hints = tools["create_draft_dataset"].annotations
    assert getattr(hints, "read_only_hint", getattr(hints, "readOnlyHint", None)) is False
    assert getattr(hints, "destructive_hint", getattr(hints, "destructiveHint", None)) is False


async def test_call_search_through_mcp(api):
    api.get("/api/search").respond(
        json={
            "status": "OK",
            "data": {"total_count": 1, "items": [search_item("doi:10.5072/FK2/GOOD01", "Dengue cases")]},
        }
    )
    server = build_server(Settings(url=URL))

    result = await server.call_tool("search_datasets", {"query": "dengue", "limit": 5})

    payload = _payload(result)
    assert payload["total"] == 1
    assert payload["items"][0]["title"] == "Dengue cases"


async def test_errors_reach_the_client(api):
    server = build_server(Settings(url=URL))
    try:
        result = await server.call_tool("get_dataset", {"persistent_id": "nope"})
    except Exception as error:  # SDK 1.x raises ToolError
        assert "persistent ID" in str(error)
    else:
        assert _is_error(result)
        assert "persistent ID" in result.content[0].text
