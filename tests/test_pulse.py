import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from evals.checks import Guard, judge
from proxy.store import Recorder
from proxy.api import app
from scripts.seed_demo import seed


class Checks(unittest.TestCase):
    def test_window(self):
        g = Guard()
        for t in (0, 30):
            self.assertFalse(g.inspect("a", {"a":1,"b":2}, t))
        self.assertIn("LOOP_DETECTED", g.inspect("a", {"b":2,"a":1}, 60))
        self.assertFalse(g.inspect("a", {"a":1,"b":2}, 91))

    def test_schema(self):
        g = Guard()
        g.schemas["a"] = {"properties":{"x":{"type":"integer"}}, "additionalProperties":False}
        self.assertEqual(set(g.inspect("a", {"x":"3","extra":1}, 0)),
                         {"SCHEMA_DRIFT","HALLUCINATED_PARAM"})

    def test_reverse(self):
        r = Recorder("test","stdio")
        for side in [True,False]:
            r.observe(b'{"id":1,"method":"resources/read"}',side,0,0,0)
        r.observe(b'{"id":1,"result":{}}',True,1456000,1,0)
        self.assertIn((True,1), r.pending)
        self.assertEqual(r.updates.get_nowait()["direction"], "client")
        r.updates.get_nowait()
        self.assertEqual(r.updates.get_nowait()["latency_ms"], 1.456)

    def test_fallback(self):
        def mock(req):
            if req.url.path == "/api/chat":
                return httpx.Response(503)
            return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(
                dict(relevance_score=.1,silent_failure=True,reason="empty"))}}]})
        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as c:
                self.assertTrue((await judge(c, {})).silent_failure)
        with patch.dict(os.environ, PULSE_OPENAI_BASE_URL="http://test/v1"):
            asyncio.run(run())

    def test_api(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,PULSE_DB=d+"/data", PULSE_JUDGE="off"):
            asyncio.run(seed())
            asyncio.run(seed())
            with TestClient(app) as client:
                self.assertEqual([s["status"] for s in client.get("/sessions").json()],
                                 ["LOOP","SCHEMA_ERROR","HEALTHY"])
                self.assertEqual(client.post("/replay/demo-1-3").status_code,403)
                with client.websocket_connect("/ws") as ws:
                    self.assertEqual(ws.receive_json()["type"], "ready")
                    res = client.post("/replay/demo-1-3", headers={"X-Pulse-Replay":"confirm"}).json()
                    self.assertEqual(res["response"]["error"]["code"], -32602)
                    self.assertEqual(ws.receive_json()["session"],res["session"])
                    self.assertIn("HALLUCINATED_PARAM",client.get("/sessions/"+res["session"]).json()[-1]["alerts"])

    def test_stdio_framing(self):
        import sqlite3
        import subprocess
        import sys

        with tempfile.TemporaryDirectory() as d:
            db = d+"/stdio.db"
            body = (b'{ "jsonrpc": "2.0", "id": 7, "method": "resources/read" }\r\n'
                    b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            result = subprocess.run([sys.executable,"-m","proxy.cli","wrap","--",sys.executable,
                                     "-c","import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())"],
                                    env=dict(os.environ,PULSE_DB=db,PULSE_JUDGE="off"),
                                    input=body, capture_output=True, timeout=10, check=True)
            self.assertEqual(result.stdout,body)
            con = sqlite3.connect(db)
            self.assertEqual(con.execute("select count(*) from spans").fetchone()[0],4)
            con.close()

    def test_judge_pipeline(self):
        from evals.checks import Verdict
        async def run():
            async with Recorder("test","stdio") as rec:
                rec.observe(b'{"id":1,"method":"tools/call","params":{"name":"search"}}',True,0,0,0)
                rec.observe(b'{"id":1,"result":{"content":[]}}',False,1000,1,0)
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,PULSE_DB=d+"/test",PULSE_JUDGE="on"), patch(
            "proxy.store.judge",return_value=Verdict(relevance_score=.1,silent_failure=True,reason="empty")):
            asyncio.run(run())
            with TestClient(app) as client:
                session = client.get("/sessions").json()[0]
                s = client.get("/sessions/"+session["id"]).json()[0]
                self.assertEqual(set(s["alerts"]), {"TOOL_FAILURE_SILENT","LOW_RELEVANCE"})
