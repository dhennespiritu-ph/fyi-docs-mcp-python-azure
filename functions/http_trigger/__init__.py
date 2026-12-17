"""MCP HTTP Trigger - Main entry point for /mcp endpoint using ASGI."""

import azure.functions as func

from ..http_trigger.mcp_asgi import app

# Create ASGI handler for Azure Functions
# Azure Functions Python worker supports ASGI apps natively
# The app is mounted at /api/mcp due to host.json routePrefix


async def main(req: func.HttpRequest) -> func.HttpResponse:
    """ASGI entry point - delegates to Starlette app."""

    # Convert Azure Functions request to Starlette request
    scope = {
        "type": "http",
        "method": req.method,
        "path": req.url.path.replace("/api", "", 1) or "/",
        "query_string": req.url.query.encode(),
        "headers": [
            (k.lower().encode(), v.encode())
            for k, v in req.headers.items()
        ],
    }

    # Read body
    body = req.get_body()

    async def receive() -> dict:
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict) -> None:
        if message["type"] == "http.response.start":
            response = func.HttpResponse(
                status_code=message["status"],
                headers={
                    k.decode(): v.decode()
                    for k, v in message.get("headers", [])
                },
            )
            send.response = response
        elif message["type"] == "http.response.body":
            if send.response:
                send.response.set_body(message.get("body", b""))

    send.response = None  # type: ignore[attr-defined]
    await app(scope, receive, send)
    return send.response  # type: ignore[return-value]
