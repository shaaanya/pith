"""MCP server over a real stdio subprocess. Skipped unless the optional `mcp` is installed."""
# pylint: disable=redefined-outer-name,unused-import
import json
import sqlite3
import sys

import pytest
from test_access import QUERY, world_fixture  # noqa: F401  (fixture)

pytest.importorskip("mcp")
import anyio  # noqa: E402  pylint: disable=wrong-import-position
from mcp import ClientSession  # noqa: E402  pylint: disable=wrong-import-position
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402  pylint: disable=wrong-import-position

from pith import access  # noqa: E402  pylint: disable=wrong-import-position
from pith.mcp_server import build_server  # noqa: E402  pylint: disable=wrong-import-position
from pith.readonly import open_readonly  # noqa: E402  pylint: disable=wrong-import-position


def payload(result):
    return json.loads(result.content[0].text)


def test_every_registered_tool_is_marked_read_only(svc, world):
    server = build_server(open_readonly(svc.cfg))
    tools = anyio.run(server.list_tools)
    assert tools and all(t.annotations.read_only_hint and not t.annotations.destructive_hint
                         for t in tools)


def test_stdio_session_lists_calls_and_cannot_write(svc, world):
    before = list(svc.conn.iterdump())
    want = [h.item_id for h in access.search(svc, QUERY, mode="fts").hits]
    svc.conn.close()
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "pith.cli", "mcp", "--home", str(svc.cfg.home)])

    async def session():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as s:
                await s.initialize()
                names = {t.name for t in (await s.list_tools()).tools}
                hits = payload(await s.call_tool("search", {"query": QUERY}))
                bad = payload(await s.call_tool("read_note", {"item_id": "nope"}))
                return names, hits, bad

    names, hits, bad = anyio.run(session)
    assert {"search", "read_note", "read_source", "compare"} <= names
    assert not {n for n in names if n.startswith(("add", "write", "delete", "submit", "update"))}
    assert [h["id"] for h in hits["hits"]] == want
    assert bad["error"]["code"] == "not_found"
    assert list(sqlite3.connect(svc.cfg.db_path).iterdump()) == before
