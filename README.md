# MCP OAuth Passthrough Demo

Reproduces and fixes the Foundry agent + MCP server OAuth passthrough issue where `tools/list` returns an empty list when OAuth authentication is enabled.

## The Problem

When a Foundry agent connects to an MCP server via OAuth passthrough, the agent cannot discover any tools — the tools list comes back empty. The same agent works fine with no auth or API key auth.

### Root Cause

```
AGENT INIT TIME (no user session yet)          USER INVOCATION TIME

Foundry Platform                               User → "What's the weather?"
    │                                              │
    │ 1. Creates/updates agent                     ▼
    │ 2. Calls tools/list to index             Foundry Agent
    │    available tools                           │
    ▼                                              │ No tools were indexed!
MCP Server (OAuth strict)                          │
    │                                              ▼
    │ 3. No Bearer token!                       ❌ "I have no tools available"
    │    (no user invoked the agent yet)
    │
    ▼
    4. Returns 401 → Foundry sees: tools = []
```

**Key insight**: Tool discovery is a *platform-level* operation that happens at agent init time, but OAuth passthrough is *user-level* — there's no user token available until someone actually invokes the agent.

## The Solution

Allow `tools/list` (discovery) without authentication, while still requiring OAuth for `tools/call` (execution):

```
AGENT INIT TIME                                USER INVOCATION TIME

Foundry Platform                               User → "What's the weather?"
    │                                              │
    │ 1. Calls tools/list                          ▼
    ▼                                          Foundry Agent
MCP Server (oauth_fixed)                           │
    │                                              │ 3 tools indexed! ✅
    │ 2. tools/list → No auth needed               │ Calls tools/call
    │    (tool metadata is not sensitive)           │
    ▼                                              ▼
    Returns 3 tools ✅                         MCP Server
                                                   │
                                                   │ Validates OAuth token ✅
                                                   │ Executes get_weather
                                                   ▼
                                                 Returns result ✅
```

## Architecture

```
┌─────────────────────────────────────────────────────┐
│           Microsoft Entra ID (OAuth Server)         │
│  App Registration: mcp-oauth-demo-app               │
│  JWKS endpoint for JWT validation                   │
└──────────────────────┬──────────────────────────────┘
                       │ validate JWT
                       ▼
┌─────────────────────────────────────────────────────┐
│        Azure Container Apps Environment             │
│                                                     │
│  ┌──────────┐ ┌──────────┐ ┌─────────┐ ┌─────────┐│
│  │ no-auth  │ │ apikey   │ │oauth-bug│ │oauth-fix││
│  │ :8081    │ │ :8082    │ │ :8083   │ │ :8084   ││
│  │          │ │          │ │         │ │         ││
│  │ All open │ │x-api-key │ │JWT on   │ │JWT only ││
│  │          │ │ header   │ │ALL reqs │ │on call  ││
│  └──────────┘ └──────────┘ └─────────┘ └─────────┘│
│                                                     │
│  Each container runs:                               │
│    Python + FastAPI + MCP SDK                       │
│    3 tools: get_weather, list_todos, add_todo       │
│    Auth middleware configurable via AUTH_MODE        │
└─────────────────────────────────────────────────────┘
                       ▲
                       │ MCP Streamable HTTP
                       │
┌─────────────────────────────────────────────────────┐
│              Azure AI Foundry                       │
│                                                     │
│  Prompt Agent + MCPTool                             │
│    server_url: https://<container-app>/mcp          │
│    project_connection_id: (for apikey mode)         │
└─────────────────────────────────────────────────────┘
```

## Auth Modes

| `AUTH_MODE` | `initialize` | `tools/list` | `tools/call` | Foundry Result |
|---|---|---|---|---|
| `none` | open | open | open | Tools discovered ✅ |
| `apikey` | key | key | key | Tools discovered ✅ (via project connection) |
| `oauth` | JWT | JWT | JWT | **Empty tools list** ❌ (the bug) |
| `oauth_fixed` | open | open | JWT | **Tools discovered** ✅ (the fix) |

## Quick Start (Local)

### Prerequisites

- Docker and Docker Compose
- Python 3.12+

### 1. Start the MCP servers

```bash
cd mcp-server
docker compose up --build -d
```

This starts 4 instances on ports 8081-8084.

### 2. Verify with the test script

```bash
pip install httpx
python scripts/test_scenarios.py
```

Expected output:
```
  Scenario               tools/list      Status
  none                   3               OK
  apikey                 3               OK
  oauth (BUG)            0               EMPTY (BUG!)
  oauth_fixed (FIX)      3               OK
```

### 3. Test with MCP Inspector

```bash
npx @modelcontextprotocol/inspector
```

Connect to each endpoint to see the difference:
- `http://localhost:8081/mcp` → 3 tools (no auth)
- `http://localhost:8083/mcp` → 0 tools (oauth bug — 401 on tools/list)
- `http://localhost:8084/mcp` → 3 tools (oauth fixed)

## Deploy to Azure

### 1. Deploy infrastructure

```bash
cd infra
chmod +x deploy.sh
./deploy.sh
```

This creates:
- Resource group with Azure Container Registry
- Entra ID app registration with `user_impersonation` scope
- 4 Container App instances (one per auth mode)

### 2. Create Foundry Agent

```bash
# Set environment
export AZURE_AI_PROJECT_ENDPOINT=https://<your-project>.services.ai.azure.com/api
export MCP_SERVER_URL_OAUTH_FIXED=https://mcp-demo-oauth-fixed.<region>.azurecontainerapps.io/mcp

# Create agent with the fixed auth mode
pip install azure-ai-projects azure-identity
python scripts/create_agent.py --auth-mode oauth_fixed
```

### 3. Reproduce the bug

```bash
# Create agent pointing to the broken oauth server
export MCP_SERVER_URL_OAUTH_BUG=https://mcp-demo-oauth-bug.<region>.azurecontainerapps.io/mcp
python scripts/create_agent.py --auth-mode oauth
# Output: "WARNING: No MCP tools discovered!"
```

## Project Structure

```
MCP-OAuth-Demo/
├── mcp-server/
│   ├── app.py              # FastAPI + MCP server + RFC 9728 metadata
│   ├── tools.py            # 3 demo tools (weather, todos)
│   ├── auth.py             # 4-mode auth middleware
│   ├── requirements.txt    # Python dependencies
│   ├── Dockerfile          # Container image
│   └── docker-compose.yml  # 4 service variants
├── scripts/
│   ├── create_agent.py     # Create Foundry agent (configurable auth mode)
│   └── test_scenarios.py   # Test all scenarios, show comparison table
├── infra/
│   ├── deploy.sh           # Deploy to Azure Container Apps + Entra ID setup
│   └── setup-env.sh        # Generate .env file
├── .env.example            # Template environment variables
└── README.md               # This file
```

## Key Files

- **[mcp-server/auth.py](mcp-server/auth.py)** — The core of the demo. Contains the 4 auth modes including the buggy `oauth` mode and the fixed `oauth_fixed` mode.
- **[mcp-server/app.py](mcp-server/app.py)** — MCP server setup with FastAPI, tool registration, and RFC 9728 metadata endpoint.
- **[scripts/test_scenarios.py](scripts/test_scenarios.py)** — Automated test runner that hits all 4 server instances and produces a comparison table.

## Cleanup

```bash
# Local
cd mcp-server && docker compose down

# Azure
az group delete --name mcp-oauth-demo-rg --yes
```
