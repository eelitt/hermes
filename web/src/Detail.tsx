import { LiveTrace } from './Observability'
import { comparisons } from './comparisons'
import { Changes, Journal, observation, Findings, limitations, showProfile } from './Journal'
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

function PlainAsset({ asset, analysis }: { asset: Brief; analysis: NonNullable<Run['analysis']> }) {
  return <article className="plain-asset">
    <div className="row">
      <h3>{asset.name} <small>{asset.symbol}</small></h3>
    </div>
    {showProfile(analysis, asset) && <p>{asset.what_it_is}</p>}
    {asset.prior_thesis && <p><b>Saved thesis</b> {asset.prior_thesis}</p>}
    {keyFacts(asset.facts).map((fact, i) => <div className="fact" key={i}>
      <b>{factLabel(fact.field)}</b><span>{observation(asset, fact)}</span>
    </div>)}
    {asset.risks.length > 0 && <details><summary>Watchlist risks</summary><ul>{asset.risks.map((risk,i) => <li key={i}>{risk}</li>)}</ul></details>}
  </article>
}

function PlainApproval({ action, run }: { action: Proposal; run: Run }) {
  const watch = action.tool_name === 'watchlist_add'
  const prior = watch && run.analysis?.briefs.find(b => b.asset_type === action.arguments.asset_type && b.symbol === action.arguments.symbol && b.already_watched)
  return <>
    <h2>{prior ? 'Update your saved thesis for ' + prior.symbol + '?' : approvalTitle(action)}</h2>
    <p>{watch ? 'Saves this thesis locally for future research, replacing an existing entry for this asset. No alerts or automatic monitoring.' :
      action.tool_name === 'export_markdown' ? 'Creates a local Markdown file. You can still read the report if you skip this.' : 'Saves the following note locally.'}</p>
    <div className={prior ? 'approval-compare' : ''}>
    {prior && <div><h3>Saved at research time</h3><dl className="plain-args">
      <dt>Name</dt><dd>{prior.name}</dd>
      <dt>Ticker</dt><dd>{prior.symbol}</dd>
      <dt>Type</dt><dd>{prior.asset_type}</dd>
      <dt>Why watch</dt><dd>{prior.prior_thesis}</dd>
      <dt>Entry criteria</dt><dd>{prior.prior_criteria ?? 'Unavailable'}</dd>
      <dt>What would change this</dt><dd>{prior.prior_flip ?? 'Unavailable'}</dd>
      <dt>Risks</dt><dd>{prior.prior_risks?.join('\n') || 'Unavailable'}</dd>
    </dl></div>}
    <div>{prior && <h3>Proposed replacement</h3>}<dl className="plain-args">{approvalFields(action).map(([label, value]) => <div key={label}>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>)}</dl></div></div>
  </>
}

type Props = Pick<ReturnType<typeof useRuns>, 'runs' | 'post' | 'deleteRun' | 'busy' | 'progress'> & { run: Run; developer: boolean; initialTrace: boolean; edit: () => void; board: () => void }

export function Detail({ run, runs, post, deleteRun, busy, progress, developer, initialTrace, edit, board }: Props) {
  const [trace, setTrace] = useState(initialTrace)
  const { pending_interrupt: pending, analysis, plan } = run
  const url = path(run.id)
  function decide(approved: boolean) {
    if (!pending) return
    const { action_id, tool_name } = pending
    post(`${url}/approval`, { action_id, tool_name, approved })
  }
  const confirm = useRef<HTMLDialogElement>(null)
  const deletion = useRef<HTMLDialogElement>(null)
  const problem = outcome(run)
  const stop = () => post(url + '/cancel')
  const controls = <div className="buttons">
    <button onClick={board}>Board</button>
    {['done', 'failed', 'cancelled'].includes(run.stage) && <>
      <button disabled={busy} onClick={() => deletion.current?.showModal()}>Delete research</button>
      <dialog className="confirm" ref={deletion} aria-labelledby="delete-title">
        <h2 id="delete-title">Delete this research?</h2>
        <p>{run.goal}</p>
        <p>This permanently removes the report, trace and checkpoints from Hermes.</p>
        <p>Saved watchlist entries, notes and exported files will remain.</p>
        <div className="buttons">
          <button onClick={() => deletion.current?.close()}>Keep research</button>
          <button disabled={busy} onClick={() => { deletion.current?.close(); deleteRun(run.id) }}>Delete permanently</button>
        </div>
      </dialog>
    </>}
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
  const failed = run.research_quality === 'insufficient_evidence'
  const partial = run.research_quality === 'partial'
  const snapshot = !!analysis?.briefs.some(asset => asset.facts.length)
  const quality = failed ? <section className="outcome" role="status">
    <h2>Research unsuccessful</h2>
    <p>{analysis?.summary}</p>
    <ul>{run.quality_reasons?.map(reason => <li key={reason}>{reason}</li>)}</ul>
    <p>{run.artifact_path ? 'A historical export exists. Its conclusion lacks supporting evidence.' : 'No research was saved.'}</p>
    <div className="buttons">
      <button onClick={edit}>Retry research</button>
      <button onClick={() => setTrace(!trace)}>{trace ? 'Hide diagnostics' : 'View diagnostics'}</button>
    </div>
    {trace && !developer && <LiveTrace url={url} progress={progress} run={run}/>}
  </section> : partial && <section className="outcome" role="status">
    <h2>{snapshot ? 'Research with stated gaps' : 'Partial research'}</h2>
    {snapshot
      ? <p>The market overview and summary below remain usable. Remaining gaps are listed as limitations.</p>
      : <ul>{run.quality_reasons?.map(reason => <li key={reason}>{reason}</li>)}</ul>}
    {pending && <p>Only a Markdown export is available. It requires your approval.</p>}
    <div className="buttons">
      <button onClick={edit}>Retry research</button>
    </div>
  </section>
  const explanation = !failed && problem && <section className="outcome">
    <h2>{statusText(run)}</h2>
    <p>{problem}</p>
    <button onClick={edit}>{plan?.in_scope === false || run.stage === 'stopped' ? 'Edit goal' : 'Start again'}</button>
  </section>
  const review = pending && <section className="approval" key={pending.action_id}>
    <PlainApproval action={pending} run={run}/>
    {developer && <details><summary>Frozen write arguments</summary><Arguments action={pending}/></details>}
    <div className="buttons">
      <button disabled={busy} onClick={() => decide(false)}>Skip</button>
      <button disabled={busy} className="primary" onClick={() => decide(true)}>Approve</button>
    </div>
  </section>
  const [chosen, choose] = useState<Record<string, string>>({})
  const history = {
    run, pairs: comparisons(run, runs, chosen),
    selectBaseline: (source: string, id: string) => choose(old => ({ ...old, [source]: id })),
  }
  const journal = !failed && analysis && plan?.in_scope && <Journal {...history} analysis={analysis}/>
  const overview = !failed && analysis && plan?.in_scope !== false && <section>
    <div className="row"><h2>What we found</h2><button onClick={edit}>Research again</button></div>
    {run.started_at && <small>{run.deep ? 'Deep research' : 'Research'} on {run.started_at.slice(0,10)}</small>}
    <Findings analysis={analysis} topic="context" preview/>
    {analysis.briefs.map(asset => <PlainAsset asset={asset} analysis={analysis} key={asset.source}/>)}
    <p className="conclusion">{analysis.summary}</p>
    <Changes {...history} preview/>
    {(['event','catalyst','risk'] as const).map(topic =>
      <Findings key={topic} analysis={analysis} topic={topic} preview/>)}
    {!!limitations(analysis).length && <div className="limits"><h3>Research limitations</h3>
      {limitations(analysis).slice(0, 3).map(message => <p key={message}><small>{message}</small></p>)}
      {limitations(analysis).length > 3 && <small>See all {limitations(analysis).length} limitations in the full report.</small>}
    </div>}
  </section>
  if (!developer) {
    return <div className="detail plain">
      <div className="row">
        <span className={`status ${run.stage}`}>{statusText(run)}</span>
        {controls}
      </div>
      <h1 tabIndex={-1}>{run.goal}</h1>
      {quality}
      {explanation}
      {journal || (run.artifact_path && <Export run={run} developer={false} />)}
      {review}
      {run.stage !== 'done' && <Timeline run={run} progress={progress}/>}
      {overview}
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
    {quality}
    {explanation}
    {!failed && run.error && <p role="alert">{run.error}</p>}
    {progress && <pre role="status">{Object.entries(progress).filter(([, v]) => v != null).map(([k, v]) => k === 'event' ? String(v) : `${k}: ${v}`).join(' · ')}</pre>}
    {journal}
    {review}
    <div className="trace-tabs">
      <button aria-pressed={!trace} onClick={() => setTrace(false)}>Research</button>
      <button aria-pressed={trace} onClick={() => setTrace(true)}>Execution trace</button>
    </div>
    {trace ? <LiveTrace url={url} progress={progress} run={run}/> : <>
    {overview}
    {run.artifact_path && <Export run={run} developer />}
    {analysis && <section>
      <details><summary>Analysis diagnostics</summary>
      {analysis.briefs.map((asset, i) => <Asset asset={asset} key={i} />)}
      <details><summary>Watch candidates · {analysis.candidates.length}</summary>
        {analysis.candidates.map((asset, i) => <Asset asset={asset} key={i} />)}
      </details>
      {analysis.gaps.length > 0 && <><h3>Gaps</h3><ul>{analysis.gaps.map((gap, i) => <li key={i}>{gap}</li>)}</ul></>}
      </details>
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
