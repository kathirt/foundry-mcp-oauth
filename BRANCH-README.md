# Feature: ASGI Scope-Based Context Injection for MCP Tools

## Branch: `feature/scope-based-context-injection`

This branch adds **transparent, secure tenant/user context injection** into MCP tool execution — without polluting the LLM prompt or exposing hidden parameters in tool schemas.

## Problem

When invoking a Foundry agent backed by MCP tools, some tools need per-request context (e.g., `tenant_id`, `user_id`) that the LLM should never see. The previous approach appended this context to every user message:

```python
# BEFORE — prompt pollution
if tenant_id:
    effective_message = (
        f"{user_message}\n\n"
        f"[Context: Oscar tenant_id is '{tenant_id}'. "
        f"Please include tenant_id='{tenant_id}' in any tool calls that require it."
    )
```

**Issues with this approach:**
1. **Security risk** — the LLM sees internal identifiers and can leak or hallucinate them
2. **Fragile** — the LLM must "remember" to pass `tenant_id` in every tool call
3. **Schema pollution** — tools must expose a `tenant_id` parameter that the LLM fills in
4. **Prompt injection surface** — adversarial input could override the injected context

## Solution: ASGI Scope Injection

The Foundry MCP OAuth flow already passes the user's Entra ID token to the MCP server. We extract JWT claims in the auth middleware and store them on the ASGI scope dict, which the MCP SDK threads all the way to the tool's `Context` object.

```
Auth Middleware                    MCP SDK                         Tool
┌──────────────┐    ┌──────────────────────────────┐    ┌──────────────────┐
│ Validate JWT │    │ Request(scope, receive)       │    │ ctx.request_     │
│              │───>│   └─ scope["user_claims"]     │───>│   context.       │
│ scope[       │    │ ServerMessageMetadata(req)    │    │   request.       │
│  "user_      │    │ RequestContext(request=req)   │    │   scope[         │
│   claims"    │    │ Context(request_context=rc)   │    │    "user_claims"]│
│ ] = claims   │    │                               │    │                  │
└──────────────┘    └──────────────────────────────┘    └──────────────────┘
```

**Key insight**: The ASGI `scope` dict is passed by reference. Mutating it in the middleware makes the claims visible through the entire MCP SDK chain — no custom SDK hooks or monkey-patching required.

## What Changed

### `mcp-server/auth.py`
- After JWT validation (both `oauth` and `oauth_fixed` modes), store decoded claims on `scope["user_claims"]`
- For demo tokens (`DEMO_BEARER_TOKEN`), synthesize claims from `DEMO_TENANT_ID` env var
- Exported helper functions: `get_claims_from_scope()`, `get_tenant_id_from_scope()`

### `mcp-server/tools.py`
- Tools accept `ctx` (FastMCP `Context`) to access the ASGI scope — **not exposed in tool schema**
- `_get_scope_from_ctx(ctx)` extracts scope via `ctx.request_context.request.scope`
- Todo storage is now `dict[str, list[dict]]` keyed by `tenant_id` for multi-tenant isolation
- Added `whoami(ctx)` diagnostic function — returns authenticated user's identity from JWT claims

### `mcp-server/app.py`
- Tool wrappers pass `ctx: Context` through to business logic functions
- Registered `tool_whoami` diagnostic tool
- `ctx: Context` is auto-detected by FastMCP via type hint and injected — **never appears in tool schema**

### `scripts/create_agent.py`
- Added `project_connection_id` support for OAuth Identity Passthrough connections
- Added `OAUTH_CLIENT_ID` and `OAUTH_TENANT_ID` env var support

### `scripts/test_scope.py` (new)
- End-to-end test: initialize → tools/list → tools/call with Bearer token
- Verifies claims injection via `tool_whoami` and tenant-scoped `tool_list_todos`

### `scripts/test_invoke.py` (new)
- Foundry agent invocation test via the Responses API

## How It Works

1. **Foundry agent** connects to MCP server, calls `tools/list` (unauthenticated) — discovers 4 tools with clean schemas (no `tenant_id` parameter anywhere)
2. **User says** "Who am I?" — Foundry acquires OAuth token via connection, sends `tools/call` with `Authorization: Bearer <jwt>`
3. **Auth middleware** validates JWT against Entra ID JWKS, stores decoded claims: `scope["user_claims"] = {"tid": "...", "oid": "...", "preferred_username": "...", ...}`
4. **MCP SDK** wraps `scope` in a Starlette `Request`, threads it through `ServerMessageMetadata` → `RequestContext` → `Context`
5. **`tool_whoami`** reads `ctx.request_context.request.scope["user_claims"]` — returns tenant_id, user_id, username
6. **`tool_list_todos`** / **`tool_add_todo`** — automatically scoped to the authenticated tenant

## Verification

```bash
# Direct MCP protocol test (uses DEMO_BEARER_TOKEN)
$env:DEMO_BEARER_TOKEN = "demo-test-token-12345"
python scripts/test_scope.py

# Output:
# [4] tools/call tool_whoami (with Bearer): HTTP 200
#     whoami result: {
#       "authenticated": true,
#       "tenant_id": "tenant-abc-123",
#       "user_id": "demo-user",
#       "username": "demo@example.com",
#       "name": "Demo User"
#     }
```

Foundry Playground: Tested with real Entra ID JWT via OAuth Identity Passthrough connection. Container logs confirmed `scope has user_claims=True` on authenticated `tools/call`.

## Caller-Side Change

Remove the prompt injection from the code that invokes the Foundry agent:

```python
# AFTER — clean
effective_message = user_message
# tenant_id flows automatically through the OAuth token
```

## Environment Variables

| Variable | Purpose |
|----------|---------|
| `DEMO_BEARER_TOKEN` | Pre-shared token for testing (skips JWT validation) |
| `DEMO_TENANT_ID` | Tenant ID to use with the demo token (default: `demo-tenant`) |
| `FOUNDRY_MCP_CONNECTION_ID` | Foundry project connection ID for OAuth Identity Passthrough |

## Technical Notes

- **Why not `contextvars`?** The MCP SDK dispatches tool calls inside task groups created during lifespan startup. Python `contextvars` wouldn't propagate from the ASGI middleware to the tool handler. The ASGI scope approach works because the `Request` object (holding a reference to the scope dict) is threaded through `ServerMessageMetadata`, not via `contextvars`.
- **Why not FastMCP Lifespan Context?** Lifespan context is per-server, not per-request. It's initialized once at startup — unsuitable for per-request authenticated user data.
- **MCP SDK version**: Tested with MCP SDK 1.27.0. The `request_context.request` chain was introduced in 1.9+ via `ServerMessageMetadata.request_context`.
