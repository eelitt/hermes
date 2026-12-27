import { useLayoutEffect, useRef, useEffect } from 'react'
import { column, columns, labels, liveRun, coverage, type Run, type Progress } from './runs'
import { Icon } from './graphics'
import { activity, statusText } from './plain'

const lastRects = new Map<string, { rect: DOMRect; column: string | null }>()

function BoardCard({
  row, current, developer, onOpen, progress,
}: { row: Run; current: boolean; progress: Progress | null; developer: boolean; onOpen: (id: string) => void }) {
  const ref = useRef<HTMLButtonElement>(null)
  const { done, skipped, total } = coverage(row)
  const live = liveRun(row)
  const action = row.pending_interrupt ? 'Review' : row.stage === 'done' ? 'View results'
    : row.stage === 'stopped' ? 'Review recovery' : row.stage === 'queued' ? 'View queue details'
    : live ? 'Follow run' : 'View details'
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const next = el.getBoundingClientRect()
    const prev = lastRects.get(row.id)
    const key = column(row)
    lastRects.set(row.id, { rect: next, column: key })
    if (!prev || prev.column === key || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const dx = prev.rect.left - next.left
    const dy = prev.rect.top - next.top
    if (Math.abs(dx) < 2 && Math.abs(dy) < 2) return
    el.animate(
      [{ transform: `translate(${dx}px, ${dy}px)`, opacity: 0.72 }, { transform: 'none', opacity: 1 }],
      { duration: 460, easing: 'cubic-bezier(.2,.8,.2,1)' },
    )
  })
  return <button ref={ref} className="card board-card" data-run={row.id} data-live={live && row.stage !== 'queued'}
    aria-current={current} onClick={() => onOpen(row.id)}
    onPointerMove={event => {
      if (event.pointerType !== 'mouse') return
      const el = event.currentTarget
      const rect = el.getBoundingClientRect()
      el.style.setProperty('--x', event.clientX - rect.left + 'px')
      el.style.setProperty('--y', event.clientY - rect.top + 'px')
    }}>
    <Icon name="insert"/>
    <span className={`status ${row.stage}`}>
      {row.stage === 'queued' ? `Queued · #${row.queue_position}` : developer && !row.research_quality ? labels[row.stage] : statusText(row)}
    </span>
    <span className="goal">{row.goal}</span>
    {live && <small>{activity(progress, row)}</small>}
    {row.stage === 'researching' && total > 0
      ? <><span className="meter" aria-hidden="true"><span className="fill" style={{ width: (done + skipped) / total * 100 + '%' }}/></span>
        <small>{done} done · {skipped} skipped of {total}</small></>
      : live && row.stage !== 'queued' && <span className="meter" aria-hidden="true"><span className="fill live"/></span>}
    {row.pending_interrupt || row.stage === 'stopped'
      ? <strong>{action} →</strong>
      : <small className="sr-only">{action}</small>}
  </button>
}

export function Board({
  runs, current, developer, onOpen, progress, follow,
}: { runs: Run[]; progress: Progress | null; follow: string | null; current?: string; developer: boolean; onOpen: (id: string) => void }) {
  const columnsRef = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    if (!follow) return
    const card = columnsRef.current?.querySelector<HTMLButtonElement>('[aria-current=true]')
    card?.focus({ preventScroll: true })
    card?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [follow])
  useEffect(() => () => lastRects.clear(), [])
  return <div ref={columnsRef} className="columns">
    {Object.entries(columns).map(([key, name]) => {
      const rows = runs.filter(row => column(row) === key)
      return <section key={key}>
        <h2><span className={`status ${key}`}>{name}</span> <small>{rows.length}</small></h2>
        {rows.map(row => <BoardCard key={row.id} progress={row.id === current ? progress : null} row={row} current={row.id === current} developer={developer} onOpen={onOpen} />)}
        {!rows.length && <div className="blank"><span className="sr-only">No runs</span><span aria-hidden="true">—</span></div>}
      </section>
    })}
  </div>
}
