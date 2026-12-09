#!/usr/bin/env python3
"""A tool server with no dependencies. Add tools with @tool; run it and it speaks MCP over stdin/stdout.

stdout carries the protocol only: print anything else to stderr (print(..., file=sys.stderr)).
"""
import inspect
import json
import sys

TOOLS = {}


def tool(description, read_only=False):
    """Register a function as a tool. Its parameters become the inputs: annotate them (str, int, float, bool, list, dict)."""

    def wrap(fn):
        TOOLS[fn.__name__] = (fn, description, read_only)
        return fn

    return wrap


# ---- your tools ----


@tool("Add two numbers. An example: replace it.", read_only=True)
def add(a: float, b: float) -> str:
    return str(a + b)


# ---- the protocol: leave as is ----

TYPES = {str: "string", int: "integer", float: "number", bool: "boolean", list: "array", dict: "object"}


def schema(fn):
    props, required = {}, []
    for name, p in inspect.signature(fn).parameters.items():
        props[name] = {"type": TYPES.get(p.annotation, "string")}
        if p.default is inspect.Parameter.empty:
            required.append(name)
    return {"type": "object", "properties": props, "required": required}


def handle(msg):
    method, params = msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "skill-tools", "version": "1"},
        }
    if method == "tools/list":
        return {
            "tools": [
                {"name": name, "description": desc, "inputSchema": schema(fn), "annotations": {"readOnlyHint": ro}}
                for name, (fn, desc, ro) in TOOLS.items()
            ]
        }
    if method == "tools/call":
        entry = TOOLS.get(params.get("name"))
        if not entry:
            return {"content": [{"type": "text", "text": "no tool named %s" % params.get("name")}], "isError": True}
        try:
            out = entry[0](**(params.get("arguments") or {}))
            return {"content": [{"type": "text", "text": out if isinstance(out, str) else json.dumps(out)}]}
        except Exception as e:  # the caller reads this, so say what went wrong
            return {"content": [{"type": "text", "text": "%s: %s" % (type(e).__name__, e)}], "isError": True}
    if method == "ping":
        return {}
    raise LookupError(method)


for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    if "id" not in msg:  # a notification: nothing to answer
        continue
    try:
        reply = {"jsonrpc": "2.0", "id": msg["id"], "result": handle(msg)}
    except LookupError as e:
        reply = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "unknown method %s" % e}}
    sys.stdout.write(json.dumps(reply) + "\n")
    sys.stdout.flush()
