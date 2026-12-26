import asyncio
import json
import os
import time
import uuid
from pathlib import Path

import aiosqlite
import httpx

from evals.offline import inspect_output
from evals.checks import Guard, judge


def path():
    return Path(os.getenv("PULSE_DB", "~/.mcp-pulse/traces.db")).expanduser()


async def connect():
    path().parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = await aiosqlite.connect(str(path()), timeout=10)
    await db.execute("PRAGMA journal_mode=WAL")
    await db.executescript("""
    CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, name TEXT, started REAL,
        ended REAL, source TEXT, intent TEXT);
    CREATE TABLE IF NOT EXISTS spans(id TEXT PRIMARY KEY, session TEXT, started REAL, body TEXT);
    CREATE INDEX IF NOT EXISTS timeline ON spans(session,started);
    CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, session TEXT, span TEXT);
    """)
    return db


async def write(db, sid, spans):
    await db.executemany("INSERT OR REPLACE INTO spans VALUES(?,?,?,?)",
                         [(s["id"], sid, s["started"], json.dumps(s)) for s in spans])
    await db.executemany("INSERT INTO events(session,span) VALUES(?,?)",
                         [(sid, s["id"]) for s in spans])
    await db.commit()


class Recorder:
    def __init__(self, name, source, intent="", sid=None):
        self.sid = sid or uuid.uuid4().hex
        self.name, self.source, self.intent = name, source, intent
        self.guard = Guard()
        self.pending = {}
        self.updates = asyncio.Queue()
        self.jobs = asyncio.Queue()
        self.mode = os.getenv("PULSE_JUDGE", "offline")
        self.allowed = {v.strip() for v in os.getenv("PULSE_ALLOWED_TOOLS", "").split(",") if v.strip()}

    async def __aenter__(self):
        self.db = await connect()
        await self.db.execute("INSERT INTO sessions VALUES(?,?,?,NULL,?,?)",
                              (self.sid, self.name, time.time(), self.source, self.intent))
        await self.db.execute("INSERT INTO events(session) VALUES(?)", (self.sid,))
        await self.db.commit()
        self.writer = asyncio.create_task(self.flush())
        self.worker = asyncio.create_task(self.evaluate())
        return self

    async def flush(self):
        while (item := await self.updates.get()) is not None:
            batch = [item]
            while not self.updates.empty() and len(batch) < 128:
                if (item := self.updates.get_nowait()) is None:
                    break
                batch.append(item)
            await write(self.db, self.sid, batch)
            if item is None:
                break

    async def evaluate(self):
        if self.mode == "off":
            return
        if self.mode == "offline":
            while (s := await self.jobs.get()) is not None:
                inspect_output(s, self.allowed)
                self.updates.put_nowait(s)
            return
        if self.mode != "on":
            return
        async with httpx.AsyncClient(timeout=float(os.getenv("PULSE_JUDGE_TIMEOUT", "120")), trust_env=False) as client:
            while (s := await self.jobs.get()) is not None:
                verdict = await judge(client, dict(user_intent=s["intent"], tool_name=s["name"],
                                                    args=s["args"], tool_output=s["response"]))
                s["judge"] = "unavailable"
                if verdict:
                    s["judge"] = verdict.reason
                    s["relevance_score"] = verdict.relevance_score
                    if verdict.silent_failure and "TOOL_ERROR" not in s["alerts"]:
                        s["alerts"]["TOOL_FAILURE_SILENT"] = verdict.reason
                    if verdict.relevance_score < .5:
                        s["alerts"]["LOW_RELEVANCE"] = verdict.reason
                self.updates.put_nowait(s)

    def observe(self, raw, outbound, tick, wall, overhead):
        try:
            msg = json.loads(raw)
        except (ValueError, UnicodeError):
            return
        if not isinstance(msg, dict):
            return
        rid = msg.get("id")
        if not isinstance(rid, (str, int, type(None))):
            return
        if "method" in msg:
            method = msg["method"]
            p = msg.get("params") or {}
            if not isinstance(p, dict):
                p = {}
            tool = method == "tools/call"
            name = p.get("name", method) if tool else method
            args = p.get("arguments", {}) if tool else p
            meta = p.get("_meta") or {}
            intent = meta.get("user_intent") if isinstance(meta, dict) else None
            s = dict(id=uuid.uuid4().hex, started=wall, method=method, name=name,
                     direction="client" if outbound else "server", request=msg, response=None,
                     args=args, intent=intent or self.intent, latency_ms=None, request_bytes=len(raw),
                     response_bytes=0, overhead_ms=overhead, relevance_score=None, judge=None,
                     alerts=self.guard.inspect(name, args, tick/1e9) if tool else {})
            if "id" in msg:
                self.pending[outbound, rid] = tick, s
            self.updates.put_nowait(s.copy())
            return
        pair = self.pending.pop((not outbound, rid), None)
        if pair is None:
            return
        start, s = pair
        s.update(response=msg, latency_ms=round((tick-start)/1e6, 3), response_bytes=len(raw),
                 overhead_ms=round(s["overhead_ms"] + overhead, 6))
        result = msg.get("result")
        if "error" in msg or (isinstance(result, dict) and result.get("isError")):
            s["alerts"]["TOOL_ERROR"] = str(msg.get("error", result))[:400]
        if s["method"] == "tools/list" and isinstance(result, dict):
            for t in result.get("tools") or []:
                if isinstance(t, dict) and "name" in t and "inputSchema" in t:
                    self.guard.schemas[t["name"]] = t["inputSchema"]
        if s["method"] == "tools/call" and self.mode in ("offline", "on"):
            s["judge"] = "pending"
            self.jobs.put_nowait(s)
        self.updates.put_nowait(s)

    async def __aexit__(self, *exc):
        for _, s in self.pending.values():
            s["alerts"]["INTERRUPTED"] = "Connection closed before a response arrived."
            self.updates.put_nowait(s)
        self.jobs.put_nowait(None)
        timed_out = False
        try:
            await asyncio.wait_for(self.worker, float(os.getenv("PULSE_DRAIN_SECONDS", "30")))
        except TimeoutError:
            timed_out = True
        self.updates.put_nowait(None)
        await self.writer
        if timed_out:
            await self.db.execute("UPDATE spans SET body=json_set(body,'$.judge','timeout') "
                                  "WHERE session=? AND json_extract(body,'$.judge')='pending'", (self.sid,))
        await self.db.execute("UPDATE sessions SET ended=? WHERE id=?", (time.time(), self.sid))
        await self.db.execute("INSERT INTO events(session) VALUES(?)", (self.sid,))
        await self.db.commit()
        await self.db.close()
