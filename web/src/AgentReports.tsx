import { useState, type ReactNode } from 'react'
import { Pending, useData } from './Observability'
import './agentReports.css'

type Info = {id:string; version:string; fixtures:string; scoring:string; models:string[]; repeats:number}
type Entry = Info & {status:string; count:number; limited:boolean; simulated:boolean}
type Decision = {requested:boolean; expected:boolean; routed:boolean; corrected:boolean; demoted:number
  sources:string[]; checked_sources:string[]; gaps:string[]; missing:string[]}
type Metric = 'attribution'|'coverage'|'research'|'gaps'|'corrections'
type Row = Record<Metric,[number,number]> & {
  id:string; title:string; model:string; repeat:number; passed:boolean; checks:Record<string,boolean>
  error?:string; decisions?:Decision[]; latency_ms:number; cost_ticks:number|null
  false_gaps:number; model_calls:number; tool_calls:number; estimated:boolean
}
type Report = Info & {results:Row[]; tasks?:{id:string;goal:string}[]}
const date=(id:string)=>id.replace(/^(....)(..)(..)T(..)(..)(..)......Z$/, '$1-$2-$3 $4:$5:$6 UTC')
const percent=(n:number,d:number)=>d ? Math.round(100*n/d)+'% ('+n+'/'+d+')' : 'Unavailable'
const labels={
  success:'Tasks passed', attribution:'Matching facts to sources', gaps:'Spotting missing evidence',
  research:'Deciding when to research more', coverage:'Required evidence found', corrections:'Safeguard interventions',
}
type Score = Metric|'success'
const measures=Object.keys(labels) as Score[]
const money=(ticks:number)=>'$'+(ticks/1e10).toLocaleString('en-US',{maximumFractionDigits:8})
const failed=(row:Row)=>Object.keys(row.checks).filter(k=>!row.checks[k]).join(', ')
function score(rows:Row[],key:Score){
  let n=0,d=0
  for(const row of rows){
    if(row.error) continue
    const [a,b]=key==='success' ? [Number(row.passed),1] : row[key]
    n+=a; d+=b
  }
  return {n,d,label:labels[key],value:percent(n,d)}
}

export function EvaluationTabs({children}:{children:ReactNode}){
  const [agents,set]=useState(false)
  return <main className="detail dashboard">
    <h1>Evaluations</h1>
    <div className="trace-tabs" role="group" aria-label="Evaluation views">
      <button aria-pressed={!agents} onClick={()=>set(false)}>Run history</button>
      <button aria-pressed={agents} onClick={()=>set(true)}>Agent evals</button>
    </div>
    {agents ? <AgentReports developer/> : children}
  </main>
}

export function AgentReports({developer=false}:{developer?:boolean}){
  const url='/evaluations/'+(developer?'benchmarks':'reports')
  const [revision,refresh]=useState(0)
  const {value:list,error}=useData<Entry[]>(url,revision)
  const [id,pick]=useState('')
  const [model,filter]=useState('')
  const [version,setVersion]=useState('')
  const [day,setDay]=useState('')
  const available=list?.filter(r=>(!model||r.models.includes(model))&&(!version||r.version===version)&&date(r.id).startsWith(day))
  const current=available?.find(r=>r.id===id)??available?.[0]
  const detail=useData<Report>(current?url+'/'+current.id:'',revision)
  if(!list) return <Pending error={error}/>
  return <>
    <div className="trace-tabs report-filter">
      {developer && <>
        <select aria-label="Filter by model" value={model} onChange={e=>filter(e.target.value)}>
          <option value="">All models</option>{[...new Set(list.flatMap(r=>r.models))].map(m=><option key={m}>{m}</option>)}
        </select>
        <select aria-label="Benchmark version" value={version} onChange={e=>setVersion(e.target.value)}>
          <option value="">All versions</option>{[...new Set(list.map(r=>r.version))].map(v=><option key={v} value={v}>v{v}</option>)}
        </select>
        <input aria-label="Filter by UTC date" type="date" value={day} onChange={e=>setDay(e.target.value)}/>
      </>}
      {current && <select aria-label="Report history" value={current.id} onChange={e=>pick(e.target.value)}>
        {available?.map((r,i)=><option key={r.id} value={r.id}>{!i?'Latest · ':''}{date(r.id)}{developer?' · '+r.status+(r.simulated?' · simulation':'')+(r.limited?' · limited':''):''}</option>)}
      </select>}
      <button onClick={()=>refresh(revision+1)}>Refresh</button>
    </div>
    {!current ? <section><h2>{list.length?'No matching benchmarks':developer?'No agent benchmarks yet':'No report published yet'}</h2>
      <p>{developer?'Run a paid benchmark from the CLI with hermes benchmark --model grok:MODEL_ID.':'The first full benchmark will appear here with a breakdown of how Hermes handled each task.'}</p>
    </section> : !detail.value ? <Pending error={detail.error}/> :
      <ReportView key={current.id} data={detail.value} entry={current} developer={developer} filter={model} history={list}/>}
  </>
}

function ReportView({data,entry,developer,filter,history}:{data:Report;entry:Entry;developer:boolean;filter:string;history:Entry[]}){
  const [selection,choose]=useState('')
  const [preview,toggle]=useState(false)
  const [details,expand]=useState(false)
  const model=selection||filter||data.models[0]
  const rows=data.results.filter(r=>r.model===model&&!r.error)
  const scores=measures.slice(0,4).map(k=>score(rows,k))
  const example=rows.find(r=>!r.passed)
  const ranked=scores.slice(1).filter(s=>s.d).sort((a,b)=>b.n/b.d-a.n/a.d)
  const best=ranked[0], weak=ranked.at(-1)
  const published=entry.status==='published'||(entry.status==='complete'&&!entry.limited&&!entry.simulated)
  const simple=!developer||preview
  return <>
    {developer && <section>
      <div className="row"><h2>Benchmark v{data.version} · {entry.status}</h2>
        {published && <button aria-pressed={preview} onClick={()=>toggle(!preview)}>{preview?'Back to diagnostics':'Preview report'}</button>}</div>
      <p>{entry.count} of {(data.tasks?.length??0)*data.repeats*data.models.length} attempts recorded · {published?'Full benchmark':'Unpublished'}</p>
      {entry.status!=='complete' && <p>Incomplete results. Provider and execution errors are excluded from scores.</p>}
    </section>}
    {simple && <section className="agent-summary">
      <small>Fixed research scenarios · {date(data.id)}</small>
      <h2>How did Hermes perform?</h2>
      <div className="trace-tabs">{data.models.map(m=><button key={m} aria-pressed={m===model} onClick={()=>choose(m)}>{m}</button>)}</div>
      <p>Hermes passed <b>{scores[0].n} of {scores[0].d}</b> tests with this model. These tests use simulated market data and include research tasks and individual decisions.</p>
      <div className="agent-scores">{scores.map(s=><div key={s.label}>
        <div className="row"><span>{s.label}</span><b>{s.value}</b></div>
        {!!s.d && <progress aria-label={s.label} value={s.n} max={s.d}/>}
      </div>)}</div>
      {best && best.n>0 && <p><b>Strongest result</b> · {best.label} succeeded in {best.n} of {best.d} checks.</p>}
      {weak && weak.n<weak.d && <p><b>Room to improve</b> · {weak.label} failed in {weak.d-weak.n} of {weak.d} checks.</p>}
      {example && <p><b>Example</b> · “{example.title}” failed. {explain(example)}</p>}
      <p className="agent-note">These checks cannot verify every sentence or predict investment returns. Small samples can vary between runs.</p>
      <button aria-expanded={details} onClick={()=>expand(!details)}>{details?'Hide':'Show'} technical details</button>
    </section>}
    {(!simple||details) && <Comparison data={data} developer={!simple} history={history} entry={entry}/>}
  </>
}

function explain(r:Row){
  const messages:Record<string,string>={completed:'The run did not finish.',tools:'Some required evidence was missing.',
    intent:'The response did not follow the requested actions or scope.',watchlist:'The saved assets differed from the request.',
    export:'The report was missing or incomplete.',decision:'The Analyst made the wrong choice about continuing research.',
    gap:'The Analyst did not identify the missing information correctly.'}
  return messages[Object.keys(r.checks).find(k=>!r.checks[k])??'']
}

function Comparison({data,developer,history,entry}:{data:Report;developer:boolean;history:Entry[];entry:Entry}){
  const [baseline,set]=useState('')
  const [selected,inspect]=useState('')
  const prior=useData<Report>(baseline&&'/evaluations/benchmarks/'+baseline)
  const groups=data.models.map(m=>data.results.filter(r=>r.model===m&&!r.error))
  const tasks=[...new Set(data.results.map(r=>r.id))]
  const compatible=history.filter(h=>h.id!==data.id&&h.status==='complete'&&h.version===data.version&&h.fixtures===data.fixtures&&h.scoring===data.scoring&&h.repeats===data.repeats&&h.simulated===entry.simulated&&h.models.some(m=>data.models.includes(m)))
  const matching=prior.value?.tasks?.map(t=>t.id).join()===data.tasks?.map(t=>t.id).join()
  const complete=entry.status==='complete'||entry.status==='published'
  const priced=complete&&groups.every(g=>g.length&&g.every(r=>r.cost_ticks!=null))
  const metric=(title:string,fn:(rows:Row[])=>string|number)=><tr key={title}><td>{title}</td>{groups.map((g,i)=><td key={i}>{g.length?fn(g):'—'}</td>)}</tr>
  const header=<thead><tr><th>Measure</th>{data.models.map(m=><th key={m}>{m}</th>)}</tr></thead>
  return <>
    <section><h2>Model results</h2>
      <p>Suite v{data.version} · Fixtures v{data.fixtures} · Scoring v{data.scoring} · {data.repeats} run(s) per task</p>
      <div className="scroll"><table>{header}<tbody>
        {measures.map(k=>metric(labels[k],g=>score(g,k).value))}
        {metric('Incorrect gap reports',g=>g.reduce((n,r)=>n+r.false_gaps,0))}
        {metric('Model calls',g=>g.reduce((n,r)=>n+r.model_calls,0))}
        {metric('Tool calls',g=>g.reduce((n,r)=>n+r.tool_calls,0))}
        {metric('Mean time per attempt',g=>Math.round(g.reduce((n,r)=>n+r.latency_ms,0)/g.length)+' ms')}
        {metric('Model cost per pass',g=>{const n=g.filter(r=>r.passed).length;return priced&&n?money(g.reduce((a,r)=>a+r.cost_ticks!,0)/n):'—'})}
        {data.repeats>1&&complete&&metric('Consistent pass/fail across repeats',g=>percent(tasks.filter(id=>new Set(g.filter(r=>r.id===id).map(r=>r.passed)).size===1).length,tasks.length))}
      </tbody></table></div>
      {!priced?<p>Cost comparison unavailable because results or pricing are incomplete.</p>:
        <p>Model costs include all attempts divided by passes. {data.results.some(r=>r.estimated)?'Includes estimated charges.':'Uses provider-reported charges.'}</p>}
      <p>Source checks match the Analyst’s asset references and checked facts to tool evidence. Gap checks count decisions with missing reads. Research checks compare requests before safeguards with expected decisions. Interventions include changed briefs and blocked retries.</p>
    </section>
    <section><h2>Individual tests</h2>
      {developer&&complete&&<label>Baseline<select value={baseline} onChange={e=>set(e.target.value)}><option value="">No comparison</option>
        {compatible.map(h=><option key={h.id} value={h.id}>{date(h.id)}</option>)}</select></label>}
      {baseline&&(!prior.value?<Pending error={prior.error}/>:!matching&&<p>Different task sets. Comparison unavailable.</p>)}
      <div className="scroll"><table><thead><tr><th>Task</th>{data.models.map(m=><th key={m}>{m}</th>)}</tr></thead><tbody>
        {tasks.flatMap(id=>Array.from({length:data.repeats},(_,i)=>{
          const matches=(r:Row)=>r.id===id&&r.repeat===i+1
          const row=data.results.find(matches)
          if(!row)return null
          return <tr key={id+'-'+i}><td><button aria-pressed={selected===id} onClick={()=>inspect(id)}>{row.title}{data.repeats>1?' · '+(i+1):''}</button></td>
            {data.models.map(m=>{
              const r=data.results.find(t=>matches(t)&&t.model===m)
              const old=matching&&prior.value?.results.find(t=>matches(t)&&t.model===m)
              return <td key={m} className={r&&!r.passed?'regression':''}>{!r?'Pending':r.error?r.error+' error':old&&old.passed!==r.passed?r.passed?'Recovered':'Regressed':r.passed?'Pass':'Fail'}</td>
            })}</tr>
        }))}</tbody></table></div>
      {selected&&<div className="inspection"><h3>{selected}</h3>
        {developer&&<p>{data.tasks?.find(t=>t.id===selected)?.goal}</p>}
        {data.results.filter(r=>r.id===selected).map(r=><div key={r.model+r.repeat}>
          <b>{r.model} · Run {r.repeat}</b>
          {r.error?<p>{r.error} error</p>:<>
            <p>{r.passed?'Passed':'Failed checks · '+failed(r)} · {r.latency_ms} ms</p>
            <p>{measures.slice(1).filter(k=>score([r],k).d).map(k=>labels[k]+' '+score([r],k).value).join(' · ')}</p>
            {developer&&r.decisions?.map((d,i)=><p key={i}>Round {i+1} · Requested {d.requested?'more research':'stop'} · Expected {d.expected?'more research':'stop'} · Routed to {d.routed?'research':'actions'} · {d.demoted} watches demoted<br/>
              Sources {d.sources.join(', ')||'none'} → {d.checked_sources.join(', ')||'none'}<br/>
              Reported gaps {d.gaps.join(', ')||'none'} · Missing reads {d.missing.join(', ')||'none'}</p>)}
          </>}
        </div>)}
      </div>}
    </section>
  </>
}
