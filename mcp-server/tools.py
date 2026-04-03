"""Demo MCP tools: weather, todos, whoami."""

import random
from datetime import datetime
from typing import Optional

from auth import get_claims_from_scope, get_tenant_id_from_scope

# In-memory todo storage — keyed by tenant_id for multi-tenant isolation
_todos: dict[str, list[dict]] = {
    "_default": [
        {"id": 1, "text": "Review MCP OAuth architecture", "done": False},
        {"id": 2, "text": "Deploy container to ACA", "done": True},
    ],
}
_next_id = 3


def _get_scope_from_ctx(ctx) -> dict:
    """Extract ASGI scope from a FastMCP Context (ctx.request_context.request.scope)."""
    try:
        req = ctx.request_context.request
        if req is None:
            return {}
        return req.scope
    except AttributeError:
        return {}


def _get_tenant_todos(ctx) -> list[dict]:
    """Return the todo list for the current tenant (or _default if unauthenticated)."""
    scope = _get_scope_from_ctx(ctx)
    tenant_id = get_tenant_id_from_scope(scope) or "_default"
    if tenant_id not in _todos:
        _todos[tenant_id] = []
    return _todos[tenant_id]


def get_weather(city: str) -> dict:
    """Get current weather for a city (simulated)."""
    conditions = ["Sunny", "Cloudy", "Rainy", "Partly Cloudy", "Windy"]
    return {
        "city": city,
        "temperature_f": random.randint(32, 100),
        "condition": random.choice(conditions),
        "humidity_pct": random.randint(20, 90),
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }


def list_todos(ctx) -> list[dict]:
    """List all todo items for the current tenant."""
    return list(_get_tenant_todos(ctx))


def add_todo(text: str, ctx) -> dict:
    """Add a new todo item for the current tenant. Returns the created item."""
    global _next_id
    item = {"id": _next_id, "text": text, "done": False}
    _get_tenant_todos(ctx).append(item)
    _next_id += 1
    return item


def whoami(ctx) -> dict:
    """Return identity info extracted from the authenticated user's JWT token."""
    scope = _get_scope_from_ctx(ctx)
    claims = get_claims_from_scope(scope)
    if not claims:
        return {"authenticated": False, "message": "No JWT token present (unauthenticated request)"}
    return {
        "authenticated": True,
        "tenant_id": claims.get("tid"),
        "user_id": claims.get("oid"),
        "username": claims.get("preferred_username"),
        "name": claims.get("name"),
    }
