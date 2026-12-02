"""Kodoku's own tools as a real MCP server for a Kiro agent.

Kiro starts this file as a local (stdio) MCP server. It holds no tool itself: it asks the Kodoku process that
started Kiro, over a connection on this computer only, with a key made for that one session. So the agent's tools
run where their state is (the draft, the files read, the checks), and Kiro calls them natively instead of writing
calls as text. With text calls a model can write the result too, and did: replies ran on with invented results.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import socket
import socketserver
import sys
import threading
from typing import Callable

MAX_LINE = 8 << 20


class ToolHost:
    """The Kodoku side. One per session; calls are run one at a time, in the order they arrive."""

    def __init__(self, specs: list[dict], on_call: Callable[[str, dict], tuple[str, bool]]):
        self.key, lock = secrets.token_urlsafe(32), threading.Lock()
        host = self

        class Handler(socketserver.StreamRequestHandler):
            timeout = 60

            def handle(self):
                try:
                    d = json.loads(self.rfile.readline(MAX_LINE))
                    if not hmac.compare_digest(str(d.get("key", "")).encode(), host.key.encode()):
                        return
                    if d["op"] == "list":
                        out = {"tools": specs}
                    else:
                        with lock:
                            text, bad = on_call(str(d["name"]), d.get("args"))
                        out = {"text": text, "error": bad}
                    self.wfile.write(json.dumps(out).encode() + b"\n")
                except (OSError, ValueError, KeyError, AttributeError):
                    pass  # a client that went away or sent something else

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads, block_on_close = True, False

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()

    def config(self) -> dict:
        """The entry for `mcpServers` in the agent's config."""
        return {"command": sys.executable, "args": ["-I", os.path.abspath(__file__)],
                "env": {"KODOKU_BRIDGE_PORT": str(self.port), "KODOKU_BRIDGE_ID": self.key},
                "timeout": 60_000, "requestTimeout": 1_800_000}


def plain_schema(s):
    """A schema in the subset every model's tool format takes. Kodoku checks the input against the full one."""
    if isinstance(s, list):
        return [plain_schema(x) for x in s]
    if not isinstance(s, dict):
        return s
    s = dict(s)
    if isinstance(s.get("prefixItems"), list):  # a fixed pair such as [start, end]
        first = s.pop("prefixItems")
        s["items"] = first[0]
        s["minItems"] = s["maxItems"] = len(first)
    if isinstance(s.get("properties"), dict):
        s["properties"] = dict(s["properties"])
        for name, p in s["properties"].items():
            if not isinstance(p, dict):
                continue
            kinds = [x for x in p.get("oneOf", []) if x.get("type") != "null"]
            if len(kinds) == 1 and len(p["oneOf"]) == 2:  # "this or nothing" becomes a field that may be left out
                s["properties"][name] = {**kinds[0], "description": "leave this out for none"}
                s["required"] = [r for r in s.get("required", []) if r != name]
    if isinstance(s.get("enum"), list) and "type" not in s and all(isinstance(x, str) for x in s["enum"]):
        s["type"] = "string"
    return {k: plain_schema(v) for k, v in s.items()}


def fit(schema: dict, value):
    """Undo what Kiro's client is known to do to tool arguments, as far as the tool's own schema says what was meant:
    it drops empty lists, empty objects and nulls (Kiro issue 11928), passes a list or object on as JSON text (12581),
    and turns text that looks like a number into one (11649). Anything else is left for the schema check to refuse."""
    if not isinstance(schema, dict):
        return value
    kind = schema.get("type")
    if "oneOf" in schema:
        kinds = [x for x in schema["oneOf"] if x.get("type") != "null"]
        return value if value is None or len(kinds) != 1 else fit(kinds[0], value)
    if kind in ("object", "array") and isinstance(value, str):
        try:
            parsed = json.loads(value, strict=False)
        except ValueError:
            return value
        if not isinstance(parsed, dict if kind == "object" else list):
            return value
        value = parsed
    if kind == "string" and isinstance(value, (int, float)):
        return json.dumps(value)
    if kind == "integer" and isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    if kind == "boolean" and value in ("true", "false"):
        return value == "true"
    if isinstance(value, dict):
        props = schema.get("properties", {})
        out = {k: fit(props[k], v) if k in props else v for k, v in value.items()}
        for k in schema.get("required", []):
            p = props.get(k, {})
            if k not in out and isinstance(p, dict):
                if any(x.get("type") == "null" for x in p.get("oneOf", [])):
                    out[k] = None
                elif p.get("type") in ("array", "object"):
                    out[k] = [] if p["type"] == "array" else {}
        return out
    if isinstance(value, list):
        return [fit(schema.get("items", {}), v) for v in value]
    return value


def _ask(body: dict) -> dict:
    body["key"] = os.environ["KODOKU_BRIDGE_ID"]
    with socket.create_connection(("127.0.0.1", int(os.environ["KODOKU_BRIDGE_PORT"])), timeout=1800) as c:
        c.sendall(json.dumps(body).encode() + b"\n")
        with c.makefile("rb") as f:
            line = f.readline(MAX_LINE)
    if not line:
        raise ConnectionError("Kodoku closed this session")
    return json.loads(line)


def main() -> None:
    import anyio
    import mcp_types as t
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    async def list_tools(ctx, params):
        got = await anyio.to_thread.run_sync(_ask, {"op": "list"})
        return t.ListToolsResult(tools=[t.Tool(name=x["name"], description=x["description"],
                                               inputSchema=x["input_schema"]) for x in got["tools"]])

    async def call_tool(ctx, params):
        try:
            got = await anyio.to_thread.run_sync(_ask, {"op": "call", "name": params.name, "args": params.arguments or {}})
        except (OSError, ValueError) as e:
            got = {"text": f"Kodoku did not answer ({type(e).__name__}); stop here", "error": True}
        return t.CallToolResult(content=[t.TextContent(type="text", text=got["text"])], isError=bool(got["error"]))

    async def run():
        server = Server("kodoku", version="1", instructions=(
            "Send the arguments of every tool as a JSON object, never as text that holds JSON. Lists and objects "
            "inside them are JSON too."), on_list_tools=list_tools, on_call_tool=call_tool)
        async with stdio_server() as (r, w):
            await server.run(r, w, server.create_initialization_options())

    anyio.run(run)


if __name__ == "__main__":
    main()
