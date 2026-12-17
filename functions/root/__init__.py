"""Root endpoint - server info."""

import json

import azure.functions as func


def main(req: func.HttpRequest) -> func.HttpResponse:
    """Root endpoint - public, no auth required."""
    return func.HttpResponse(
        json.dumps({
            "name": "fyi-docs-mcp",
            "version": "1.3.0",
            "mcp": "/api/mcp",
            "health": "/api/health",
            "authentication": {
                "type": "api_key",
                "header": "Authorization: Bearer <MCP_API_KEY> or x-api-key: <MCP_API_KEY>",
            },
        }),
        status_code=200,
        headers={
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
    )
