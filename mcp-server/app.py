"""
MCP Server with configurable auth — demonstrates the OAuth passthrough bug and fix.

Run modes (AUTH_MODE env var):
  none        — open access
  apikey      — x-api-key header validation
  oauth       — JWT required on ALL requests (reproduces Foundry empty-tools bug)
  oauth_fixed — JWT required only on tools/call; tools/list is open (THE FIX)
"""

import json
import logging
import os

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from auth import auth_asgi_middleware
from tools import add_todo, get_weather, list_todos, whoami

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger("mcp-server")

# ---------------------------------------------------------------------------
# MCP Server — configure transport security for Azure Container Apps
# ---------------------------------------------------------------------------
# Build allowed hosts from environment (comma-separated).
# When deployed to ACA, the FQDN must be listed to pass DNS rebinding checks.
_extra_hosts = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()]
_allowed_hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"] + _extra_hosts

mcp = FastMCP(
    "MCP OAuth Demo Server",
    host="0.0.0.0",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_allowed_hosts,
    ),
)


# Register tools with the MCP server
# Tools that need tenant context accept ctx: Context — FastMCP auto-injects it.
# The ctx is NOT exposed as a tool parameter to the LLM; FastMCP strips it.
@mcp.tool()
def tool_get_weather(city: str) -> dict:
    """Get current weather for a city. Returns temperature, condition, and humidity."""
    return get_weather(city)


@mcp.tool()
def tool_list_todos(ctx: Context) -> list[dict]:
    """List all todo items with their id, text, and completion status."""
    return list_todos(ctx)


@mcp.tool()
def tool_add_todo(text: str, ctx: Context) -> dict:
    """Add a new todo item. Returns the created item with its assigned id."""
    return add_todo(text, ctx)


@mcp.tool()
def tool_whoami(ctx: Context) -> dict:
    """Show the current authenticated user's identity (tenant_id, user_id, username). Useful for verifying OAuth context."""
    return whoami(ctx)


# ---------------------------------------------------------------------------
# ASGI helpers for extra routes (health, RFC 9728 metadata)
# ---------------------------------------------------------------------------
async def _send_json(send, data: dict, status: int = 200):
    body = json.dumps(data).encode()
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            [b"content-type", b"application/json"],
            [b"content-length", str(len(body)).encode()],
        ],
    })
    await send({"type": "http.response.body", "body": body})


async def _handle_health(scope, receive, send):
    auth_mode = os.environ.get("AUTH_MODE", "none")
    await _send_json(send, {"status": "healthy", "auth_mode": auth_mode})


async def _handle_oauth_metadata(scope, receive, send):
    tenant_id = os.environ.get("OAUTH_TENANT_ID", "common")
    client_id = os.environ.get("OAUTH_CLIENT_ID", "")
    audience = os.environ.get("OAUTH_AUDIENCE", client_id)
    await _send_json(send, {
        "resource": audience,
        "authorization_servers": [
            f"https://login.microsoftonline.com/{tenant_id}/v2.0"
        ],
        "scopes_supported": [f"{audience}/.default"],
        "bearer_methods_supported": ["header"],
        "resource_documentation": "https://github.com/your-org/mcp-oauth-demo",
    })


# ---------------------------------------------------------------------------
# Build the app: raw ASGI wrapper around the MCP app
# ---------------------------------------------------------------------------
# The MCP app manages its own lifespan (task group) — we MUST let it be the
# root ASGI app so its startup/shutdown lifespan runs.  We intercept a few
# paths before they reach MCP, and wrap everything in auth middleware.
_mcp_app = mcp.streamable_http_app()


class _RouterMiddleware:
    """Thin ASGI middleware: intercepts /health and /.well-known/* before MCP."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            # lifespan, websocket, etc. → pass through (critical for MCP startup)
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path in ("/health", "/health/"):
            await _handle_health(scope, receive, send)
        elif path.startswith("/.well-known"):
            await _handle_oauth_metadata(scope, receive, send)
        else:
            await self.app(scope, receive, send)


# Stack: auth_middleware wraps router wraps MCP app
# lifespan events flow straight through to _mcp_app
app = auth_asgi_middleware(_RouterMiddleware(_mcp_app))


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8080"))
    auth_mode = os.environ.get("AUTH_MODE", "none")
    logger.info("Starting MCP server on port %d with AUTH_MODE=%s", port, auth_mode)
    uvicorn.run("app:app", host="0.0.0.0", port=port)
