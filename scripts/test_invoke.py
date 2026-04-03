"""Invoke the Foundry agent to test the whoami + todos tools with OAuth context."""
import json
import os

from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential

PROJECT_ENDPOINT = os.environ.get(
    "AZURE_AI_PROJECT_ENDPOINT",
    "https://foundryagents-project-resource.services.ai.azure.com/api/projects/foundryagents-project",
)
AGENT_NAME = os.environ.get("AGENT_NAME", "mcp-oauth-demo-oauth-fixed")

client = AIProjectClient(endpoint=PROJECT_ENDPOINT, credential=DefaultAzureCredential())
oai = client.get_openai_client()


def invoke(message: str, previous_response_id: str | None = None):
    """Send a message to the agent and print the response."""
    print(f"\n{'='*60}")
    print(f"USER: {message}")
    print("=" * 60)

    kwargs = {
        "model": "gpt-4o",
        "input": message,
        "extra_body": {
            "agent_reference": {
                "type": "agent_reference",
                "name": AGENT_NAME,
            },
        },
    }
    if previous_response_id:
        kwargs["extra_body"]["previous_response_id"] = previous_response_id

    response = oai.responses.create(**kwargs)

    for item in response.output:
        item_type = getattr(item, "type", "unknown")
        if item_type == "message":
            for c in item.content:
                text = getattr(c, "text", None)
                if text:
                    print(f"AGENT: {text}")
        elif item_type == "mcp_call":
            print(f"  [MCP CALL] {getattr(item, 'name', '?')}({getattr(item, 'arguments', '')})")
        elif item_type == "mcp_call_output":
            print(f"  [MCP RESULT] {getattr(item, 'output', '')[:300]}")
        else:
            print(f"  [{item_type}] {str(item)[:200]}")

    return response.id


# --- Test 1: whoami ---
rid = invoke("Who am I? Use the tool_whoami tool to find out.")

# --- Test 2: list todos ---
rid = invoke("List my todos.", rid)

# --- Test 3: add a todo ---
rid = invoke("Add a todo: 'Test tenant isolation with contextvar'", rid)

# --- Test 4: list again to confirm ---
rid = invoke("List my todos again to confirm the new one is there.", rid)

print("\n\nDone!")
