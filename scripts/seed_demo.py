import asyncio
import json
import time

from demo_agent.server import reply
from evals.checks import Guard
from proxy.store import connect, write

RUNS = [
    ("Order status retry", "Find the delivery date for order #4821", [
        ("orders.lookup", {"order":"4821"}, 142.316),
        *[("orders.refresh", {"order":"4821"}, ms) for ms in (318.47, 293.851, 356.125, 261.017)]]),
    ("Revenue analysis", "Calculate December revenue", [
        ("db.tables", {"database":"sales"}, 83.35),
        ("db.describe", {"table":"orders"}, 147.836),
        ("sql.query", {"sql":"SELECT SUM(total) FROM orders WHERE created_at >= '2026-12-01'",
                       "dialect":"postgres"}, 36.912)]),
    ("Product availability", "Find an oak desk and quote shipping to 08830", [
        ("catalog.search", {"query":"oak desk"}, 314.706),
        ("stock.lookup", {"sku":"DESK-OAK-42"}, 195.039),
        ("shipping.quote", {"zip":"08830"}, 438.192)])
]


async def seed():
    db = await connect()
    try:
        for i, (title, intent, calls) in enumerate(RUNS):
            sid = f"demo-{i}"
            start = time.time() - (i+1)*240
            row = await db.execute("INSERT OR IGNORE INTO sessions VALUES(?,?,?,?,?,?)",
                                   (sid, title, start, start+3, "demo", intent))
            if not row.rowcount:
                continue
            spans, guard, t = [], Guard(), start
            for j, (name, args, ms) in enumerate([("tools/list", {}, 52.018), *calls]):
                method = "tools/call" if j else name
                req = dict(jsonrpc="2.0", id=j+1, method=method,
                           params=dict(name=name, arguments=args) if j else {})
                res = reply(req)
                if not j:
                    guard.schemas = {a["name"]:a["inputSchema"] for a in res["result"]["tools"]}
                alerts = guard.inspect(name, args, t) if j else {}
                if "error" in res:
                    alerts["TOOL_ERROR"] = res["error"]["message"]
                spans.append(dict(id=f"{sid}-{j}", started=t, method=method, name=name, args=args,
                                  direction="client", intent=intent, request=req, response=res,
                                  latency_ms=ms, request_bytes=len(json.dumps(req))+1,
                                  response_bytes=len(json.dumps(res))+1, overhead_ms=.041,
                                  relevance_score=.97 if j and not alerts else None,
                                  judge="Demo fixture" if j else None, alerts=alerts))
                t += ms/1000 + .063
            await write(db, sid, spans)
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(seed())
