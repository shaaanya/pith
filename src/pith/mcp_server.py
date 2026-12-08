"""`pith mcp`: a local MCP server over stdio exposing the read-only tools of `pith.mcp_tools`.

Needs the optional SDK (`pip install 'pith[mcp]'`). Stdio only: there is no network listener, and
the home is opened read-only, so a connected client can read the notes and change nothing."""
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from pith.access import Scope
from pith.mcp_tools import make_tools

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                            openWorldHint=False)


def build_server(svc, scope: Scope | None = None) -> MCPServer:
    """An MCP server whose tools read `svc` within `scope`."""
    server = MCPServer("pith")
    for name, fn in make_tools(svc, scope).items():
        server.tool(name=name, annotations=READ_ONLY)(fn)
    return server


def serve(svc, scope: Scope | None = None) -> None:
    """Run on stdin/stdout until the client disconnects."""
    build_server(svc, scope).run("stdio")
