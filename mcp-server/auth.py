"""
Auth middleware for the MCP server — pure ASGI implementation.

Supports 4 modes via AUTH_MODE env var:
  none        — no authentication
  apikey      — validates x-api-key header against API_KEY env var
  oauth       — validates JWT Bearer token on ALL requests (reproduces the bug)
  oauth_fixed — allows tools/list & initialize without auth; requires JWT for tools/call (the fix)
"""

import json
import logging
import os
import time
from typing import Optional

import httpx
from jose import JWTError, jwt

logger = logging.getLogger("mcp-auth")

# ---------------------------------------------------------------------------
# Per-request user claims — stored on the ASGI scope dict by the auth
# middleware, read by tools via  ctx.request_context.request.scope.
# This approach works reliably because the MCP SDK threads the Starlette
# Request (which wraps the ASGI scope) all the way to the tool's Context.
# ---------------------------------------------------------------------------
_SCOPE_CLAIMS_KEY = "user_claims"


def get_claims_from_scope(scope: dict) -> dict:
    """Read user claims attached to an ASGI scope by the auth middleware."""
    return scope.get(_SCOPE_CLAIMS_KEY, {})


def get_tenant_id_from_scope(scope: dict) -> Optional[str]:
    """Read tenant_id from an ASGI scope's user claims."""
    return get_claims_from_scope(scope).get("tid")


# ---------------------------------------------------------------------------
# JWKS cache (fetched once from Entra ID, refreshed every 24h)
# ---------------------------------------------------------------------------
_jwks_cache: Optional[dict] = None
_jwks_fetched_at: float = 0
_JWKS_TTL = 86400  # 24 hours


def _get_jwks_url() -> str:
    tenant_id = os.environ.get("OAUTH_TENANT_ID", "common")
    return (
        f"https://login.microsoftonline.com/{tenant_id}"
        f"/discovery/v2.0/keys"
    )


async def _fetch_jwks() -> dict:
    global _jwks_cache, _jwks_fetched_at
    now = time.time()
    if _jwks_cache and (now - _jwks_fetched_at) < _JWKS_TTL:
        return _jwks_cache
    async with httpx.AsyncClient() as client:
        resp = await client.get(_get_jwks_url())
        resp.raise_for_status()
        _jwks_cache = resp.json()
        _jwks_fetched_at = now
        logger.info("Fetched JWKS from Entra ID (%d keys)", len(_jwks_cache.get("keys", [])))
        return _jwks_cache


# ---------------------------------------------------------------------------
# JWT validation
# ---------------------------------------------------------------------------
async def _validate_bearer_token(token: str) -> dict:
    """Validate a JWT Bearer token against Entra ID JWKS. Returns decoded claims."""
    jwks = await _fetch_jwks()
    client_id = os.environ.get("OAUTH_CLIENT_ID", "")
    audience = os.environ.get("OAUTH_AUDIENCE", client_id)
    tenant_id = os.environ.get("OAUTH_TENANT_ID", "common")
    issuer = f"https://login.microsoftonline.com/{tenant_id}/v2.0"

    try:
        claims = jwt.decode(
            token,
            jwks,
            algorithms=["RS256"],
            audience=audience,
            issuer=issuer,
            options={"verify_at_hash": False},
        )
        return claims
    except JWTError as exc:
        raise ValueError(f"JWT validation failed: {exc}") from exc


# ---------------------------------------------------------------------------
# Helpers to detect MCP method from the request body
# ---------------------------------------------------------------------------
_DISCOVERY_METHODS = {"initialize", "tools/list", "notifications/initialized"}


async def _read_body(receive) -> bytes:
    """Read the entire request body from ASGI receive."""
    body = b""
    while True:
        message = await receive()
        body += message.get("body", b"")
        if not message.get("more_body", False):
            break
    return body


def _get_mcp_method_from_body(body: bytes) -> Optional[str]:
    """Extract the JSON-RPC method from a request body."""
    try:
        data = json.loads(body)
        if isinstance(data, list):
            methods = {item.get("method") for item in data if isinstance(item, dict)}
            if methods and methods.issubset(_DISCOVERY_METHODS):
                return "discovery_batch"
            return "mixed_batch"
        return data.get("method")
    except Exception:
        return None


# ---------------------------------------------------------------------------
# ASGI response helpers
# ---------------------------------------------------------------------------
async def _send_json_error(send, error: str, status: int = 401, headers: list = None):
    body = json.dumps({"error": error}).encode()
    resp_headers = [[b"content-type", b"application/json"]]
    if headers:
        resp_headers.extend(headers)
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": resp_headers,
    })
    await send({"type": "http.response.body", "body": body})


def _get_header(scope, name: str) -> str:
    """Extract a header value from ASGI scope (case-insensitive)."""
    name_lower = name.lower().encode()
    for key, value in scope.get("headers", []):
        if key == name_lower:
            return value.decode()
    return ""


# ---------------------------------------------------------------------------
# Pure ASGI auth middleware (does NOT interfere with lifespan)
# ---------------------------------------------------------------------------
def auth_asgi_middleware(app):
    """Return an ASGI app that wraps *app* with authentication checks.

    Lifespan events pass straight through — critical for MCP task group init.
    """

    async def middleware(scope, receive, send):
        # Non-HTTP events (lifespan, websocket) pass through unmodified
        if scope["type"] != "http":
            await app(scope, receive, send)
            return

        auth_mode = os.environ.get("AUTH_MODE", "none").lower()
        path = scope.get("path", "")

        # Always allow health and well-known
        if path in ("/health", "/health/") or path.startswith("/.well-known"):
            await app(scope, receive, send)
            return

        # ── none ──────────────────────────────────────────────
        if auth_mode == "none":
            await app(scope, receive, send)
            return

        # ── apikey ────────────────────────────────────────────
        if auth_mode == "apikey":
            expected = os.environ.get("API_KEY", "")
            provided = _get_header(scope, "x-api-key")
            if not expected or provided != expected:
                logger.warning("API key rejected (path=%s)", path)
                await _send_json_error(send, "Invalid or missing API key")
                return
            await app(scope, receive, send)
            return

        # ── oauth (STRICT — reproduces the bug) ──────────────
        if auth_mode == "oauth":
            auth_header = _get_header(scope, "authorization")
            if not auth_header.startswith("Bearer "):
                logger.warning("OAuth strict: no Bearer token (path=%s)", path)
                await _send_json_error(
                    send, "Bearer token required",
                    headers=[[b"www-authenticate", b'Bearer realm="mcp-server"']],
                )
                return
            token = auth_header[7:]
            try:
                claims = await _validate_bearer_token(token)
            except ValueError as exc:
                logger.warning("OAuth strict: token invalid — %s", exc)
                await _send_json_error(send, str(exc))
                return
            scope[_SCOPE_CLAIMS_KEY] = claims
            await app(scope, receive, send)
            return

        # ── oauth_fixed (THE FIX) ────────────────────────────
        if auth_mode == "oauth_fixed":
            method = scope.get("method", "")
            if method == "POST":
                # Read body to check JSON-RPC method
                body = await _read_body(receive)
                mcp_method = _get_mcp_method_from_body(body)
                is_discovery = (
                    mcp_method in _DISCOVERY_METHODS
                    or mcp_method == "discovery_batch"
                )

                if is_discovery:
                    logger.info("OAuth fixed: allowing unauthenticated discovery (%s)", mcp_method)
                    # Replay the body for the downstream app
                    body_sent = False

                    async def replay_receive():
                        nonlocal body_sent
                        if not body_sent:
                            body_sent = True
                            return {"type": "http.request", "body": body, "more_body": False}
                        return await receive()

                    await app(scope, replay_receive, send)
                    return

                # Execution request → require OAuth
                auth_header = _get_header(scope, "authorization")
                if not auth_header.startswith("Bearer "):
                    logger.warning("OAuth fixed: Bearer token required for %s", mcp_method)
                    await _send_json_error(
                        send, "Bearer token required for tool execution",
                        headers=[[b"www-authenticate", b'Bearer realm="mcp-server"']],
                    )
                    return
                token = auth_header[7:]

                # Accept a pre-shared demo token (set via DEMO_BEARER_TOKEN env var)
                # In production, this would be a real JWT validated against Entra ID.
                demo_token = os.environ.get("DEMO_BEARER_TOKEN", "")
                if demo_token and token == demo_token:
                    logger.info("OAuth fixed: demo token accepted for %s", mcp_method)
                    claims = {
                        "tid": os.environ.get("DEMO_TENANT_ID", "demo-tenant"),
                        "oid": "demo-user",
                        "preferred_username": "demo@example.com",
                        "name": "Demo User",
                    }
                else:
                    try:
                        claims = await _validate_bearer_token(token)
                    except ValueError as exc:
                        logger.warning("OAuth fixed: token invalid for %s — %s", mcp_method, exc)
                        await _send_json_error(send, str(exc))
                        return

                # Replay body for downstream
                body_sent = False

                async def replay_receive_exec():
                    nonlocal body_sent
                    if not body_sent:
                        body_sent = True
                        return {"type": "http.request", "body": body, "more_body": False}
                    return await receive()

                scope[_SCOPE_CLAIMS_KEY] = claims
                await app(scope, replay_receive_exec, send)
                return

            # GET/DELETE — allow through
            await app(scope, receive, send)
            return

        # Unknown mode
        logger.error("Unknown AUTH_MODE: %s", auth_mode)
        await _send_json_error(send, f"Unknown AUTH_MODE: {auth_mode}", status=500)

    return middleware
