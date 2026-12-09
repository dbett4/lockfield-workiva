"""Zero-dependency MCP JSON-RPC 2.0 server (stdio + Streamable HTTP) for Lockfield for Workiva 1.2.0."""

from __future__ import annotations

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from . import __version__
from .engine import COMPOUND_TOOLS, dispatch_tool

SERVER_INFO = {"name": "lockfield-workiva", "version": __version__}
PROTOCOL_VERSION = "2025-03-26"


def list_tools_payload() -> list[dict[str, Any]]:
    return [
        {
            "name": t["name"],
            "title": t["title"],
            "description": t["description"],
            "inputSchema": t["inputSchema"],
            "annotations": t["annotations"],
        }
        for t in COMPOUND_TOOLS
    ]


def handle_jsonrpc(req: Any) -> dict[str, Any] | None:
    """Process one MCP JSON-RPC 2.0 message."""
    if not isinstance(req, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request: JSON-RPC payload must be an object"},
        }
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params")
    if params is None:
        params = {}
    elif not isinstance(params, dict):
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32602, "message": "Invalid params: expected JSON object"},
        }

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": list_tools_payload()}}
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        try:
            output = dispatch_tool(str(name), arguments)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(output, indent=2, sort_keys=True)}],
                    "structuredContent": output,
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)})}],
                    "isError": True,
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio() -> int:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
        else:
            resp = handle_jsonrpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
    return 0


def serve_http(host: str, port: int) -> int:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept, Mcp-Session-Id")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._send(200, {"status": "ok", "server": SERVER_INFO, "tool_count": len(COMPOUND_TOOLS)})
            elif self.path == "/.well-known/mcp.json":
                self._send(200, {
                    "name": "Lockfield for Workiva",
                    "version": __version__,
                    "endpoint": "/mcp",
                    "auth": "none",
                    "stateless": True,
                    "tools": [t["name"] for t in COMPOUND_TOOLS],
                })
            else:
                self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/mcp":
                self._send(404, {"error": "not_found"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(min(length, 2_000_000))
            try:
                req = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}})
                return
            resp = handle_jsonrpc(req)
            self._send(200, resp or {"jsonrpc": "2.0", "result": {}})

        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

    server = ThreadingHTTPServer((host, port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lockfield for Workiva 1.2.0 MCP server")
    parser.add_argument("--http", action="store_true", help="Serve Streamable HTTP on /mcp instead of stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args(argv)
    return serve_http(args.host, args.port) if args.http else serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
