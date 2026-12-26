"""Check loopback MCP transports or native Ollama scoring."""
import asyncio
import json
import os
import socket
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn

from benchmarks.evaluate import corpus, record


async def ollama(db):
    host = os.getenv("OLLAMA_HOST","http://127.0.0.1:11434").rstrip("/")
    model = os.getenv("OLLAMA_MODEL","llama3.2:3b")
    async with httpx.AsyncClient(timeout=5,trust_env=False) as client:
        tags = (await client.get(host+"/api/tags")).raise_for_status().json()
        if not any(t["name"]==model for t in tags["models"]):
            raise RuntimeError("Missing model "+model)
        # Warm the model before Pulse's normal per-request timeout.
        r=await client.post(host+"/api/generate",json=dict(model=model,stream=False),timeout=180)
        r.raise_for_status()
    scores=[]
    for case in corpus():
        if case["id"] not in ("shipment-simple","shipment-hidden-error"):
            continue
        await record(case)
        con=sqlite3.connect(db)
        try:
            s=json.loads(con.execute("SELECT body FROM spans WHERE session=? ORDER BY started DESC LIMIT 1",
                                     (case["id"],)).fetchone()[0])
        finally:
            con.close()
        if s["relevance_score"] is None:
            raise RuntimeError("No valid native verdict for "+case["id"])
        scores.append(dict(case=case["id"],score=s["relevance_score"],alerts=list(s["alerts"]),
                           matches_label=sorted(s["alerts"])==case["expected"]))
    return dict(model=model,verdicts=scores)


async def transport_probe(db,kind):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.server.fastmcp import FastMCP

    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
        app=FastMCP("pulse-check",host="127.0.0.1",port=port)

        @app.tool()
        def echo(text:str)->str:
            """Return the supplied text."""
            return text

        url=f"http://127.0.0.1:{port}/"+("sse" if kind=="sse" else "mcp")
        server=uvicorn.Server(uvicorn.Config(app.sse_app() if kind=="sse" else app.streamable_http_app(),log_level="error",lifespan="auto"))
        task=asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("SSE server stopped")
                await asyncio.sleep(.05)
            spec=StdioServerParameters(command=sys.executable,
                args=["-m","proxy.cli","wrap","--"+kind,url],
                env={"PULSE_DB":db,"PULSE_JUDGE":"off","NO_PROXY":"127.0.0.1,localhost"})
            async with stdio_client(spec) as streams, ClientSession(*streams) as client:
                await client.initialize()
                if "echo" not in [t.name for t in (await client.list_tools()).tools]:
                    raise RuntimeError("Missing echo schema")
                for _ in range(3):
                    result=await client.call_tool("echo",{"text":"pulse-roundtrip"})
                    if result.isError or result.content[0].text!="pulse-roundtrip":
                        raise RuntimeError("Wrong echo output")
                await asyncio.sleep(.25)
        finally:
            server.should_exit=True
            await task
    con=sqlite3.connect(db)
    try:
        spans=[json.loads(x[0]) for x in con.execute(
            "SELECT body FROM spans JOIN sessions ON sessions.id=spans.session WHERE source=? ORDER BY spans.started", (kind,))]
    finally:
        con.close()
    calls=[s for s in spans if s["method"]=="tools/call"]
    if len(calls)!=3 or not all(s["response"] for s in calls) or "LOOP_DETECTED" not in calls[-1]["alerts"]:
        raise RuntimeError("SSE replay did not persist three complete calls and a loop alert")
    return dict(echoes=3,loop_on_third=True)


async def sse(db):
    return await transport_probe(db,"sse")

async def streamable_http(db):
    return await transport_probe(db,"http")

async def main():
    report={}
    transports_only = "--transports" in sys.argv
    for test in ((sse,streamable_http) if transports_only else (ollama,)):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,PULSE_DB=tmp+"/live.db",
                PULSE_OPENAI_BASE_URL="",PULSE_JUDGE="on",PULSE_DRAIN_SECONDS="510"):
            try:
                data=await asyncio.wait_for(test(tmp+"/live.db"),timeout=390 if test==ollama else 90)
                report[test.__name__]=dict(status="passed",**data)
            except Exception as exc:
                report[test.__name__]=dict(status="unverified",reason=f"{type(exc).__name__}: {exc}")
    print(json.dumps(report,indent=2))
    Path("results").mkdir(exist_ok=True)
    Path("results/transports.json" if transports_only else "results/live.json").write_text(json.dumps(report,indent=2)+"\n")
    return int(any(x["status"]!="passed" for x in report.values()))


if __name__=="__main__":
    sys.exit(asyncio.run(main()))
