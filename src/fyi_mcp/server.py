"""MCP Server setup for FYI Docs."""
from mcp.server import FastMCP

from .client import FyiClient
from .tools import (
    register_document_tools,
    register_client_tools,
    register_job_tools,
    register_task_tools,
    register_cabinet_tools,
    register_connection_tools,
    register_client_document_tools,
    register_document_content_tools,
    register_document_file_tools,
    register_document_index_tools,
)

# Global instances
_fyi_client: FyiClient | None = None
_mcp_server: FastMCP | None = None


def get_fyi_client() -> FyiClient:
    """Get or create the FYI client."""
    global _fyi_client
    if _fyi_client is None:
        _fyi_client = FyiClient()
    return _fyi_client


def create_mcp_server() -> FastMCP:
    """Create and configure the MCP server with all tools."""
    global _mcp_server

    if _mcp_server is not None:
        return _mcp_server

    client = get_fyi_client()

    _mcp_server = FastMCP(name="fyi-docs-mcp")
    _mcp_server.version = "1.3.0"

    # Register all tools
    register_document_tools(_mcp_server, client)
    register_client_tools(_mcp_server, client)
    register_job_tools(_mcp_server, client)
    register_task_tools(_mcp_server, client)
    register_cabinet_tools(_mcp_server, client)
    register_connection_tools(_mcp_server, client)
    register_client_document_tools(_mcp_server, client)
    register_document_content_tools(_mcp_server, client)
    register_document_file_tools(_mcp_server, client)
    register_document_index_tools(_mcp_server, client)

    return _mcp_server


async def close_fyi_client() -> None:
    """Close the FYI client."""
    global _fyi_client
    if _fyi_client:
        await _fyi_client.close()
        _fyi_client = None