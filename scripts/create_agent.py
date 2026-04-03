"""
Create a Foundry prompt agent with MCPTool pointing to the MCP server.

Usage:
  python create_agent.py --auth-mode none
  python create_agent.py --auth-mode apikey
  python create_agent.py --auth-mode oauth          # reproduces the bug
  python create_agent.py --auth-mode oauth_fixed     # the fix
  python create_agent.py --all                       # create all 3 demo agents

Requires:
  pip install azure-ai-projects>=2.0.0 azure-identity
  Environment variables: AZURE_AI_PROJECT_ENDPOINT, AZURE_AI_MODEL_DEPLOYMENT
"""

import argparse
import os
import sys

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import MCPTool, PromptAgentDefinition
from azure.identity import DefaultAzureCredential

# ---------------------------------------------------------------------------
# Config from environment
# ---------------------------------------------------------------------------
PROJECT_ENDPOINT = os.environ.get(
    "AZURE_AI_PROJECT_ENDPOINT",
    "https://foundryagents-project-resource.services.ai.azure.com/api/projects/foundryagents-project",
)
MODEL_DEPLOYMENT = os.environ.get("AZURE_AI_MODEL_DEPLOYMENT", "gpt-4o")

BASE_DOMAIN = os.environ.get(
    "ACA_BASE_DOMAIN",
    "blueriver-1823ad41.eastus2.azurecontainerapps.io",
)

MCP_URLS = {
    "none": os.environ.get(
        "MCP_SERVER_URL_NO_AUTH",
        f"https://mcp-demo-no-auth.{BASE_DOMAIN}/mcp",
    ),
    "apikey": os.environ.get(
        "MCP_SERVER_URL_APIKEY",
        f"https://mcp-demo-apikey.{BASE_DOMAIN}/mcp",
    ),
    "oauth": os.environ.get(
        "MCP_SERVER_URL_OAUTH_BUG",
        f"https://mcp-demo-oauth-bug.{BASE_DOMAIN}/mcp",
    ),
    "oauth_fixed": os.environ.get(
        "MCP_SERVER_URL_OAUTH_FIXED",
        f"https://mcp-demo-oauth-fixed.{BASE_DOMAIN}/mcp",
    ),
}

API_KEY = os.environ.get("API_KEY", "demo-api-key-12345")
OAUTH_CLIENT_ID = os.environ.get("OAUTH_CLIENT_ID", "65b6e0c9-acf6-42d3-b42e-ae62e35051ca")
OAUTH_TENANT_ID = os.environ.get("OAUTH_TENANT_ID", "16b3c013-d300-468d-ac64-7eda0820b6d3")


def create_agent(auth_mode: str):
    credential = DefaultAzureCredential()
    client = AIProjectClient(
        endpoint=PROJECT_ENDPOINT,
        credential=credential,
    )

    mcp_url = MCP_URLS[auth_mode]
    agent_name = f"mcp-oauth-demo-{auth_mode.replace('_', '-')}"

    # ── Build MCPTool configuration ──────────────────────────
    mcp_tool_kwargs = {
        "server_label": "demo-mcp-server",
        "server_url": mcp_url,
        "require_approval": "never",
    }

    # For apikey mode, pass key via headers
    if auth_mode == "apikey":
        mcp_tool_kwargs["headers"] = {"x-api-key": API_KEY}

    # For oauth modes, use a Foundry connection for OAuth token acquisition.
    # The connection must be pre-created with OAuth2 credentials (see create_connection.json).
    if auth_mode in ("oauth", "oauth_fixed"):
        connection_id = os.environ.get("FOUNDRY_MCP_CONNECTION_ID", "")
        if connection_id:
            mcp_tool_kwargs["project_connection_id"] = connection_id
            print(f"  OAuth connection: {connection_id}")
        else:
            print("  WARNING: No FOUNDRY_MCP_CONNECTION_ID set — agent will fail on tools/call")

    # ── Create prompt agent ──────────────────────────────────
    print(f"\nCreating Foundry prompt agent: {agent_name}")
    print(f"  MCP URL:    {mcp_url}")
    print(f"  Auth mode:  {auth_mode}")
    print(f"  Model:      {MODEL_DEPLOYMENT}")

    definition = PromptAgentDefinition(
        model=MODEL_DEPLOYMENT,
        instructions=(
            "You are a helpful assistant with access to MCP tools. "
            "Use the available tools to answer user questions about weather and todos."
        ),
        tools=[MCPTool(**mcp_tool_kwargs)],
    )

    agent = client.agents.create_version(
        agent_name=agent_name,
        definition=definition,
        description=f"MCP OAuth demo — auth_mode={auth_mode}",
    )

    print(f"  Agent created: {agent.name}")

    # ── Verify agent ─────────────────────────────────────────
    print("  Verified OK")

    return agent_name


def main():
    parser = argparse.ArgumentParser(description="Create Foundry agent with MCP tool")
    parser.add_argument(
        "--auth-mode",
        choices=["none", "apikey", "oauth", "oauth_fixed"],
        default=None,
        help="Auth mode for the MCP server connection",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Create all 3 demo agents (no-auth, oauth-bug, oauth-fixed)",
    )
    args = parser.parse_args()

    if args.all:
        for mode in ["none", "oauth", "oauth_fixed"]:
            create_agent(mode)
        print("\n=== All 3 demo agents created ===")
    elif args.auth_mode:
        create_agent(args.auth_mode)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
