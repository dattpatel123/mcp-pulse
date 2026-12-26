"use client"

import {useEffect, useState} from "react"
import {Activity, AlertTriangle, ArrowRight, Braces, Check, ChevronRight, Clock3,
  Copy, GitBranch, Layers3, Radio, RotateCcw, Search, Terminal, Wrench} from "lucide-react"

type Session = {id:string; name:string; source:string; status:string; intent:string;
  started:number; active:boolean; count:number}
type Span = {id:string; name:string; method:string; started:number; direction:string;
  request:unknown; response:unknown; args:unknown; alerts:Record<string,string>; latency_ms:number|null;
  request_bytes:number; response_bytes:number; overhead_ms:number; relevance_score:number|null; judge:string|null}
const api="http://127.0.0.1:8765"
const pretty=(data:unknown)=>JSON.stringify(data,null,2)
const bad=(s:Span)=>Object.keys(s.alerts).length>0
const clock=(t:number)=>new Date(t*1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit",second:"2-digit"})
function Badge({value}:{value:string}){
  return <span className={"badge "+(value==="HEALTHY"?"good":value==="LOOP"?"warn":"bad")}>{value.replaceAll("_"," ")}</span>
}

function flatten(x:unknown,path="$"):Record<string,string>{
  if(x && typeof x==="object" && Object.keys(x).length)
    return Object.assign({},...Object.entries(x).map(([k,v])=>flatten(v,path+"."+k)))
  return {[path]:JSON.stringify(x)}
}
function Diff({span:s}:{span:Span}){
  const a=flatten(s.request), b=flatten(s.response)
  return <pre>{Array.from(new Set([...Object.keys(a),...Object.keys(b)])).map(k=>
    a[k]===b[k]?<div key={k}>  {k} = {a[k]}</div>:<div key={k}>
      {k in a && <div className="minus">− {k} = {a[k]}</div>}
      {k in b && <div className="plus">+ {k} = {b[k]}</div>}</div>)}</pre>
}
function Payload({title,data}:{title:string;data:unknown}){
  const [done,set]=useState(false)
  return <div className="min-w-0"><div className="label flex justify-between">{title}
    <button title={"Copy "+title} onClick={async()=>{await navigator.clipboard.writeText(pretty(data));set(true);setTimeout(()=>set(false),1200)}}>
      {done?<Check/>:<Copy/>}</button></div><pre>{pretty(data)}</pre></div>
}
export default function Dashboard(){
  const [sessions,setSessions]=useState<Session[]>([])
  const [sid,choose]=useState("")
  const [spans,load]=useState<Span[]>([])
  const [selected,select]=useState("")
  const [live,connect]=useState(false)
  const [query,search]=useState("")
  const [expanded,expand]=useState(true)
  const [diff,toggle]=useState(false)
  const [error,report]=useState("")
  const [busy,wait]=useState(false)
  const current=sessions.find(x=>x.id===sid)
  useEffect(()=>{
    let stop=false, socket:WebSocket, timer:ReturnType<typeof setTimeout>|undefined, pending=false, again=false
    async function refresh(){
      if(pending){again=true;return}
      pending=true
      try{
        const list:Session[]=await (await fetch(api+"/sessions")).json()
        if(stop)return
        setSessions(list)
        if(!sid && list.length)choose(list[0].id)
        if(sid){
          const items:Span[]=await (await fetch(api+"/sessions/"+sid)).json()
          if(!stop)load(items)
        }
      }catch{if(!stop)connect(false)}
      finally{pending=false;if(again&&!stop){again=false;void refresh()}}
    }
    function open(){
      socket=new WebSocket(api.replace("http","ws")+"/ws")
      socket.onmessage=()=>{
        if(stop)return
        connect(true)
        if(!timer)timer=setTimeout(()=>{timer=undefined;void refresh()},140)
      }
      socket.onclose=()=>{if(!stop){connect(false);setTimeout(()=>{if(!stop)open()},1800)}}
    }
    open()
    void refresh()
    return ()=>{stop=true;clearTimeout(timer);socket.close()}
  },[sid])
  function pick(id:string){expand(true);load([]);choose(id);select("");report("")}
  const s=spans.find(x=>x.id===selected)??spans.find(bad)??spans.at(-1)
  const start=spans[0]?.started??0
  const offset=(x:Span)=>(x.started-start)*1000
  const duration=spans.reduce((d,x)=>Math.max(d,offset(x)+(x.latency_ms??0)),0)
  const count=spans.filter(bad).length
  async function replay(x:Span){
    if(!confirm("Run "+x.name+" again against "+(current?.source==="demo"?"the demo server":"the configured "+current?.source+" target")+"? This can repeat side effects."))return
    wait(true);report("")
    try{
      const res=await fetch(api+"/replay/"+x.id,{method:"POST",headers:{"X-Pulse-Replay":"confirm"}})
      const data=await res.json()
      if(!res.ok)throw Error(data.detail)
      pick(data.session)
    }catch(e){report(String(e))}finally{wait(false)}
  }
  return <div className="shell">
    <aside>
      <div className="brand"><span><Activity/></span>MCP Pulse</div>
      <div className="px-4">
        <div className="label flex justify-between">Sessions <span>{sessions.length}</span></div>
        <label><Search/><input placeholder="Search sessions" value={query} onChange={e=>search(e.target.value)}/></label>
      </div>
      <nav>{sessions.filter(x=>(x.name+" "+x.status).toLowerCase().includes(query.toLowerCase())).map(x=>
        <button key={x.id} className={sid===x.id?"active":""} onClick={()=>pick(x.id)}>
          <strong className="truncate block">{x.name}</strong>
          <div className="flex items-center justify-between my-2"><Badge value={x.status}/><small>{x.active?"Active":clock(x.started)}</small></div>
          <small>{x.source} · {x.count} spans</small>
        </button>)}</nav>
      <footer><Radio/>{live?"Live stream connected":"Connecting to local API…"}</footer>
    </aside>
    <main>
      <header><Layers3/> Trace explorer <ChevronRight/> <span className="font-mono">{sid.slice(0,10)}</span>
        <span className={"ml-auto "+(live?"online":"")}>● {live?"Live":"Offline"}</span></header>
      {!current?<article>{live?"No sessions yet. Wrap a server or run mcp-pulse seed.":"Waiting for mcp-pulse serve on port 8765…"}</article>:
      <article>
        <div className="flex items-center gap-3 flex-wrap"><h1>{current.name}</h1><Badge value={current.status}/>
          <button className="primary ml-auto" disabled={busy||s?.method!=="tools/call"||s.direction!=="client"} onClick={()=>s&&replay(s)}>
            <RotateCcw/>{busy?"Replaying…":"Replay Trace"}</button></div>
        <p>{current.intent||"No intent supplied"} · {new Date(current.started*1000).toLocaleString()}</p>
        {error&&<div className="alert">{error}</div>}
        <section>
          <div className="heading"><GitBranch/> Execution waterfall
            <small className="ml-auto">{spans.length} spans</small><small className={count?"red":""}>{count} flagged</small>
            <Clock3/>{duration.toFixed(3)} ms</div>
          <div className="row axis label"><span>Operation</span><div className="flex justify-between">
            {[0,.25,.5,.75,1].map(n=><span key={n}>{Math.round(duration*n)}</span>)}</div><span>Latency</span></div>
          <button className="row root" aria-expanded={expanded} onClick={()=>expand(!expanded)}>
            <span className="flex items-center gap-2"><ChevronRight className={expanded?"rotate-90":""}/>Session</span>
            <span className="extent"/><span>{duration.toFixed(3)} ms</span>
          </button>
          {expanded&&spans.map(x=><button key={x.id} className={"row child "+(x===s?"selected":"")} onClick={()=>select(x.id)}>
            <span className="flex items-center gap-2 min-w-0">{bad(x)?<AlertTriangle className="red"/>:x.method==="tools/call"?<Wrench/>:<Terminal/>}
              <span className="truncate">{x.name}</span></span>
            <span className="track"><i className={bad(x)?"danger":""} style={{left:100*offset(x)/(duration||1)+"%",width:100*(x.latency_ms??0)/(duration||1)+"%"}}/></span>
            <span>{x.latency_ms==null?(x.request&&"id" in Object(x.request)?"—":"event"):x.latency_ms.toFixed(3)+" ms"}</span>
          </button>)}
        </section>
        {s&&<section>
          <div className="heading"><Braces/>{s.name}<small>{s.method}</small>
            <div className="switch ml-auto">{["Payloads","Diff"].map((v,i)=><button key={v} className={diff===!!i?"on":""} onClick={()=>toggle(!!i)}>{v}</button>)}</div>
          </div>
          {Object.entries(s.alerts).map(([k,v])=><div key={k} className="alert"><AlertTriangle/><div><b>{k}</b><div>{v}</div></div></div>)}
          <div className="stats"><span>{s.request_bytes} B <ArrowRight/> {s.response_bytes} B</span>
            <span>≈ {Math.ceil((pretty(s.request).length+pretty(s.response).length)/4)} tokens</span>
            <span>Forwarding {s.overhead_ms.toFixed(3)} ms</span><span>Relevance {s.relevance_score?.toFixed(2)??"—"}</span></div>
          {s.judge&&<p className="px-5 pb-3">Judge · {s.judge}</p>}
          {diff?<Diff span={s}/>:<div className="payload"><Payload key={s.id+"i"} title="JSON input" data={s.request}/><Payload key={s.id+"o"} title="JSON output" data={s.response}/></div>}
        </section>}
      </article>}
    </main>
  </div>
}
