"""Health check endpoint."""

import json
import os

import azure.functions as func

from fyi_docs_mcp.config import load_config


def main(req: func.HttpRequest) -> func.HttpResponse:
    """Health check endpoint - public, no auth required."""
    # Load config lazily to avoid import-time failures
    try:
        _config = load_config()
        region = _config.region
    except Exception:
        region = "unknown"

    return func.HttpResponse(
        json.dumps({
            "status": "ok",
            "server": "fyi-docs-mcp",
            "version": "1.3.0",
            "runtime": f"python {os.sys.version.split()[0]}",
            "region": region,
            "auth": "api_key",
        }),
        status_code=200,
        headers={
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
    )
