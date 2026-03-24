"""Quick inline test of tools/list on all 4 MCP server instances."""
import json
import urllib.request


def mcp_post(url, body, headers=None):
    """POST to MCP server, handling both JSON and SSE responses."""
    h = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if headers:
        h.update(headers)
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            content_type = resp.headers.get("Content-Type", "")
            session_id = resp.headers.get("Mcp-Session-Id", "")
            raw = resp.read().decode()

            if "text/event-stream" in content_type:
                # Parse SSE: find the last 'data:' line with JSON
                json_resp = None
                for line in raw.split("\n"):
                    if line.startswith("data: "):
                        try:
                            json_resp = json.loads(line[6:])
                        except json.JSONDecodeError:
                            pass
                return resp.status, json_resp or {}, session_id
            else:
                return resp.status, json.loads(raw), session_id
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), ""


def test_tools_list(port, label, extra_headers=None):
    url = "http://localhost:%d/mcp" % port

    # Step 1: initialize
    init_body = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1.0"}
        }
    }
    status, resp, session_id = mcp_post(url, init_body, extra_headers)
    if status != 200:
        print("  [%s] initialize FAILED: HTTP %d — %s" % (label, status, str(resp)[:100]))
        return

    print("  [%s] initialize OK (session=%s)" % (label, session_id[:16] + "..." if len(session_id) > 16 else session_id))

    # Step 2: Send initialized notification (required by MCP protocol)
    notif_body = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    notif_headers = dict(extra_headers or {})
    if session_id:
        notif_headers["Mcp-Session-Id"] = session_id
    try:
        mcp_post(url, notif_body, notif_headers)
    except Exception:
        pass  # Notifications return 202 with empty body

    # Step 3: tools/list
    tools_body = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
    h = dict(extra_headers or {})
    if session_id:
        h["Mcp-Session-Id"] = session_id
    status, resp, _ = mcp_post(url, tools_body, h)
    if status != 200:
        print("  [%s] tools/list FAILED: HTTP %d — %s" % (label, status, str(resp)[:100]))
        return

    tools = resp.get("result", {}).get("tools", []) if isinstance(resp, dict) else []
    names = [t["name"] for t in tools]
    print("  [%s] tools/list: %d tools → %s" % (label, len(tools), names))


print("=" * 50)
print("MCP tools/list test — Bug vs Fix")
print("=" * 50)

test_tools_list(8081, "no-auth")
test_tools_list(8082, "apikey", {"x-api-key": "demo-api-key-12345"})
test_tools_list(8083, "oauth-BUG")    # No token → should fail
test_tools_list(8084, "oauth-FIX")    # No token → should work for discovery
