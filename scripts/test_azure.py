"""Test MCP protocol against Azure Container Apps endpoints."""
import json
import ssl
import urllib.request

ctx = ssl.create_default_context()
BASE = "blueriver-1823ad41.eastus2.azurecontainerapps.io"


def mcp_post(url, body, headers=None):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, json.dumps(body).encode(), h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
            ct = resp.headers.get("Content-Type", "")
            sid = resp.headers.get("Mcp-Session-Id", "")
            raw = resp.read().decode()
            if "text/event-stream" in ct:
                for line in raw.split("\n"):
                    if line.startswith("data: "):
                        try:
                            return resp.status, json.loads(line[6:]), sid
                        except Exception:
                            pass
                return resp.status, {}, sid
            return resp.status, json.loads(raw), sid
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), ""


def test(name, host, extra=None):
    url = "https://%s/mcp" % host
    init_body = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1.0"},
        },
    }
    s, r, sid = mcp_post(url, init_body, extra)
    if s != 200:
        print("  [%s] initialize FAILED: HTTP %d — %s" % (name, s, str(r)[:80]))
        return
    print("  [%s] initialize OK (session=%s...)" % (name, sid[:16]))

    h2 = dict(extra or {})
    if sid:
        h2["Mcp-Session-Id"] = sid
    try:
        mcp_post(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, h2)
    except Exception:
        pass

    s, r, _ = mcp_post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, h2)
    if s != 200:
        print("  [%s] tools/list FAILED: HTTP %d — %s" % (name, s, str(r)[:80]))
        return

    tools = r.get("result", {}).get("tools", []) if isinstance(r, dict) else []
    names = [t["name"] for t in tools]
    print("  [%s] tools/list: %d tools -> %s" % (name, len(tools), names))


print("=" * 55)
print("  Azure MCP Endpoints — Bug vs Fix")
print("=" * 55)
test("no-auth", "mcp-demo-no-auth.%s" % BASE)
test("apikey", "mcp-demo-apikey.%s" % BASE, {"x-api-key": "demo-api-key-12345"})
test("oauth-BUG", "mcp-demo-oauth-bug.%s" % BASE)
test("oauth-FIX", "mcp-demo-oauth-fixed.%s" % BASE)
