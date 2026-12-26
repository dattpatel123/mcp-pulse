"""Run from project root after pip install -e ."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from statistics import median, quantiles


def measure(command, env, n):
    with subprocess.Popen(command, stdin=-1, stdout=-1, env=env) as p:
        def rpc(i, method, params):
            raw = json.dumps(dict(jsonrpc="2.0", id=i, method=method, params=params)).encode()+b"\n"
            start = time.perf_counter_ns()
            p.stdin.write(raw)
            p.stdin.flush()
            line = p.stdout.readline()
            elapsed = (time.perf_counter_ns()-start)/1e6
            obj = json.loads(line)
            assert obj["id"] == i and "result" in obj
            return elapsed

        rpc(0, "initialize", dict(protocolVersion="2025-03-26", capabilities={},
                                 clientInfo=dict(name="bench", version="1")))
        p.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        rpc(1, "tools/list", {})
        samples = [rpc(i+2, "tools/call", dict(name="echo", arguments={"text": str(i)}))
                   for i in range(n+50)]
        p.stdin.close()
        assert p.wait(timeout=30) == 0
        return samples[50:]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("-n", type=int, default=1000)
    n = parser.parse_args().n
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, PULSE_DB=d+"/bench.db", PULSE_JUDGE="off")
        raw = [sys.executable, "-m", "demo_agent.server"]
        a = measure(raw, env, n)
        b = measure([sys.executable, "-m", "proxy.cli", "wrap", "--", *raw], env, n)
        print("milliseconds       p50      p95      p99")
        for name, data in [("raw",a), ("wrapped",b), ("overhead",[y-x for x,y in zip(a,b)])]:
            q = quantiles(data, n=100, method="inclusive")
            print(f"{name:12} {median(data):9.4f} {q[94]:8.4f} {q[98]:8.4f}")
        print("p99 < 2ms:", q[98] < 2)
