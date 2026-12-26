"""Stateless MCP fixture. No external network, database or filesystem operations."""
import json
import sys

TOOLS = [
    ("catalog.search", "query", ["Oak standing desk", "Oak side table"]),
    ("stock.lookup", "sku", {"available": 16, "warehouse": "Newark"}),
    ("shipping.quote", "zip", {"days": 2, "price": 14.95}),
    ("orders.lookup", "order", {"status": "processing", "eta": None}),
    ("orders.refresh", "order", {"status": "pending", "retry_after": 2}),
    ("db.tables", "database", ["orders", "customers", "line_items"]),
    ("db.describe", "table", ["id", "total", "created_at"]),
    ("sql.query", "sql", [{"revenue": 18405.23}]),
    ("echo", "text", None),
]
SCHEMAS = [dict(name=n, inputSchema=dict(type="object", properties={k: {"type": "string"}},
                                         required=[k], additionalProperties=False)) for n,k,_ in TOOLS]


def reply(msg):
    base = dict(jsonrpc="2.0", id=msg["id"])
    method = msg["method"]
    p = msg.get("params", {})
    if method == "initialize":
        result = dict(protocolVersion=p["protocolVersion"], capabilities={"tools": {}},
                      serverInfo=dict(name="pulse-demo", version="1.0"))
    elif method == "tools/list":
        result = {"tools": SCHEMAS}
    elif method == "tools/call":
        for name, key, output in TOOLS:
            if p["name"] == name:
                args = p.get("arguments", {})
                if set(args) != {key} or not isinstance(args[key], str):
                    return dict(**base, error=dict(code=-32602, message=f"Expected only '{key}' (string)"))
                value = output if output is not None else args[key]
                result = dict(content=[dict(type="text", text=json.dumps(value))], isError=False)
                break
        else:
            return dict(**base, error=dict(code=-32602, message="Unknown tool"))
    elif method == "ping":
        result = {}
    else:
        return dict(**base, error=dict(code=-32601, message="Unknown method"))
    return dict(**base, result=result)


if __name__ == "__main__":
    for line in sys.stdin:
        request = json.loads(line)
        if "id" in request:
            print(json.dumps(reply(request)), flush=True)
