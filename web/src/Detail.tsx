import { LiveTrace } from './Observability'
import { Journal, observation } from './Journal'
import { Timeline } from './Activity'
import { useRef, useState } from 'react'
import {
  path, request, labels, type Brief, type Candidate, type Proposal, type Run, type useRuns,
} from './runs'
import { outcome, approvalFields, approvalTitle, factLabel, statusText, keyFacts } from './plain'

function Asset({ asset }: { asset: Brief | Candidate }) {
  const brief = 'facts' in asset ? asset : null
  return <article>
    <h3>{asset.symbol} · {asset.name} <small>{asset.asset_type}</small></h3>
    {brief && <>
      <p>{brief.what_it_is}</p>
      <p><b>Disposition:</b> {brief.disposition} · Already watched: {brief.already_watched == null ? 'unknown' : brief.already_watched ? 'yes' : 'no'}</p>
      {brief.prior_thesis && <p>Prior thesis: {brief.prior_thesis}</p>}
      <small>{brief.source}</small>
      {brief.facts.map((fact, i) => <div className="fact" key={i}>
        <b>{fact.field.replaceAll('_', ' ')}: {fact.value}</b>
        <small>{fact.source} {fact.as_of}</small>
      </div>)}
    </>}
    {asset.thesis && <p>{asset.thesis}</p>}
    <p><b>Confidence:</b> {asset.confidence} {brief?.confidence_basis}</p>
    {asset.risks.length > 0 && <><b>Risks</b><ul>{asset.risks.map((risk,i) => <li key={i}>{risk}</li>)}</ul></>}
    {asset.entry_criteria && <p><b>Entry criteria:</b> {asset.entry_criteria}</p>}
    <p><b>Flip if:</b> {asset.flip_if}</p>
  </article>
}

function Arguments({ action }: { action: Proposal }) {
  return <>
    <small>{action.action_id}</small>
    <p>{action.reason}</p>
    <dl>{Object.entries(action.arguments).map(([key,value]) => <div key={key}>
      <dt>{key}</dt>
      <dd><pre>{typeof value === 'string' ? value : JSON.stringify(value, null, 2)}</pre></dd>
    </div>)}</dl>
  </>
}

function Export({ run, developer }: { run: Run; developer: boolean }) {
  const [text, setText] = useState<string | null>(null)
  const [error, setError] = useState('')
  async function read() {
    setError('')
    try {
      setText(await (await request(`${path(run.id)}/export`)).text())
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return <section>
    <div className="row">
      <h2>{developer ? 'Markdown export' : 'Research report'}</h2>
      <button onClick={read}>{developer ? 'View export' : 'Read the report'}</button>
    </div>
    {developer && <small>{run.artifact_path}</small>}
    {error && <p role="alert">{developer ? error : "The report isn't ready yet."}</p>}
    {text !== null && <pre>{text}</pre>}
  </section>
}

function PlainAsset({ asset }: { asset: Brief }) {
  const watch = asset.disposition === 'watch'
  return <article className="plain-asset">
    <div className="row">
      <h3>{asset.name} <small>{asset.symbol}</small></h3>
      <span className="status">{watch ? 'Watchlist candidate' : 'No watchlist proposal'}</span>
    </div>
    {asset.what_it_is && asset.what_it_is !== 'unknown' && <p>{asset.what_it_is}</p>}
    <p>Already on your watchlist: {asset.already_watched == null ? 'unknown' : asset.already_watched ? 'yes' : 'no'}</p>
    {keyFacts(asset.facts).map((fact, i) => <div className="fact" key={i}>
      <b>{factLabel(fact.field)}</b><span>{observation(asset, fact)}</span>
    </div>)}
    {asset.thesis && <p>{asset.thesis}</p>}
    {asset.risks.length > 0 && <><b>Risks</b><ul>{asset.risks.map((risk, i) => <li key={i}>{risk}</li>)}</ul></>}
    {asset.entry_criteria && <p><b>Entry criteria:</b> {asset.entry_criteria}</p>}
    <p><b>What would change this:</b> {asset.flip_if}</p>
  </article>
}

function PlainApproval({ action }: { action: Proposal }) {
  return <>
    <h2>{approvalTitle(action)}</h2>
    <p>{action.reason}</p>
    <dl className="plain-args">{approvalFields(action).map(([label, value]) => <div key={label}>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>)}</dl>
  </>
}

type Props = Pick<ReturnType<typeof useRuns>, 'post' | 'busy' | 'progress'> & { run: Run; developer: boolean; initialTrace: boolean; edit: () => void; board: () => void }

export function Detail({ run, post, busy, progress, developer, initialTrace, edit, board }: Props) {
  const [trace, setTrace] = useState(initialTrace)
  const { pending_interrupt: pending, analysis, plan } = run
  const url = path(run.id)
  function decide(approved: boolean) {
    if (!pending) return
    const { action_id, tool_name } = pending
    post(`${url}/approval`, { action_id, tool_name, approved })
  }
  const confirm = useRef<HTMLDialogElement>(null)
  const problem = outcome(run)
  const stop = () => post(url + '/cancel')
  const controls = <div className="buttons">
    <button onClick={board}>Board</button>
    <dialog className="confirm" ref={confirm} aria-labelledby="stop-title">
      <h2 id="stop-title">Stop this research?</h2>
      <p>Previously completed saves and exports will remain.</p>
      <div className="buttons">
        <button onClick={() => confirm.current?.close()}>Continue research</button>
        <button disabled={busy || !['planning','researching','analyzing','awaiting_approval'].includes(run.stage)}
          onClick={() => { confirm.current?.close(); stop() }}>Stop research</button>
      </div>
    </dialog>
    {['queued', 'planning', 'researching', 'analyzing', 'awaiting_approval'].includes(run.stage) &&
      <button disabled={busy} onClick={() => run.stage === 'queued' ? stop() : confirm.current?.showModal()}>{developer ? 'Cancel' : 'Stop'}</button>}
    {run.stage === 'stopped' &&
      <button disabled={busy} className="primary" onClick={() => post(`${url}/resume`)}>Resume research</button>}
  </div>
  const explanation = problem && <section className="outcome">
    <h2>{statusText(run)}</h2>
    <p>{problem}</p>
    <button onClick={edit}>{plan?.in_scope === false || run.stage === 'stopped' ? 'Edit goal' : 'Start again'}</button>
  </section>
  const decisions = pending && <div className="buttons">
    <button disabled={busy} onClick={() => decide(false)}>{developer ? 'Reject' : 'Skip'}</button>
    <button disabled={busy} className="primary" onClick={() => decide(true)}>{developer ? 'Approve' : 'Save'}</button>
  </div>
  if (!developer) {
    return <div className="detail plain">
      <div className="row">
        <span className={`status ${run.stage}`}>{statusText(run)}</span>
        {controls}
      </div>
      <h1 tabIndex={-1}>{run.goal}</h1>
      {explanation}
      {pending && <section className="approval" key={pending.action_id}>
        <PlainApproval action={pending} />
        {decisions}
      </section>}
      {run.stage === 'done' && plan?.in_scope && analysis
        ? <Journal run={run} analysis={analysis} />
        : run.artifact_path && <Export run={run} developer={false} />}
      {run.stage !== 'done' && <Timeline run={run} progress={progress}/>}
      {analysis && plan?.in_scope !== false && <section>
        <h2>What we found</h2>
        {run.stage === 'done' && <small>Analyst interpretation</small>}
        <p>{analysis.summary}</p>
        {analysis.briefs.map((asset, i) => <PlainAsset asset={asset} key={i} />)}
        {analysis.gaps.length > 0 && <p>Some details were missing, so a few points may be incomplete.</p>}
      </section>}
      {run.stage === 'done' && <Timeline run={run} progress={progress}/>}
    </div>
  }
  return <div className="detail">
    <div className="row">
      <span className={`status ${run.stage}`}>{labels[run.stage]}{run.stage === 'queued' && ` · ${run.queue_position}`}</span>
      {controls}
    </div>
    <h1 tabIndex={-1}>{run.goal}</h1>
    <small>Research rounds: {run.research_rounds} · Run {run.id}</small>
    {explanation}
    {run.error && <p role="alert">{run.error}</p>}
    {progress && <pre role="status">{Object.entries(progress).filter(([, v]) => v != null).map(([k, v]) => k === 'event' ? String(v) : `${k}: ${v}`).join(' · ')}</pre>}
    {pending && <section className="approval" key={pending.action_id}>
      <h2>Approve write · {pending.tool_name}</h2>
      <Arguments action={pending} />
      {decisions}
    </section>}
    <div className="trace-tabs">
      <button aria-pressed={!trace} onClick={() => setTrace(false)}>Research</button>
      <button aria-pressed={trace} onClick={() => setTrace(true)}>Execution trace</button>
    </div>
    {trace ? <LiveTrace url={url} progress={progress} run={run}/> : <>
    {run.artifact_path && <Export run={run} developer />}
    {analysis && <section>
      <h2>Analysis</h2>
      <p>{analysis.summary}</p>
      {analysis.briefs.map((asset, i) => <Asset asset={asset} key={i} />)}
      <details><summary>Watch candidates · {analysis.candidates.length}</summary>
        {analysis.candidates.map((asset, i) => <Asset asset={asset} key={i} />)}
      </details>
      {analysis.gaps.length > 0 && <><h3>Gaps</h3><ul>{analysis.gaps.map((gap, i) => <li key={i}>{gap}</li>)}</ul></>}
    </section>}
    {plan && <section>
      <h2>Research plan</h2>
      {plan.refusal_reason && <p>{plan.refusal_reason}</p>}
      {plan.steps.map(step => <article key={step.id}>
        <div className="row">{step.objective}<b>{step.status}</b></div>
        <small>{step.tool_names.join(' · ')}</small>
      </article>)}
    </section>}
    <section>
      <details><summary>Research notes · {run.notes.length}</summary>
        {run.notes.map((note, i) => <article key={i}><small>{note.kind} · {note.source}</small><p>{note.claim}</p></article>)}
      </details>
      <h2>Actions · {run.actions.length}</h2>
      {run.actions.map(action => <details key={action.action_id}>
        <summary>{action.tool_name} · {action.status}</summary>
        <Arguments action={action} />
        {action.result && <p>{action.result}</p>}
      </details>)}
    </section>
    <section>
      <h2>Model and usage</h2>
      <p>{run.llm ? `${run.llm.provider} · ${run.llm.model}` : 'Model unavailable'}</p>
      <div className="metrics">
        <span>Estimated prompt <small>{run.estimate?.method}</small><b>{run.estimate?.prompt_tokens ?? '—'}</b></span>
        <span>Prompt tokens<b>{run.usage?.prompt_tokens ?? '—'}</b></span>
        <span>Completion tokens<b>{run.usage?.completion_tokens ?? '—'}</b></span>
      </div>
      {run.checker && <><h3>Checker</h3>{Object.entries(run.checker).map(([key, value]) =>
        <div className="row" key={key}>{key.replaceAll('_', ' ')}<b>{String(value)}</b></div>)}</>}
    </section>
    </>}
  </div>
}
