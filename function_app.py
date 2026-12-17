"""Azure Functions entry point for FYI Docs MCP Server."""
import logging
import os
import json
import asyncio
from typing import Any
from http.cookies import SimpleCookie

import azure.functions as func

from fyi_mcp.server import create_mcp_server, get_fyi_client, close_fyi_client
from fyi_mcp.config import config

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Create the MCP server instance
mcp_server = create_mcp_server()

# Azure Functions app
app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)


def _get_api_key(req: func.HttpRequest) -> str | None:
    """Extract API key from request headers."""
    # Check x-api-key header
    api_key = req.headers.get("x-api-key")
    if api_key and api_key.strip():
        return api_key.strip()

    # Check Authorization header
    auth = req.headers.get("authorization") or req.headers.get("Authorization")
    if auth:
        parts = auth.strip().split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()

    return None


def _safe_equal(provided: str, expected: str) -> bool:
    """Constant-time string comparison."""
    import hmac
    return hmac.compare_digest(provided, expected)


def _require_api_key(req: func.HttpRequest) -> func.HttpResponse | None:
    """Validate API key, return error response if invalid."""
    provided = _get_api_key(req)
    expected = config.mcp_api_key

    if not provided or not _safe_equal(provided, expected):
        return func.HttpResponse(
            json.dumps({
                "error": "Unauthorized",
                "message": "Valid API key required",
            }),
            status_code=401,
            headers={
                "Content-Type": "application/json",
                "WWW-Authenticate": 'ApiKey realm="fyi-docs-mcp"',
            },
        )
    return None


def _is_allowed_origin(req: func.HttpRequest) -> bool:
    """Check if request origin is allowed."""
    origin = req.headers.get("origin")
    if not origin:
        return True

    # Parse allowed origins from environment
    allowed_origins = os.environ.get("MCP_ALLOWED_ORIGINS", "")
    allowed_set = {o.strip() for o in allowed_origins.split(",") if o.strip()}

    try:
        from urllib.parse import urlparse
        parsed = urlparse(origin)
        if parsed.scheme not in ("http", "https"):
            return False

        # Allow same origin or explicitly allowed origins
        request_origin = f"{parsed.scheme}://{parsed.netloc}"
        return request_origin == f"{urlparse(req.url).scheme}://{urlparse(req.url).netloc}" or origin in allowed_set
    except Exception:
        return False


def _add_cors_headers(response: func.HttpResponse, origin: str | None) -> func.HttpResponse:
    """Add CORS headers to response."""
    headers = dict(response.headers)
    headers["Cache-Control"] = "no-store"
    headers["X-Content-Type-Options"] = "nosniff"

    if origin:
        allowed_origins = os.environ.get("MCP_ALLOWED_ORIGINS", "")
        allowed_set = {o.strip() for o in allowed_origins.split(",") if o.strip()}

        if origin in allowed_set:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Vary"] = "Origin"
            headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
            headers["Access-Control-Allow-Headers"] = (
                "Content-Type, Accept, Authorization, x-api-key, "
                "mcp-protocol-version, mcp-session-id"
            )
            headers["Access-Control-Expose-Headers"] = (
                "mcp-session-id, mcp-protocol-version"
            )

    # Create new response with updated headers
    return func.HttpResponse(
        body=response.get_body(),
        status_code=response.status_code,
        headers=headers,
    )


async def _handle_mcp_request(req: func.HttpRequest) -> func.HttpResponse:
    """Handle MCP Streamable HTTP request."""
    try:
        # Get request body
        body = req.get_body()
        if not body:
            return func.HttpResponse(
                json.dumps({"error": "Empty request body"}),
                status_code=400,
                headers={"Content-Type": "application/json"},
            )

        # Create a mock request for MCP SDK
        # We'll use the streamable HTTP transport directly
        from mcp.server.streamable_http import StreamableHTTPSessionManager
        from mcp.types import JSONRPCMessage

        # Parse the JSON-RPC message
        try:
            message_data = json.loads(body.decode("utf-8"))
        except json.JSONDecodeError:
            return func.HttpResponse(
                json.dumps({"error": "Invalid JSON"}),
                status_code=400,
                headers={"Content-Type": "application/json"},
            )

        # For Azure Functions, we need a simpler approach
        # The MCP SDK's StreamableHTTPServerTransport expects ASGI
        # We'll use a basic JSON-RPC handler approach

        # Create a session manager for stateless mode
        session_manager = StreamableHTTPSessionManager(
            app=mcp_server._mcp_server,
            json_response=True,
        )

        # This is a simplified handler - in production you'd want proper session management
        # For now, we'll use the MCP server's internal handling
        from mcp.server.lowlevel import Server
        from mcp.types import CallToolRequest, ListToolsRequest

        # Handle different MCP message types
        if isinstance(message_data, dict):
            method = message_data.get("method")
            params = message_data.get("params", {})
            msg_id = message_data.get("id")

            if method == "initialize":
                # Return server capabilities
                result = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {
                        "tools": {},
                    },
                    "serverInfo": {
                        "name": "fyi-docs-mcp",
                        "version": "1.3.0",
                    },
                }
                return func.HttpResponse(
                    json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}),
                    status_code=200,
                    headers={"Content-Type": "application/json"},
                )

            elif method == "tools/list":
                # List all available tools
                tools = []
                for tool_name, tool in mcp_server._tool_manager._tools.items():
                    tools.append({
                        "name": tool_name,
                        "description": tool.description,
                        "inputSchema": tool.inputSchema,
                    })
                result = {"tools": tools}
                return func.HttpResponse(
                    json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}),
                    status_code=200,
                    headers={"Content-Type": "application/json"},
                )

            elif method == "tools/call":
                # Call a tool
                tool_name = params.get("name")
                tool_args = params.get("arguments", {})

                if tool_name not in mcp_server._tool_manager._tools:
                    return func.HttpResponse(
                        json.dumps({
                            "jsonrpc": "2.0",
                            "id": msg_id,
                            "error": {"code": -32601, "message": f"Tool not found: {tool_name}"}
                        }),
                        status_code=404,
                        headers={"Content-Type": "application/json"},
                    )

                tool = mcp_server._tool_manager._tools[tool_name]
                try:
                    result = await tool.run(tool_args)
                    return func.HttpResponse(
                        json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}),
                        status_code=200,
                        headers={"Content-Type": "application/json"},
                    )
                except Exception as e:
                    logger.exception("Tool execution failed")
                    return func.HttpResponse(
                        json.dumps({
                            "jsonrpc": "2.0",
                            "id": msg_id,
                            "error": {"code": -32603, "message": str(e)}
                        }),
                        status_code=500,
                        headers={"Content-Type": "application/json"},
                    )

        return func.HttpResponse(
            json.dumps({"error": "Unsupported MCP method"}),
            status_code=400,
            headers={"Content-Type": "application/json"},
        )

    except Exception as e:
        logger.exception("MCP request handling failed")
        return func.HttpResponse(
            json.dumps({"error": "MCP request failed"}),
            status_code=500,
            headers={"Content-Type": "application/json"},
        )


@app.route(route="mcp", methods=["POST", "OPTIONS"])
async def mcp_handler(req: func.HttpRequest) -> func.HttpResponse:
    """MCP endpoint handler."""
    origin = req.headers.get("origin")

    # Handle OPTIONS (CORS preflight)
    if req.method == "OPTIONS":
        if not origin or not _is_allowed_origin(req):
            return func.HttpResponse(
                json.dumps({"error": "Forbidden"}),
                status_code=403,
                headers={"Content-Type": "application/json"},
            )

        response = func.HttpResponse(
            "",
            status_code=204,
        )
        return _add_cors_headers(response, origin)

    # Only allow POST
    if req.method != "POST":
        return _add_cors_headers(
            func.HttpResponse(
                json.dumps({"error": "Method not allowed"}),
                status_code=405,
                headers={"Content-Type": "application/json", "Allow": "POST, OPTIONS"},
            ),
            origin,
        )

    # Check origin
    if not _is_allowed_origin(req):
        return _add_cors_headers(
            func.HttpResponse(
                json.dumps({"error": "Forbidden", "message": "Origin not allowed"}),
                status_code=403,
                headers={"Content-Type": "application/json"},
            ),
            origin,
        )

    # Validate API key
    auth_error = _require_api_key(req)
    if auth_error:
        return _add_cors_headers(auth_error, origin)

    # Check content type
    content_type = req.headers.get("content-type", "")
    if not content_type.lower().startswith("application/json"):
        return _add_cors_headers(
            func.HttpResponse(
                json.dumps({"error": "Unsupported media type"}),
                status_code=415,
                headers={"Content-Type": "application/json"},
            ),
            origin,
        )

    # Handle the MCP request
    response = await _handle_mcp_request(req)
    return _add_cors_headers(response, origin)


@app.route(route="health", methods=["GET"])
def health_handler(req: func.HttpRequest) -> func.HttpResponse:
    """Health check endpoint."""
    return func.HttpResponse(
        json.dumps({
            "status": "ok",
            "server": "fyi-docs-mcp",
            "version": "1.3.0",
            "runtime": f"python {__import__('sys').version.split()[0]}",
            "region": config.fyi_region,
            "auth": "api_key",
        }),
        status_code=200,
        headers={
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.route(route="", methods=["GET"])
def root_handler(req: func.HttpRequest) -> func.HttpResponse:
    """Root endpoint with server info."""
    return func.HttpResponse(
        json.dumps({
            "name": "fyi-docs-mcp",
            "version": "1.3.0",
            "mcp": "/api/mcp",
            "health": "/api/health",
            "authentication": "api_key",
        }),
        status_code=200,
        headers={
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


