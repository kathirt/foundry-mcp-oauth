"""Quick local verification that scope-based claims injection works E2E."""
import json
import urllib.request
import sys
import os


BASE_URL = os.environ.get("MCP_URL", "https://mcp-demo-oauth-fixed.blueriver-1823ad41.eastus2.azurecontainerapps.io")
DEMO_TOKEN = os.environ.get("DEMO_BEARER_TOKEN", "demo-token-12345")


def mcp_post(url, body, headers=None):
    h = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if headers:
        h.update(headers)
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            ct = resp.headers.get("Content-Type", "")
            sid = resp.headers.get("Mcp-Session-Id", "")
            raw = resp.read().decode()
            if not raw.strip():
                return resp.status, {}, sid
            if "text/event-stream" in ct:
                result = None
                for line in raw.split("\n"):
                    if line.startswith("data: "):
                        try:
                            result = json.loads(line[6:])
                        except json.JSONDecodeError:
                            pass
                return resp.status, result or {}, sid
            else:
                return resp.status, json.loads(raw), sid
    except urllib.error.HTTPError as e:
        body_text = e.read().decode()
        return e.code, body_text, ""


url = f"{BASE_URL}/mcp"
print(f"Testing against: {url}")
print(f"Demo token: {DEMO_TOKEN}\n")

# Step 1: Initialize (no auth needed)
init_body = {
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "scope-test", "version": "1.0"}
    }
}
status, resp, session_id = mcp_post(url, init_body)
print(f"[1] initialize: HTTP {status}")
if status != 200:
    print(f"    FAILED: {str(resp)[:200]}")
    sys.exit(1)
print(f"    session_id: {session_id[:24]}...")

# Step 2: Notify initialized
notif_body = {"jsonrpc": "2.0", "method": "notifications/initialized"}
notif_headers = {}
if session_id:
    notif_headers["Mcp-Session-Id"] = session_id
status, resp, _ = mcp_post(url, notif_body, notif_headers)
print(f"[2] notifications/initialized: HTTP {status}")

# Step 3: tools/list (no auth needed for oauth_fixed)
list_body = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
list_headers = {}
if session_id:
    list_headers["Mcp-Session-Id"] = session_id
status, resp, _ = mcp_post(url, list_body, list_headers)
print(f"[3] tools/list: HTTP {status}")
if status == 200 and isinstance(resp, dict) and "result" in resp:
    tools = resp["result"].get("tools", [])
    print(f"    Found {len(tools)} tools: {[t['name'] for t in tools]}")
else:
    print(f"    Response: {str(resp)[:300]}")

# Step 4: tools/call tool_whoami WITH Bearer token
call_body = {
    "jsonrpc": "2.0", "id": 3, "method": "tools/call",
    "params": {"name": "tool_whoami", "arguments": {}}
}
call_headers = {
    "Authorization": f"Bearer {DEMO_TOKEN}",
}
if session_id:
    call_headers["Mcp-Session-Id"] = session_id
status, resp, _ = mcp_post(url, call_body, call_headers)
print(f"[4] tools/call tool_whoami (with Bearer): HTTP {status}")
if status == 200 and isinstance(resp, dict):
    result = resp.get("result", {})
    content = result.get("content", [])
    for item in content:
        if item.get("type") == "text":
            parsed = json.loads(item["text"])
            print(f"    whoami result: {json.dumps(parsed, indent=2)}")
else:
    print(f"    Response: {str(resp)[:300]}")

# Step 5: tools/call tool_list_todos WITH Bearer token
call_body = {
    "jsonrpc": "2.0", "id": 4, "method": "tools/call",
    "params": {"name": "tool_list_todos", "arguments": {}}
}
status, resp, _ = mcp_post(url, call_body, call_headers)
print(f"[5] tools/call tool_list_todos (with Bearer): HTTP {status}")
if status == 200 and isinstance(resp, dict):
    result = resp.get("result", {})
    content = result.get("content", [])
    for item in content:
        if item.get("type") == "text":
            parsed = json.loads(item["text"])
            print(f"    todos: {json.dumps(parsed, indent=2)}")
else:
    print(f"    Response: {str(resp)[:300]}")
