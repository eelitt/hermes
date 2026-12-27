import { useEffect, useState } from 'react'
import { request, type Run } from './runs'
import './observability.css'

type Cost = { coverage_incomplete?:boolean; reported_calls:number; estimated_calls:number; actual_ticks: number; estimated_ticks: number; known_ticks: number|null; unpriced: number; calls: number; model_calls: number; usage_incomplete: boolean }
type Usage = {prompt_tokens?: number|null; completion_tokens?: number|null}
type Span = Usage & {
  id: string; sequence?: number; parent_id?: string; model_id?: string; kind: string; name: string
  started_at?: string; duration_ms?: number; status: string; cost?: Cost; cost_ticks?: number
  provider?: string; error_code?: string; retry?: boolean; attempt?: number; research_round?: number; phase?: string; mode?: string
}
type Summary = { research_quality?: string | null; id: string; model: string; started_at?: string; status: string; cost: Cost; usage: Usage; active_ms?: number; known_active_ms?:number; timing_incomplete?:boolean; history_incomplete?:boolean; elapsed_ms?: number; legacy: boolean; rounds?: number }
type Trace = Summary & {spans: Span[]; trace_id?: string}
type Distribution = {n:number; median:number|null; p95:number|null; mean:number|null}
type Group = Cost & Usage & {name:string}
type Tool = Group & {success:number;confirmed:number;uncertain:number;latency:Distribution}
type Metrics = {
  history_incomplete:number; timing_incomplete:number
  runs:Summary[]; tools:Tool[]; nodes:Group[]; models:Group[]; cost:Cost; usage:Usage; legacy:number
  terminal:number; completed:number; cancelled:number; refused:number; latency:Distribution; rounds:Distribution
  depths:Record<string,number>; turns:Distribution; checker:Record<string,number>; wait:Distribution
  approved:number; manual:number; automatic:number; retries:number; requests:number
}
type Report = {id:string;tasks:number;passed:number;models:string[];latency:Distribution;cost:Cost;legacy:boolean}
type Task = {passed:boolean;latency_ms:number;timeline?:Trace;schema_retries:number;checker:Record<string,number>}
type Evaluation = Report & {results:Record<string,Task>;metrics:Metrics}
const money = (ticks?:number|null) => ticks == null ? '—' : '$'+(ticks / 1e10).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:10})
const ms = (value?:number|null) => value == null ? '—' : value < 1000 ? value+' ms' : (value/1000).toFixed(2)+' s'
const pct = (n:number,total:number) => total ? Math.round(100*n/total)+'% ('+n+'/'+total+')' : '—'
const tokens = (u:Usage) => (u.prompt_tokens ?? '—')+' / '+(u.completion_tokens ?? '—')
const label = (name:string) => name.replaceAll('_',' ')
const stamp = (id:string) => id.replace(/^(....)(..)(..)T(..)(..)(..)......Z$/, '$1-$2-$3 $4:$5:$6 UTC')

export function useData<T>(url:string, revision?:unknown, extra?:unknown) {
  const [result,set] = useState<{url:string;value?:T;error?:string;unreadable?:number}>({url:''})
  useEffect(() => {
    if (!url) return
    let cancelled = false
    request(url).then(async r => {
      const value=await r.json()
      if (!cancelled) set({url,value,unreadable:Number(r.headers.get('X-Hermes-Unreadable-Reports'))})
    }).catch(err => {if (!cancelled) set({url,error:err.message})})
    return () => {cancelled=true}
  },[url,revision,extra])
  return result.url===url ? result : {url:''}
}
export function Pending({error}:{error?:string}) {
  return error ? <p role="alert">{error}</p> : <p role="status">Loading…</p>
}
const partial = (cost:Cost) => cost.coverage_incomplete || cost.unpriced>0
const subtotal = (cost:Cost) => money(cost.known_ticks)+(partial(cost) ? ' (partial)' : '')
const active = (r:Summary) => r.timing_incomplete ? ms(r.known_active_ms)+' (partial)' : ms(r.active_ms)
function Charges({cost,usage}:{cost:Cost;usage:Usage}) {
  return <div className="metrics">
    <span>Known cost<b>{subtotal(cost)}</b></span>
    <span>Reported<b>{!cost.reported_calls ? '—' : money(cost.actual_ticks)}</b></span>
    <span>Estimated<b>{!cost.estimated_calls ? '—' : money(cost.estimated_ticks)}</b></span>
    <span>Priced calls<b>{cost.coverage_incomplete?'Unknown coverage':pct(cost.calls-cost.unpriced,cost.calls)}</b>{cost.unpriced} unpriced</span>
    <span>Total tokens<b>{usage.prompt_tokens == null || usage.completion_tokens == null ? '—' : (usage.prompt_tokens+usage.completion_tokens).toLocaleString()}</b></span>
    <span>Input / output tokens<b>{tokens(usage)}</b>{cost.usage_incomplete && 'Partial usage'}</span>
  </div>
}

const title = (s:Span) => [
  s.kind==='model' ? 'Model call' : s.kind==='approval' ? 'Approval · '+s.name : s.name,
  s.phase, s.kind==='node' && s.research_round && 'Round '+s.research_round,
  s.kind==='tool' && s.provider, s.error_code, s.retry && 'Retry',s.mode
].filter(Boolean).join(' · ')

export function LiveTrace({url,progress,run}:{url:string;progress:unknown;run:Run}) {
  const {value,error} = useData<Trace>(url+'/trace',progress,run.status==='running' ? run : run.status)
  return value ? <Timeline trace={value}/> : <Pending error={error}/>
}
function Timeline({trace}:{trace:Trace}) {
  const [filter,choose] = useState('')
  const [collapsed,toggle] = useState<string[]>([])
  const [selected,select] = useState('')
  const {spans,cost} = trace
  const byId = new Map(spans.map(s => [s.id,s]))
  function status(s: Span) {
    if (s.status === 'interrupted') return 'Approval pause'
    const node = s.kind === 'model' ? byId.get(s.parent_id ?? '') : s
    if (s.status === 'schema' && node && spans.some(later =>
      later.kind === 'node' && later.name === node.name && later.retry &&
      later.status === 'ok' && spans.indexOf(later) > spans.indexOf(node))) return 'Recovered'
    return s.status
  }
  const failed = (s:Span) => ['failed','schema','timeout','upstream','uncertain','cancelled'].includes(status(s))
  const focus = byId.get(selected)
  const related = focus?.model_id && byId.get(focus.model_id)
  const dates = spans.filter(s=>s.started_at).map(s=>Date.parse(s.started_at!))
  const start = Math.min(...dates)
  const offset = (s:Span) => s.started_at ? Math.max(0,Date.parse(s.started_at)-start) : 0
  const width = Math.max(1,...spans.map(s=>offset(s)+(s.duration_ms||0)))
  function render(s:Span,depth=0):React.ReactNode {
    const children = filter ? [] : spans.filter(child=> (child.model_id || child.parent_id)===s.id)
    const closed = collapsed.includes(s.id)
    return <div key={s.id}>
      <div className={'span-row'+(selected===s.id?' picked':'')+(failed(s)?' issue':'')}>
        <div style={{paddingLeft:depth*12}}>
          {children.length>0 && <button aria-expanded={!closed} aria-label={'Toggle '+title(s)}
            onClick={()=>toggle(closed ? collapsed.filter(k=>k!==s.id) : [...collapsed,s.id])}>{closed?'▸':'▾'}</button>}
          <button onClick={()=>select(s.id)} aria-pressed={selected===s.id}>{title(s)}</button>
        </div>
        <div className="track">{s.started_at && <i style={{left:offset(s)*100/width+'%',width:(s.duration_ms||0)*100/width+'%'}}/>}</div>
        <span>{status(s)}</span><span>{ms(s.duration_ms)}</span><span>{money(s.cost?.known_ticks ?? s.cost_ticks)}</span>
      </div>
      {!closed && children.map(c=>render(c,depth+1))}
    </div>
  }
  const visible = spans.filter(s => !filter ? !s.parent_id : filter==='errors' ? failed(s) : filter==='retry' ? s.retry : s.kind===filter)
  return <section className="inspector">
    <h2>Execution trace</h2>
    {trace.research_quality === 'insufficient_evidence' && <p role="alert">Research failed because there was insufficient evidence.</p>}
    {trace.research_quality === 'partial' && <p>Partial research. Manual export only.</p>}
    {trace.history_incomplete && <p role="status">Incomplete history. Only recovered totals and available calls are shown.</p>}
    <p>{active(trace)} active · {ms(trace.elapsed_ms)} elapsed · {cost.model_calls} model calls · {cost.calls-cost.model_calls} tools</p>
    {trace.trace_id && <small>OTLP trace · {trace.trace_id}</small>}
    {trace.legacy && <p>Legacy trace. Call links, timing and charges may be unavailable.</p>}
    <Charges cost={cost} usage={trace.usage}/>
    <div className="trace-tabs">{Object.entries({'':'All',model:'Models',tool:'Tools',approval:'Approvals',retry:'Retries',errors:'Issues'}).map(([k,v])=>
      <button key={k} aria-pressed={filter===k} onClick={()=>choose(k)}>{v}</button>)}</div>
    <small>Choose a step to inspect it. Node costs include their calls. Tool rows show direct fees only.</small>
    <div className="span-row headings"><span>Step</span><span className="track">Elapsed time</span><span>Status</span><span>Duration</span><span>USD</span></div>
    {visible.map(s=>render(s))}
    {!visible.length && <p>No matching steps.</p>}
    {focus && <div className="inspection">
      <div className="row"><h3>{title(focus)}</h3><button onClick={()=>select('')}>Close</button></div>
      {related && <button onClick={()=>select(related.id)}>Model call #{related.sequence} · {tokens(related)} tokens · {money(related.cost_ticks)}</button>}
      {spans.filter(s=>s.model_id===focus.id).map(s=><button key={s.id} onClick={()=>select(s.id)}>{s.name}</button>)}
      <dl>{Object.entries(focus).filter(([k,v])=>v!=null && !['parent_id','id','model_id','cost'].includes(k)).map(([k,v])=>
        <div key={k}><dt>{label(k)}</dt><dd>{typeof v==='object'? JSON.stringify(v):String(v)}</dd></div>)}</dl>
    </div>}
  </section>
}

function Breakdown({data}:{data:Metrics}) {
  const sum = (field:'success'|'confirmed'|'uncertain')=>data.tools.reduce((n,t)=>n+t[field],0)
  return <>
    <section><h2>Usage and cost</h2>
      <Charges cost={data.cost} usage={data.usage}/>
      {[['Model',data.models],['Node',data.nodes]].map(([label,rows])=>
        <div className="scroll" key={String(label)}><table><thead><tr><th>{String(label)}</th><th>Input / output</th><th>Calls</th><th>Known cost</th><th>Unpriced</th></tr></thead>
          <tbody>{(rows as Group[]).map(r=><tr key={r.name}><td>{r.name}</td><td>{tokens(r)}{r.usage_incomplete && ' (partial)'}</td><td>{r.calls}</td><td>{subtotal(r)}</td><td>{r.unpriced}</td></tr>)}</tbody>
        </table></div>)}
      {data.legacy>0 && <small>{data.legacy} legacy runs have limited call detail.</small>}
    </section>
    <section><h2>Tool reliability</h2>
      <p>Successful confirmed calls {pct(sum('success'),sum('confirmed'))} · {sum('uncertain')} uncertain writes</p>
      <div className="scroll"><table><thead><tr><th>Tool</th><th>Success</th><th>Median</th><th>P95</th><th>Direct fees</th><th>Unpriced</th></tr></thead>
        <tbody>{data.tools.map(t=><tr key={t.name}><td>{t.name}</td><td>{pct(t.success,t.confirmed)}</td><td>{ms(t.latency.median)}</td><td>{ms(t.latency.p95)} <small>n={t.latency.n}</small></td><td>{money(t.known_ticks)}</td><td>{t.unpriced}</td></tr>)}</tbody>
      </table></div>
    </section>
    <section><h2>Research and decisions</h2>
      <div className="metrics">
        <span>Mean rounds<b>{data.rounds.mean??'—'}</b>{data.rounds.n} in-scope runs</span>
        <span>Mean turns<b>{data.turns.mean??'—'}</b></span>
        <span>Schema retries<b>{pct(data.retries,data.requests)}</b></span>
        <span>Manual approval<b>{pct(data.approved,data.manual)}</b></span>
        <span>Automatic share<b>{pct(data.automatic,data.manual+data.automatic)}</b></span>
        <span>Wait median / P95<b>{ms(data.wait.median)} / {ms(data.wait.p95)}</b>{data.wait.n} decisions</span>
      </div>
      {Object.entries(data.depths).map(([k,v])=><div className="row" key={k}>{k} research rounds <b>{v} runs</b></div>)}
      <h3>Checker interventions</h3>{Object.entries(data.checker).map(([k,v])=><div className="row" key={k}>{label(k)}<b>{v}</b></div>)}
    </section>
  </>
}
function Trend({values,name}:{values:(number|null|undefined)[];name:string}) {
  const max=Math.max(1,...values.map(x=>x??0))
  return <div><small>{name} · oldest to newest</small>
    <svg role="img" aria-label={name} width="100%" height="80" viewBox={'0 0 '+values.length*10+' 80'} preserveAspectRatio="none">
      {values.map((v,i)=>v==null?null:<rect key={i} x={i*10+1} y={79-75*v/max} width={8} height={1+75*v/max} rx="1"/>)}
    </svg>
  </div>
}

export function Operations({open}:{open:(id:string)=>void}) {
  const [filters,set] = useState({days:'7',model:'',tool:'',status:''})
  const [refresh,reload]=useState(0)
  const {value:data,error} = useData<Metrics>('/observability/metrics?'+new URLSearchParams(filters),refresh)
  const rows=data?.runs||[]
  const history=rows.slice().reverse()
  return <main className="detail dashboard">
    <div className="row"><h1>Operations</h1><button onClick={()=>reload(refresh+1)}>Refresh</button></div>
    <div className="trace-tabs">
      <select aria-label="Period" value={filters.days} onChange={e=>set({...filters,days:e.target.value})}>
        <option value="1">Last 24 hours</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option><option value="all">All history</option>
      </select>
      <select aria-label="Status" value={filters.status} onChange={e=>set({...filters,status:e.target.value})}>
        <option value="">All statuses</option>{['completed','failed','cancelled','running','interrupted'].map(k=><option key={k}>{k}</option>)}
      </select>
      {(['model','tool'] as const).map(k=><input key={k} aria-label={k} placeholder={'Exact '+k+' name'} value={filters[k]} onChange={e=>set({...filters,[k]:e.target.value})}/>)}
    </div>
    {!data ? <Pending error={error}/> : !rows.length ? <section>No matching runs.</section> : <>
      <section><h2>Run health</h2><div className="metrics">
        {(data.history_incomplete>0 || data.timing_incomplete>0) && <span>Incomplete history<b>{data.history_incomplete} runs</b>{data.timing_incomplete} with partial timing</span>}
        <span>Completion<b>{pct(data.completed,data.terminal)}</b></span>
        <span>Refused<b>{data.refused}</b></span><span>Cancelled<b>{data.cancelled}</b></span>
        <span>Active median / P95<b>{ms(data.latency.median)} / {ms(data.latency.p95)}</b>{data.latency.n} timed runs</span>
      </div>
      <div className="trends"><Trend name="Active time" values={history.map(r=>r.active_ms)}/><Trend name="Known cost" values={history.map(r=>r.cost.known_ticks)}/></div>
      </section>
      <section><h2>Runs · {rows.length}</h2><div className="scroll"><table>
        <thead><tr><th>Run</th><th>Status</th><th>Model</th><th>Rounds</th><th>Active</th><th>Known cost</th></tr></thead>
        <tbody>{rows.map(r=><tr key={r.id}><td><button title="Open execution trace" onClick={()=>open(r.id)}>{r.id}</button><br/><small>{r.started_at && new Date(r.started_at).toLocaleString()}</small></td>
          <td>{r.status}{r.history_incomplete && ' · Incomplete history'}</td><td>{r.model}</td><td>{r.rounds??'—'}</td><td>{active(r)}</td><td>{subtotal(r.cost)}</td></tr>)}</tbody>
      </table></div></section>
      <Breakdown data={data}/>
    </>}
  </main>
}

function delta(now?:number|null,base?:number|null,format=ms) {
  if(now==null || base==null) return '—'
  return <b className={now>base?'regression':''}>{now>base?'+':now<base?'−':''}{format(Math.abs(now-base))}</b>
}
function costDelta(now?:Trace,old?:Trace) {
  if (!now || !old || now.legacy || old.legacy) return '— No comparable history'
  if (partial(now.cost) || partial(old.cost)) return '— Partial coverage'
  if (now.cost.known_ticks==null || old.cost.known_ticks==null) return '— Unknown cost'
  return delta(now.cost.known_ticks,old.cost.known_ticks,money)
}
export function Evaluations() {
  const [id,pick]=useState('')
  const [baseline,compare]=useState('')
  const [task,inspect]=useState('')
  const {value:reports,error,unreadable}=useData<Report[]>('/evaluations')
  const current=id || reports?.[0]?.id || ''
  const report=useData<Evaluation>(current && '/evaluations/'+current)
  const before=useData<Evaluation>(baseline && '/evaluations/'+baseline)
  const data=report.value
  const selected=data?.results[task] ?? before.value?.results[task]
  const tasks=new Set([...Object.keys(data?.results??{}),...Object.keys(before.value?.results??{})])
  return <>
    {!!unreadable && <p role="status">Unreadable reports skipped · {unreadable}</p>}
    {!reports ? <Pending error={error}/> : !reports.length ? <section>No saved golden evaluations.</section> : <>
      <section><h2>Golden task history</h2><div className="scroll"><table>
        <thead><tr><th>Report</th><th>Model</th><th>Pass rate</th><th>Median</th><th>Known cost</th></tr></thead>
        <tbody>{reports.map(r=><tr key={r.id}><td><button aria-pressed={current===r.id} onClick={()=>{pick(r.id);inspect('');if(baseline===r.id)compare('')}}>{stamp(r.id)}</button></td>
          <td>{r.models.join(', ')}</td><td>{pct(r.passed,r.tasks)}</td><td>{ms(r.latency.median)}</td><td>{subtotal(r.cost)}</td></tr>)}</tbody>
      </table></div></section>
      {!data ? <Pending error={report.error}/> : <>
        <section><h2>{stamp(current)}</h2>
          <label>Compare with <select value={baseline} onChange={e=>compare(e.target.value)}>
            <option value="">No comparison</option>{reports.filter(r=>r.id!==current).map(r=><option key={r.id} value={r.id}>{stamp(r.id)}</option>)}
          </select></label>
          {baseline && !before.value && <Pending error={before.error}/>}
          <div className="scroll"><table><thead><tr><th>Task</th><th>Result</th><th>Latency</th><th>Known cost</th>{baseline && <><th>Δ time</th><th>Δ cost</th></>}</tr></thead>
            <tbody>{Array.from(tasks).map(name=>{
              const t=data.results[name]
              const old=before.value?.results[name]
              const change=!t?'Missing':before.value && !old?'Added':old?.passed && !t.passed?'Regression':old && !old.passed && t.passed?'Recovered':''
              const result=t ? (t.passed?'Passed':'Failed') : ''
              return <tr key={name}><td><button aria-pressed={task===name} onClick={()=>inspect(name)}>{name}</button></td>
                <td className={t && !t.passed?'regression':''}>{change==='Added'?change+' · '+result:change||result}</td>
                <td>{ms(t?.latency_ms)}</td><td>{t?.timeline?subtotal(t.timeline.cost):'—'}</td>
                {baseline && <><td>{delta(t?.latency_ms,old?.latency_ms)}</td><td>{costDelta(t?.timeline,old?.timeline)}</td></>}
              </tr>
            })}</tbody></table></div>
          {selected && <><h3>{task}{!data.results[task] && ' · Baseline only'}</h3>
            {Object.entries(selected).filter(([k])=>k!=='timeline').map(([k,v])=><div className="row" key={k}>{label(k)}<b>{v==null?'—':typeof v==='object'?JSON.stringify(v):String(v)}</b></div>)}
            {!selected.timeline && <p>Legacy report. No saved timeline.</p>}
          </>}
        </section>
        {selected?.timeline && <Timeline key={task} trace={selected.timeline}/>}
        {!data.legacy && <Breakdown data={data.metrics}/>}
      </>}
    </>}
  </>
}
