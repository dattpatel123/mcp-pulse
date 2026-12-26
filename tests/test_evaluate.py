import unittest
from benchmarks.evaluate import corpus,metrics


class BenchmarkTests(unittest.TestCase):
    def test_fixture_balance(self):
        rows=list(corpus())
        self.assertEqual(len(rows),180)
        self.assertEqual(len({r["id"] for r in rows}),180)
        self.assertEqual(sum(not r["expected"] for r in rows),60)
        self.assertTrue(all(len(r["calls"])>=2 for r in rows))

    def test_rates(self):
        result=metrics([(1,1),(1,1),(1,0),(0,1),(0,0),(0,0),(0,0)])
        self.assertEqual(result["precision"],.666667)
        self.assertEqual(result["recall"],.666667)
        self.assertEqual(result["false_positive_rate"],.25)
        self.assertIsNone(metrics([(0,0)])["precision"])

    def test_offline_rules(self):
        from evals.offline import inspect_output
        for text, expected in [('{"ok":false}',True),('No errors detected',False),
                               ('{"error":null}',False),('[]',False),('Access denied',True)]:
            s=dict(name="read",response={"result":{"content":[{"text":text}]}},alerts={})
            inspect_output(s, {"list"})
            self.assertIn("OUT_OF_SCOPE",s["alerts"])
            self.assertEqual("TOOL_FAILURE_SILENT" in s["alerts"],expected)

    def test_offline_recorder(self):
        import os, asyncio, tempfile, sqlite3, json
        from unittest.mock import patch
        from benchmarks.evaluate import record
        row=next(r for r in corpus() if r["id"]=="ticket-hidden-error")
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,PULSE_DB=d+"/test",PULSE_JUDGE="offline"), patch("proxy.store.httpx.AsyncClient",side_effect=AssertionError):
            asyncio.run(record(row))
            con=sqlite3.connect(d+"/test")
            s=json.loads(con.execute("select body from spans order by started desc limit 1").fetchone()[0])
            con.close()
            self.assertIn("TOOL_FAILURE_SILENT",s["alerts"])
            self.assertIsNone(s["relevance_score"])
