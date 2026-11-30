"""Expose JARVIS's local tools to Claude Code as an MCP server.

When CLAUDE_BACKEND = "claude_code", the brain is the `claude` CLI running on
your Claude subscription instead of the raw API. Claude Code cannot import
Python functions, but it can talk to an MCP server, so this file serves the
tools/ registry over MCP's streamable HTTP transport on 127.0.0.1.

Why HTTP inside this process rather than a stdio server Claude Code spawns:
a spawned server would be a separate, short-lived process. Timers would die
when it exited, the remember tool would write to a different copy of the
profile, and the Discord confirmation state would be lost between turns.
Serving from inside JARVIS keeps every tool running in the same process it
always has.

Tool calls do not run on the HTTP thread either. They are handed to whichever
thread is inside Agent.respond(), so tools that use COM (volume, audio output)
or other thread-sensitive APIs see exactly the thread they used to.

Security: binds to 127.0.0.1 only, on a random port, and every request needs
a random bearer token that exists only in memory and in the MCP config file
under .claude_code/ (gitignored).
"""

import json
import queue
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import tools

SERVER_NAME = "jarvis"
PROTOCOL_VERSION = "2025-06-18"

# How long a tool call may take before Claude is told it timed out. Generous,
# because some tools wait on a person (Discord confirmation) or on an app
# that is slow to launch.
TOOL_TIMEOUT_S = 120


def _schema_for_mcp(schema: dict) -> dict:
    return {
        "name": schema["name"],
        "description": schema.get("description", ""),
        "inputSchema": schema.get("input_schema") or {"type": "object", "properties": {}},
    }


def _content_for_mcp(output) -> list[dict]:
    """Translate a tool's return value into MCP content blocks.

    Tools return either a string or a list of Anthropic content blocks (that
    is how look_at_screen returns a screenshot). MCP's image block has a
    flatter shape than Anthropic's, so images are reshaped here.
    """
    if not isinstance(output, list):
        return [{"type": "text", "text": str(output)}]

    blocks = []
    for block in output:
        if not isinstance(block, dict):
            blocks.append({"type": "text", "text": str(block)})
        elif block.get("type") == "image":
            source = block.get("source", {})
            blocks.append({
                "type": "image",
                "data": source.get("data", ""),
                "mimeType": source.get("media_type", "image/png"),
            })
        elif block.get("type") == "text":
            blocks.append({"type": "text", "text": block.get("text", "")})
        else:
            blocks.append({"type": "text", "text": json.dumps(block)})
    return blocks


def summarize(output) -> str:
    """One-line transcript version of a tool result; never emits base64."""
    if isinstance(output, list):
        return ", ".join(
            b.get("text", "") if b.get("type") == "text" else f"[{b.get('type')}]"
            for b in output if isinstance(b, dict)
        )
    return str(output)


class ToolBridge:
    """A tiny MCP server. One per process; see get_bridge()."""

    def __init__(self):
        self.token = secrets.token_urlsafe(32)
        # Agent.respond() points this at its event queue for the duration of
        # a turn. Tool calls are posted there and executed on that thread.
        self.active_queue: queue.Queue | None = None

        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep the console quiet
                pass

            def _send(self, status: int, body: dict | None = None) -> None:
                data = b"" if body is None else json.dumps(body).encode("utf-8")
                self.send_response(status)
                if body is not None:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if data:
                    self.wfile.write(data)

            def _authorized(self) -> bool:
                header = self.headers.get("Authorization", "")
                return secrets.compare_digest(header, f"Bearer {bridge.token}")

            def do_GET(self):
                # No server-initiated stream. The spec allows 405 here and
                # clients fall back to plain request/response.
                self._send(405)

            def do_DELETE(self):
                self._send(200 if self._authorized() else 401)

            def do_POST(self):
                if not self._authorized():
                    self._send(401)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    payload = json.loads(self.rfile.read(length) or b"null")
                except (ValueError, OSError):
                    self._send(400, {"jsonrpc": "2.0", "id": None,
                                     "error": {"code": -32700, "message": "parse error"}})
                    return

                messages = payload if isinstance(payload, list) else [payload]
                replies = [r for r in (bridge.handle(m) for m in messages) if r is not None]

                if not replies:
                    self._send(202)  # only notifications
                elif isinstance(payload, list):
                    self._send(200, replies)
                else:
                    self._send(200, replies[0])

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True,
                         name="jarvis-mcp").start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def mcp_config(self) -> dict:
        return {
            "mcpServers": {
                SERVER_NAME: {
                    "type": "http",
                    "url": self.url,
                    "headers": {"Authorization": f"Bearer {self.token}"},
                }
            }
        }

    # -- JSON-RPC ---------------------------------------------------------

    def handle(self, msg) -> dict | None:
        if not isinstance(msg, dict):
            return None
        method = msg.get("method")
        msg_id = msg.get("id")
        if msg_id is None:
            return None  # notification, e.g. notifications/initialized

        def ok(result):
            return {"jsonrpc": "2.0", "id": msg_id, "result": result}

        if method == "initialize":
            requested = (msg.get("params") or {}).get("protocolVersion")
            return ok({
                "protocolVersion": requested or PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": "1.0"},
            })
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": [
                _schema_for_mcp(s) for s in tools.SCHEMAS
                if s.get("name") in tools.DISPATCH
            ]})
        if method == "tools/call":
            params = msg.get("params") or {}
            content, is_error = self.call(params.get("name", ""), params.get("arguments") or {})
            return ok({"content": content, "isError": is_error})

        return {"jsonrpc": "2.0", "id": msg_id,
                "error": {"code": -32601, "message": f"unknown method {method}"}}

    # -- tool execution ---------------------------------------------------

    def call(self, name: str, arguments: dict) -> tuple[list[dict], bool]:
        target = self.active_queue
        if target is None:
            # Not inside a turn (should not happen). Run it here rather than
            # leaving Claude hanging.
            return run_tool(name, arguments)

        done = threading.Event()
        slot: dict = {}
        target.put(("tool", (name, arguments, slot, done)))
        if not done.wait(TOOL_TIMEOUT_S):
            return [{"type": "text", "text": f"{name} timed out"}], True
        return slot["content"], slot["is_error"]


def run_tool(name: str, arguments: dict, emit=None) -> tuple[list[dict], bool]:
    """Execute one local tool. Same error handling the API agent always had."""
    if emit:
        emit("tool", f"{name} {arguments}")
    try:
        output = tools.execute(name, dict(arguments))
        is_error = False
    except KeyError:
        output = f"{name} is not a tool on this machine"
        is_error = True
    except Exception as exc:
        # Hand the failure to Claude so it can explain in the persona's
        # voice instead of the user hearing a generic error.
        output = f"{type(exc).__name__}: {exc}"
        is_error = True
    if emit:
        emit("tool_result", f"{'error: ' if is_error else ''}{summarize(output)}")
    return _content_for_mcp(output), is_error


_bridge: ToolBridge | None = None
_bridge_lock = threading.Lock()


def get_bridge() -> ToolBridge:
    global _bridge
    with _bridge_lock:
        if _bridge is None:
            _bridge = ToolBridge()
        return _bridge
