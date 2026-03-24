"""
Web UI backend — proxies MCP requests to Azure Container Apps endpoints.

Usage:
    pip install flask
    python web-ui/app.py
    # Open http://localhost:5050
"""

import json
import ssl
import os
import urllib.request
from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__, static_folder="static")

BASE = os.environ.get(
    "ACA_BASE_DOMAIN",
    "blueriver-1823ad41.eastus2.azurecontainerapps.io",
)

SERVERS = {
    "no-auth": {
        "host": f"mcp-demo-no-auth.{BASE}",
        "label": "No Auth",
        "auth_mode": "none",
        "description": "Open access — baseline. No authentication required.",
        "extra_headers": {},
    },
    "apikey": {
        "host": f"mcp-demo-apikey.{BASE}",
        "label": "API Key",
        "auth_mode": "apikey",
        "description": "API key validated via x-api-key header.",
        "extra_headers": {"x-api-key": "demo-api-key-12345"},
    },
    "oauth-bug": {
        "host": f"mcp-demo-oauth-bug.{BASE}",
        "label": "OAuth Strict (BUG)",
        "auth_mode": "oauth",
        "description": "JWT required on ALL requests — reproduces the empty tools list bug.",
        "extra_headers": {},
    },
    "oauth-fixed": {
        "host": f"mcp-demo-oauth-fixed.{BASE}",
        "label": "OAuth Fixed (FIX)",
        "auth_mode": "oauth_fixed",
        "description": "Discovery open, execution protected — the solution.",
        "extra_headers": {},
    },
}

_ssl_ctx = ssl.create_default_context()

# Track sessions per server
_sessions: dict[str, str] = {}


def _mcp_post(url, body, headers=None):
    """Send a JSON-RPC request to an MCP server."""
    h = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if headers:
        h.update(headers)
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15, context=_ssl_ctx) as resp:
            ct = resp.headers.get("Content-Type", "")
            session_id = resp.headers.get("Mcp-Session-Id", "")
            raw = resp.read().decode()
            if "text/event-stream" in ct:
                json_resp = {}
                for line in raw.split("\n"):
                    if line.startswith("data: "):
                        try:
                            json_resp = json.loads(line[6:])
                        except json.JSONDecodeError:
                            pass
                return {"status": resp.status, "body": json_resp, "session_id": session_id}
            return {"status": resp.status, "body": json.loads(raw), "session_id": session_id}
    except urllib.error.HTTPError as e:
        body_text = e.read().decode()
        try:
            body_json = json.loads(body_text)
        except Exception:
            body_json = {"raw": body_text}
        return {"status": e.code, "body": body_json, "session_id": ""}
    except Exception as e:
        return {"status": 0, "body": {"error": str(e)}, "session_id": ""}


# ── API routes ────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/api/servers")
def list_servers():
    return jsonify(
        {
            key: {
                "label": s["label"],
                "auth_mode": s["auth_mode"],
                "description": s["description"],
                "url": f"https://{s['host']}/mcp",
            }
            for key, s in SERVERS.items()
        }
    )


@app.route("/api/test/<server_key>", methods=["POST"])
def test_server(server_key):
    """Run the full MCP handshake: initialize → notifications/initialized → tools/list."""
    if server_key not in SERVERS:
        return jsonify({"error": f"Unknown server: {server_key}"}), 404

    srv = SERVERS[server_key]
    url = f"https://{srv['host']}/mcp"
    headers = dict(srv["extra_headers"])
    steps = []

    # Step 1: initialize
    init_body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "demo-web-ui", "version": "1.0"},
        },
    }
    result = _mcp_post(url, init_body, headers)
    steps.append({
        "step": "initialize",
        "status": result["status"],
        "response": result["body"],
    })

    if result["status"] != 200:
        return jsonify({"server": server_key, "steps": steps, "tools": [], "success": False})

    session_id = result["session_id"]
    _sessions[server_key] = session_id

    # Step 2: notifications/initialized
    notif_headers = dict(headers)
    if session_id:
        notif_headers["Mcp-Session-Id"] = session_id
    notif_body = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    _mcp_post(url, notif_body, notif_headers)
    steps.append({"step": "notifications/initialized", "status": 202, "response": {}})

    # Step 3: tools/list
    tools_headers = dict(headers)
    if session_id:
        tools_headers["Mcp-Session-Id"] = session_id
    tools_body = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
    result = _mcp_post(url, tools_body, tools_headers)
    steps.append({
        "step": "tools/list",
        "status": result["status"],
        "response": result["body"],
    })

    tools = []
    if result["status"] == 200 and isinstance(result["body"], dict):
        tools = result["body"].get("result", {}).get("tools", [])

    return jsonify({
        "server": server_key,
        "steps": steps,
        "tools": tools,
        "success": result["status"] == 200 and len(tools) > 0,
    })


@app.route("/api/call/<server_key>", methods=["POST"])
def call_tool(server_key):
    """Call a tool on an MCP server (requires existing session)."""
    if server_key not in SERVERS:
        return jsonify({"error": f"Unknown server: {server_key}"}), 404

    srv = SERVERS[server_key]
    url = f"https://{srv['host']}/mcp"
    headers = dict(srv["extra_headers"])

    session_id = _sessions.get(server_key, "")
    if session_id:
        headers["Mcp-Session-Id"] = session_id

    req_data = request.get_json()
    tool_name = req_data.get("tool", "tool_get_weather")
    arguments = req_data.get("arguments", {"city": "Seattle"})

    call_body = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }
    result = _mcp_post(url, call_body, headers)
    return jsonify({
        "server": server_key,
        "tool": tool_name,
        "status": result["status"],
        "response": result["body"],
    })


@app.route("/api/test-all", methods=["POST"])
def test_all():
    """Run the MCP handshake on all 4 servers and return comparison results."""
    results = {}
    for key in SERVERS:
        srv = SERVERS[key]
        url = f"https://{srv['host']}/mcp"
        headers = dict(srv["extra_headers"])

        # initialize
        init_body = {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "demo-web-ui", "version": "1.0"},
            },
        }
        init_result = _mcp_post(url, init_body, headers)
        if init_result["status"] != 200:
            results[key] = {
                "label": srv["label"],
                "init_status": init_result["status"],
                "init_error": init_result["body"],
                "tools_count": 0,
                "tools": [],
                "success": False,
            }
            continue

        session_id = init_result["session_id"]
        _sessions[key] = session_id
        h = dict(headers)
        if session_id:
            h["Mcp-Session-Id"] = session_id

        # notifications/initialized
        _mcp_post(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, h)

        # tools/list
        tools_result = _mcp_post(
            url,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            h,
        )
        tools = []
        if tools_result["status"] == 200 and isinstance(tools_result["body"], dict):
            tools = tools_result["body"].get("result", {}).get("tools", [])

        results[key] = {
            "label": srv["label"],
            "init_status": init_result["status"],
            "tools_count": len(tools),
            "tools": tools,
            "success": len(tools) > 0,
        }

    return jsonify(results)


if __name__ == "__main__":
    port = int(os.environ.get("WEB_PORT", "5050"))
    print(f"Starting demo web UI on http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=True)
