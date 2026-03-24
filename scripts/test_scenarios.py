"""
Test all MCP server auth scenarios by sending tools/list and tools/call requests.
Shows the bug (oauth mode) and the fix (oauth_fixed mode) side by side.

Usage:
  # Start docker-compose first:
  #   cd mcp-server && docker-compose up --build -d
  # Then run:
  python test_scenarios.py
  # Optionally with a real OAuth token:
  python test_scenarios.py --token <your-jwt-token>
"""

import argparse
import json
import sys

import httpx

# ── MCP server endpoints ──────────────────────────────────
SCENARIOS = {
    "none": {
        "url": "http://localhost:8081/mcp",
        "headers": {},
        "description": "No auth — should always work",
    },
    "apikey": {
        "url": "http://localhost:8082/mcp",
        "headers": {"x-api-key": "demo-api-key-12345"},
        "description": "API key auth — should always work",
    },
    "oauth (BUG)": {
        "url": "http://localhost:8083/mcp",
        "headers": {},  # No token — simulates Foundry at agent init time
        "description": "OAuth strict, NO token — reproduces empty tools list",
    },
    "oauth_fixed (FIX)": {
        "url": "http://localhost:8084/mcp",
        "headers": {},  # No token — but discovery is allowed
        "description": "OAuth fixed, NO token — discovery works, execution blocked",
    },
}


def mcp_request(method: str, params: dict = None) -> dict:
    """Build an MCP JSON-RPC request."""
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params or {},
    }


def send_mcp(url: str, headers: dict, request_body: dict, timeout: float = 10.0) -> dict:
    """Send an MCP request and return the response."""
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    h.update(headers)
    try:
        # First, send initialize
        init_req = mcp_request("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "test-client", "version": "1.0.0"},
        })
        resp = httpx.post(url, json=init_req, headers=h, timeout=timeout)
        if resp.status_code != 200:
            return {"error": f"initialize failed: HTTP {resp.status_code}", "body": resp.text}

        # Parse response (may be SSE)
        init_result = _parse_mcp_response(resp)

        # Extract session ID from response headers if present
        session_headers = {}
        session_id = resp.headers.get("mcp-session-id")
        if session_id:
            session_headers["mcp-session-id"] = session_id

        # Send initialized notification
        notif = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        notif_h = dict(h)
        notif_h.update(session_headers)
        try:
            httpx.post(url, json=notif, headers=notif_h, timeout=timeout)
        except Exception:
            pass

        # Now send the actual request
        h.update(session_headers)
        resp = httpx.post(url, json=request_body, headers=h, timeout=timeout)

        if resp.status_code == 401:
            return {"error": f"HTTP 401 Unauthorized", "body": resp.text}
        if resp.status_code != 200:
            return {"error": f"HTTP {resp.status_code}", "body": resp.text}

        return _parse_mcp_response(resp)
    except httpx.ConnectError:
        return {"error": "Connection refused — is docker-compose running?"}
    except Exception as e:
        return {"error": str(e)}


def _parse_mcp_response(resp) -> dict:
    """Parse an MCP response — handles both JSON and SSE."""
    content_type = resp.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        json_resp = {}
        for line in resp.text.split("\n"):
            if line.startswith("data: "):
                try:
                    json_resp = json.loads(line[6:])
                except json.JSONDecodeError:
                    pass
        return json_resp
    return resp.json()


def test_scenario(name: str, config: dict, oauth_token: str = None):
    """Test tools/list and tools/call for a scenario."""
    print(f"\n{'='*60}")
    print(f"  Scenario: {name}")
    print(f"  {config['description']}")
    print(f"{'='*60}")

    headers = dict(config["headers"])
    url = config["url"]

    # ── Test 1: tools/list (discovery) ────────────────────
    print("\n  [1] tools/list (discovery):")
    tools_list_req = mcp_request("tools/list")
    result = send_mcp(url, headers, tools_list_req)

    if "error" in result and isinstance(result["error"], str):
        print(f"      RESULT: FAILED — {result['error']}")
        tools_found = 0
    else:
        tools = result.get("result", {}).get("tools", [])
        tools_found = len(tools)
        if tools_found > 0:
            print(f"      RESULT: SUCCESS — {tools_found} tools found")
            for t in tools:
                print(f"        - {t['name']}: {t.get('description', '')[:60]}")
        else:
            print(f"      RESULT: EMPTY LIST — 0 tools (this is the bug!)")

    # ── Test 2: tools/call (execution) ────────────────────
    print("\n  [2] tools/call (execution):")
    # Use oauth token if provided for execution test
    exec_headers = dict(headers)
    if oauth_token and "oauth" in name.lower():
        exec_headers["Authorization"] = f"Bearer {oauth_token}"

    tools_call_req = mcp_request("tools/call", {
        "name": "tool_get_weather",
        "arguments": {"city": "Seattle"},
    })
    result = send_mcp(url, exec_headers, tools_call_req)

    if "error" in result and isinstance(result["error"], str):
        if "401" in result["error"] and "fixed" in name.lower():
            print(f"      RESULT: CORRECTLY BLOCKED — {result['error']}")
            print(f"      (OAuth token required for execution — this is expected!)")
        else:
            print(f"      RESULT: FAILED — {result['error']}")
    else:
        content = result.get("result", {}).get("content", [])
        if content:
            print(f"      RESULT: SUCCESS — tool executed")
            print(f"      Response: {json.dumps(content[0].get('text', ''), indent=2)[:200]}")
        else:
            print(f"      RESULT: {json.dumps(result, indent=2)[:200]}")

    return tools_found


def main():
    parser = argparse.ArgumentParser(description="Test MCP server auth scenarios")
    parser.add_argument("--token", help="OAuth Bearer token for execution tests", default=None)
    args = parser.parse_args()

    print("=" * 60)
    print("  MCP OAuth Passthrough Demo — Scenario Test Runner")
    print("=" * 60)
    print("\nTesting 4 auth modes to demonstrate the bug and the fix...")
    print("Make sure docker-compose is running: cd mcp-server && docker-compose up --build -d")

    results = {}
    for name, config in SCENARIOS.items():
        tools_found = test_scenario(name, config, args.token)
        results[name] = tools_found

    # ── Summary table ─────────────────────────────────────
    print(f"\n{'='*60}")
    print("  SUMMARY")
    print(f"{'='*60}")
    print(f"  {'Scenario':<25} {'tools/list':<15} {'Status'}")
    print(f"  {'-'*25} {'-'*15} {'-'*20}")
    for name, count in results.items():
        status = "OK" if count > 0 else "EMPTY (BUG!)" if "BUG" in name else "EMPTY"
        print(f"  {name:<25} {count:<15} {status}")

    print(f"\n  Key takeaway:")
    print(f"  - 'oauth (BUG)' returns 0 tools because tools/list requires a JWT")
    print(f"    that doesn't exist at agent init time.")
    print(f"  - 'oauth_fixed (FIX)' returns all tools because tools/list is open,")
    print(f"    while tools/call still requires OAuth for security.")


if __name__ == "__main__":
    main()
