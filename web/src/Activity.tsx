import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { activity, outcome, statusText } from './plain'
import { coverage, liveRun, type Progress, type Run } from './runs'

export function summary(rows: Run[]) {
  const active = rows.filter(r => r.queue_position === 0).length
  const queue = rows.filter(r => r.stage === 'queued').length
  const review = rows.filter(r => r.stage === 'awaiting_approval').length
  return [active && active + ' active', queue && queue + ' queued', review && review + ' to review'].filter(Boolean).join(' · ')
}

export function Activity({ rows, current, open, board, connected }: {
  rows: Run[]; current?: string; open: (id: string) => void; board: () => void; connected: boolean | null
}) {
  const previous = useRef<Map<string, Run> | null>(null)
  const [unread, setUnread] = useState<string[]>([])
  const [finished, setFinished] = useState<string[]>([])
  const panel = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!connected) return
    const before = previous.current
    previous.current = new Map(rows.map(row => [row.id, row]))
    if (!before) return
    const changed = rows.filter(row => {
      const old = before.get(row.id)
      return old && old.stage !== row.stage && row.id !== current
    })
    const issues = changed.filter(row => outcome(row)).map(row => row.id)
    if (issues.length) setUnread(list => [...new Set([...issues, ...list])])
    const done = changed.filter(row => row.stage === 'done' && !outcome(row)).map(row => row.id)
    if (done.length) setFinished(done)
  }, [rows, connected, current])
  useEffect(() => {
    if (current) setUnread(list => list.filter(id => id !== current))
  }, [current])
  useEffect(() => {
    if (!finished.length) return
    const timer = setTimeout(() => setFinished([]), 7000)
    return () => clearTimeout(timer)
  }, [finished])
  const attention = rows.filter(r => r.stage === 'awaiting_approval' || (unread.includes(r.id) && outcome(r)))
  const live = rows.filter(liveRun)
  const complete = rows.filter(r => finished.includes(r.id))
  const items = [...attention, ...live, ...complete]
  const issues = attention.filter(r => outcome(r))
  const short = issues.length ? 'Check run' : attention.length ? attention.length + ' to review'
    : live.length > 1 ? live.length + ' in progress' : live.length ? live[0].stage === 'queued' ? 'Queued' : 'Researching' : 'Finished'
  const label = [summary(rows), issues.length && 'Check run', complete.length && 'Finished'].filter(Boolean).join(' · ')
  return <>
    <span className="sr-only" role="status">{connected && label}</span>
    {!!items.length && <button className={'activity-button' + (attention.length ? ' attention' : '')}
      popoverTarget="activity-list" aria-label={'Research activity · ' + label}>
      <i className={connected && live.some(r => r.queue_position === 0) ? 'orbit moving' : 'orbit'}/>
      <span>{connected ? short : 'Last known'}</span><b>{items.length}</b>
    </button>}
    {complete.length > 0 && createPortal(<button className="completion" onClick={() => { open(complete[0].id); setFinished([]) }}>
      Research finished · View results →
    </button>, document.body)}
    <div popover="auto" id="activity-list" ref={panel} className="popover">
      <h2>Research activity</h2>
      {connected && <small>{summary(rows)}</small>}
      {!connected && <p>Reconnecting. Showing last known activity.</p>}
      {items.map(row => <button className="card" key={row.id} onClick={() => {
        panel.current?.hidePopover()
        open(row.id)
      }}>
        <span className={'status ' + row.stage}>{statusText(row)}</span>
        <span>{row.goal}</span>
        <small>{row.pending_interrupt ? 'Review →' : activity(null, row) || 'View details →'}</small>
      </button>)}
      <button onClick={() => { panel.current?.hidePopover(); board() }}>Open Board →</button>
    </div>
  </>
}

export function Timeline({ run, progress }: { run: Run; progress: Progress | null }) {
  const { done, skipped, failed, total } = coverage(run)
  const { plan, stage, actions } = run
  const content = <>
    <p role="status">{stage === 'queued' ? statusText(run) : activity(progress, run)}</p>
    <ol className="timeline">
      <li data-current={stage === 'planning'} data-ready={!!plan}><b>Planning</b> · {plan ? 'Plan received' : stage === 'planning' ? 'In progress' : 'No plan recorded'}</li>
      {!!total && <li data-current={stage === 'researching'} data-ready={done + skipped === total}><b>Gathering evidence</b> · {done} done, {failed} failed, {skipped} skipped of {total}
        {run.research_rounds > 0 && <small> · Round {run.research_rounds}</small>}
        {plan?.steps.map(step => <div key={step.id}>{step.objective} <small>· {step.status}</small></div>)}
      </li>}
      <li data-current={stage === 'analyzing'} data-ready={!!run.analysis && run.research_quality !== 'insufficient_evidence'}><b>Analysis</b> · {run.research_quality === 'insufficient_evidence' ? 'Insufficient evidence' : run.analysis ? 'Findings available' : stage === 'analyzing' ? 'In progress' : 'No findings yet'}</li>
      {!!actions.length && <li data-current={stage === 'awaiting_approval'} data-ready={actions.every(a => ['completed','failed','rejected'].includes(a.status))}><b>Proposed actions</b>
        {actions.map(a => <div key={a.action_id}>{a.tool_name === 'watchlist_add' ? 'Watchlist save' : a.tool_name === 'note_save' ? 'Note save' : 'Markdown export'} · {a.status}</div>)}
      </li>}
      {!liveRun(run) && <li className={stage}><b>{statusText(run)}</b></li>}
    </ol>
  </>
  return <section className="process">{stage === 'done'
    ? <details><summary>Research process</summary>{content}</details>
    : <><h2>Research process</h2>{content}</>}</section>
}
