import asyncio
import json
import os
import sys
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from proxy.store import Recorder, connect
from proxy.transport import remote

ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]


@asynccontextmanager
async def lifespan(app):
    app.state.db = await connect()
    try:
        yield
    finally:
        await app.state.db.close()


app = FastAPI(lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET","POST"],
                   allow_headers=["X-Pulse-Replay"])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost","127.0.0.1","testserver"])


async def rows(sql, *args):
    async with app.state.db.execute(sql, args) as cursor:
        return await cursor.fetchall()


def status(flags):
    for key, label in [("LOOP_DETECTED","LOOP"), ("SCHEMA_DRIFT","SCHEMA_ERROR"),
                       ("HALLUCINATED_PARAM","SCHEMA_ERROR"), ("TOOL_FAILURE_SILENT","SILENT_FAILURE"),
                       ("LOW_RELEVANCE","LOW_RELEVANCE")]:
        if key in flags:
            return label
    return "ERROR" if flags else "HEALTHY"


@app.get("/sessions")
async def sessions():
    result = []
    for sid, name, start, end, source, intent, count, flags in await rows("""
        SELECT s.*, count(p.id), group_concat(json_extract(p.body,'$.alerts'))
        FROM sessions s LEFT JOIN spans p ON s.id=p.session
        GROUP BY s.id ORDER BY s.started DESC"""):
        keys = {k for f in json.loads("["+(flags or "")+"]") for k in f}
        result.append(dict(id=sid, name=name, started=start, active=end is None,
                           source=source, intent=intent, count=count, status=status(keys)))
    return result


@app.get("/sessions/{sid}")
async def trace(sid: str):
    return [json.loads(row[0]) for row in await rows(
        "SELECT body FROM spans WHERE session=? ORDER BY started,rowid", sid)]


@app.websocket("/ws")
async def stream(ws: WebSocket):
    if ws.headers.get("origin") not in [None,*ORIGINS]:
        return await ws.close(code=1008)
    await ws.accept()
    seq = (await rows("SELECT coalesce(max(seq),0) FROM events"))[0][0]
    await ws.send_json({"type":"ready"})
    try:
        while True:
            batch = await rows("""SELECT e.seq,e.session,p.body FROM events e
              LEFT JOIN spans p ON p.id=e.span WHERE e.seq>? ORDER BY e.seq LIMIT 128""", seq)
            for seq, sid, body in batch:
                await ws.send_json(dict(type="update", session=sid, span=json.loads(body) if body else None))
            try:
                await asyncio.wait_for(ws.receive_text(), .12)
            except TimeoutError:
                pass
    except WebSocketDisconnect:
        return


async def replay_stdio(rec, command, call):
    proc = await asyncio.create_subprocess_exec(*command, stdin=-1, stdout=-1, limit=128 << 20)
    try:
        async def exchange(req):
            raw = json.dumps(req).encode()+b"\n"
            tick, wall = time.perf_counter_ns(), time.time()
            proc.stdin.write(raw)
            rec.observe(raw, True, tick, wall, (time.perf_counter_ns()-tick)/1e6)
            await proc.stdin.drain()
            if "id" not in req:
                return
            while line := await proc.stdout.readline():
                rec.observe(line, False, time.perf_counter_ns(), time.time(), 0)
                msg = json.loads(line)
                if msg.get("id") == req["id"] and "method" not in msg:
                    return msg
            raise RuntimeError("Server disconnected")
        await exchange(dict(jsonrpc="2.0", id=1, method="initialize",
                            params=dict(protocolVersion="2025-03-26", capabilities={},
                                        clientInfo=dict(name="pulse", version="1"))))
        await exchange(dict(jsonrpc="2.0", method="notifications/initialized"))
        await exchange(dict(jsonrpc="2.0", id=2, method="tools/list"))
        return await exchange({**call, "id":3})
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 1)
        except TimeoutError:
            proc.kill()
            await proc.wait()


async def replay_remote(rec, source, url, call):
    from mcp import ClientSession
    async with remote(source, url) as streams, ClientSession(*streams) as client:
        await client.initialize()
        tools = await client.list_tools()
        rec.guard.schemas = {t.name:t.inputSchema for t in tools.tools}
        rec.observe(json.dumps(call).encode(), True, time.perf_counter_ns(), time.time(), 0)
        params = call["params"]
        result = await client.call_tool(params["name"], params.get("arguments", {}))
        msg = dict(jsonrpc="2.0", id=call["id"], result=result.model_dump(mode="json", by_alias=True))
        rec.observe(json.dumps(msg).encode(), False, time.perf_counter_ns(), time.time(), 0)
        return msg


@app.post("/replay/{span}")
async def replay(span: str, request: Request):
    if request.headers.get("x-pulse-replay") != "confirm" or request.headers.get("origin") not in [None,*ORIGINS]:
        raise HTTPException(403, "Replay requires confirmation")
    data = await rows("SELECT s.source,p.body FROM spans p JOIN sessions s ON s.id=p.session WHERE p.id=?", span)
    if not data:
        raise HTTPException(404, "Unknown span")
    source, body = data[0]
    s = json.loads(body)
    if s["method"] != "tools/call" or s["direction"] != "client":
        raise HTTPException(400, "Select a client tool call")
    if source == "demo":
        target = [sys.executable,"-m","demo_agent.server"]
    else:
        target = os.getenv("PULSE_REPLAY_"+source.upper())
        if not target:
            raise HTTPException(409, f"Set PULSE_REPLAY_{source.upper()} on the API to enable this target.")
        if source == "stdio":
            target = json.loads(target)
    async with Recorder("Replay · "+s["name"], source, s["intent"]) as rec:
        try:
            async with asyncio.timeout(30):
                if source in ("stdio","demo"):
                    response = await replay_stdio(rec, target, s["request"])
                else:
                    response = await replay_remote(rec, source, target, s["request"])
        except Exception as exc:
            raise HTTPException(502, f"Replay failed: {type(exc).__name__}") from exc
    return dict(session=rec.sid, response=response)
