"""ASGI app for MCP Streamable HTTP on Azure Functions."""

import os
import re
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from fyi_docs_mcp.client import FyiClient
from fyi_docs_mcp.config import load_config
from fyi_docs_mcp.server import create_mcp_server_with_client

# Load config
_config = load_config()

# Create MCP server
_fyi_client = FyiClient(_config)
_mcp_server = create_mcp_server_with_client(_fyi_client)

# Get the Starlette ASGI app from FastMCP (includes its own lifespan for session manager)
_mcp_asgi_app = _mcp_server.streamable_http_app()


async def health_check(request: Request) -> JSONResponse:
    """Health check endpoint."""
    return JSONResponse({
        "status": "ok",
        "server": "fyi-docs-mcp",
        "version": "1.3.0",
        "runtime": f"python {os.sys.version.split()[0]}",
        "region": _config.region,
        "auth": "api_key",
    })


async def root_info(request: Request) -> JSONResponse:
    """Root endpoint - server info."""
    return JSONResponse({
        "name": "fyi-docs-mcp",
        "version": "1.3.0",
        "mcp": "/mcp",
        "health": "/health",
        "authentication": {
            "type": "api_key",
            "header": "Authorization: Bearer <MCP_API_KEY> or x-api-key: <MCP_API_KEY>",
        },
    })


# Create Starlette app - use lifespan from _mcp_asgi_app for session manager
# MCP app has routes at /mcp, so mount at root to get /mcp, /health, /info paths
# Azure Functions host.json has routePrefix: "api", so we need to handle /api/ prefix
# IMPORTANT: Mount at /api must come BEFORE mount at / so that /api/mcp is matched correctly
# (Starlette matches routes in order; / mount would catch everything otherwise)
app = Starlette(
    routes=[
        Route("/health", health_check, methods=["GET"]),
        Route("/api/health", health_check, methods=["GET"]),
        Route("/info", root_info, methods=["GET"]),
        Route("/api/info", root_info, methods=["GET"]),
        Mount("/api", app=_mcp_asgi_app),
        Mount("/", app=_mcp_asgi_app),
    ],
    lifespan=_mcp_asgi_app.router.lifespan_context,
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=[
        "Content-Type",
        "Accept",
        "mcp-session-id",
        "Last-Event-ID",
        "mcp-protocol-version",
        "Authorization",
        "x-api-key",
    ],
    expose_headers=["mcp-session-id", "mcp-protocol-version"],
)


class APIKeyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        """Check API key for /mcp endpoint."""
        # Skip auth for health and root
        if request.url.path in ["/health", "/"]:
            return await call_next(request)

        # Check API key for MCP endpoints
        if request.url.path.startswith("/mcp"):
            # Extract API key
            x_api_key = request.headers.get("x-api-key")
            provided = x_api_key.strip() if x_api_key else None

            if not provided:
                auth = request.headers.get("authorization")
                if auth:
                    match = re.match(r"^Bearer\s+(.+)$", auth.strip(), re.IGNORECASE)
                    provided = match.group(1).strip() if match else None

            # Validate
            if not provided:
                return JSONResponse(
                    {
                        "error": "Unauthorized",
                        "message": "Valid API key required",
                        "authentication": {
                            "type": "api_key",
                            "schemes": [
                                {"header": "Authorization", "format": "Bearer <MCP_API_KEY>"},
                                {"header": "x-api-key", "format": "<MCP_API_KEY>"},
                            ],
                        },
                    },
                    status_code=401,
                    headers={
                        "WWW-Authenticate": 'ApiKey realm="fyi-docs-mcp", header="Authorization", format="Bearer"',
                    },
                )

            # Constant-time compare
            if len(provided) != len(_config.mcp_api_key):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)

            result = 0
            for x, y in zip(provided.encode(), _config.mcp_api_key.encode(), strict=False):
                result |= x ^ y
            if result != 0:
                return JSONResponse({"error": "Unauthorized"}, status_code=401)

        return await call_next(request)


app.add_middleware(APIKeyMiddleware)
