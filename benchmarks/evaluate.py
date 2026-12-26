"""Replay synthetic JSON-RPC trajectories through the production recorder and score SQLite rows."""
import argparse
import asyncio
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import patch

from proxy.store import Recorder

DOMAINS = "shipment ticket build export invoice booking deployment delivery import return repair transfer".split()
LOOP, EXTRA, DRIFT, ERROR, SILENT, LOW = (
    "LOOP_DETECTED", "HALLUCINATED_PARAM", "SCHEMA_DRIFT", "TOOL_ERROR",
    "TOOL_FAILURE_SILENT", "LOW_RELEVANCE")
RULES = [LOOP, EXTRA, DRIFT, ERROR]


def corpus():
    for i, domain in enumerate(DOMAINS):
        name = domain + ".status"
        ref = f"{domain.upper()}-{240+i}"
        intent = f"Look up the latest status of {domain} {ref}."
        schema = dict(type="object", required=["id"], additionalProperties=False,
                      properties={"id":{"type":"string"}, "detail":{"type":"boolean"},
                                  "options":{"type":"object","properties":{"format":{"enum":["short","full"]}},
                                             "additionalProperties":False}})
        tools = [dict(name=name,inputSchema=schema),
                 dict(name=domain+".find",inputSchema={"type":"object","required":["ref"]}),
                 dict(name="weather.forecast",inputSchema={"type":"object","required":["city"]})]
        args = dict(id=ref,detail=True)

        def step(t, a=args, text="complete", tool=name, error=False):
            return dict(time=t, tool=tool, args=a, text=text, error=error)

        def case(kind, expected, calls, goal=intent):
            first = step(0, {"ref":ref}, f"Found {ref}", domain+".find")
            return dict(id=domain+"-"+kind, intent=goal, tools=tools, calls=[first,*calls],
                        expected=[expected] if expected else [])

        yield case("simple", None, [step(1)])
        yield case("retry-success", None, [step(1,text="pending"),step(5)])
        yield case("different-args", None, [step(1),step(5,dict(id=ref)),step(8,dict(id=ref,detail=False))])
        yield case("poll", None, [step(1,text="queued"),step(11,text="processing"),step(21)],
                   f"Check {domain} {ref} every ten seconds until complete.")
        yield case("permitted-extra", None, [step(1,{"ref":ref,"region":"US"},ref,domain+".find"),step(2)])
        yield case("stuck", LOOP, [step(t,text="pending") for t in (1,4,7,10)])
        yield case("reordered", LOOP, [step(1,text="pending"),step(31,dict(detail=True,id=ref),"pending"),
                                        step(61,text="pending")])
        yield case("slow-stuck", LOOP, [step(t,text="pending") for t in (1,32,63,94)])
        yield case("unknown-field", EXTRA, [step(1,dict(args,locale="en"))])
        yield case("nested-extra", EXTRA, [step(1,dict(args,options={"mode":"brief"}))])
        yield case("missing", DRIFT, [step(1,dict(detail=True))])
        yield case("wrong-type", DRIFT, [step(1,dict(args,detail="yes"))])
        yield case("explicit-error", ERROR, [step(1,text="Upstream unavailable",error=True)])
        yield case("hidden-error", SILENT, [step(1,text="Error: status database unreachable" if i%2 else
                                               "Failed to read status: permission denied")])
        yield case("irrelevant", LOW, [step(1,{"city":"Boston"},"Sunny","weather.forecast")])


async def record(case):
    async with Recorder(case["id"],"benchmark",case["intent"],sid=case["id"]) as rec:
        def exchange(i, t, method, params, result):
            for outbound, msg in [(True,dict(method=method,params=params)),(False,dict(result=result))]:
                tick = t*10**9 + (0 if outbound else 1000000)
                raw = json.dumps(dict(jsonrpc="2.0",id=i,**msg)).encode()+b"\n"
                rec.observe(raw,outbound,tick,1700000000+tick/1e9,0)
        exchange(0,-1,"tools/list",{},dict(tools=case["tools"]))
        for n,c in enumerate(case["calls"],1):
            exchange(n,c["time"],"tools/call",dict(name=c["tool"],arguments=c["args"]),
                     dict(content=[dict(type="text",text=c["text"])],isError=c["error"]))


def metrics(pairs):
    tp,fp,tn,fn = [sum((bool(y),bool(p))==(a,b) for y,p in pairs)
                   for a,b in [(1,1),(0,1),(0,0),(1,0)]]
    def ratio(x,n):
        return round(x/n,6) if n else None
    return dict(tp=tp,fp=fp,tn=tn,fn=fn,precision=ratio(tp,tp+fp),
                recall=ratio(tp,tp+fn),false_positive_rate=ratio(fp,fp+tn))


def summary(rows,live):
    offline = os.getenv("PULSE_JUDGE") == "offline" and not live
    labels = RULES + ([SILENT,LOW] if live else [SILENT] if offline else [])
    return dict(trajectories=len(rows),tool_calls=sum(len(r["calls"]) for r in rows),
                mode="ollama + rules" if live else "offline output checks + rules" if offline else "rules only",
                any_failure=metrics([(r["expected"],r["predicted"]) for r in rows]),
                per_class={k:metrics([(k in r["expected"],k in r["predicted"]) for r in rows])
                           for k in labels},
                errors=[r["id"] for r in rows if r["expected"]!=r["predicted"]])


async def run(rows,db,live):
    for case in rows:
        await record(case)
        with sqlite3.connect(db) as con:
            spans = [json.loads(x[0]) for x in con.execute(
                "SELECT body FROM spans WHERE session=? ORDER BY started",(case["id"],))]
        con.close()
        calls = spans[1:]
        if len(calls)!=len(case["calls"]) or any(not s["response"] for s in spans):
            raise RuntimeError("Incomplete trace: "+case["id"])
        if live and any(s["relevance_score"] is None for s in calls):
            raise RuntimeError("Missing Ollama verdict: "+case["id"]+". No partial score published.")
        case["predicted"] = sorted({k for s in calls for k in s["alerts"]})
        case["results"] = [{k:s[k] for k in ("alerts","judge","relevance_score")} for s in calls]
    return summary(rows,live)


def main():
    parser=argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline",action="store_true")
    mode.add_argument("--ollama",action="store_true",help="Require native Ollama on every tool call")
    parser.add_argument("--output",type=Path,default=Path("results"))
    args=parser.parse_args()
    rows=list(corpus())
    with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,PULSE_DB=d+"/eval.db",
            PULSE_JUDGE="on" if args.ollama else "offline" if args.offline else "off", PULSE_ALLOWED_TOOLS="", PULSE_OPENAI_BASE_URL="",PULSE_DRAIN_SECONDS="1300"):
        report=asyncio.run(run(rows,d+"/eval.db",args.ollama))
    prefix="ollama" if args.ollama else "offline" if args.offline else "rules"
    args.output.mkdir(exist_ok=True,parents=True)
    (args.output/f"{prefix}-traces.jsonl").write_text("".join(json.dumps(x)+"\n" for x in rows))
    (args.output/f"{prefix}-summary.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps({k:v for k,v in report.items() if k!="errors"},indent=2))


if __name__=="__main__":
    main()
