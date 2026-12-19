import { useLayoutEffect, useRef } from 'react'
import { column, columns, labels, liveRun, phaseProgress, type Run } from './runs'
import { friendly } from './plain'

const lastRects = new Map<string, DOMRect>()

function BoardCard({
  row, current, admin, onOpen,
}: { row: Run; current: boolean; admin: boolean; onOpen: (id: string) => void }) {
  const ref = useRef<HTMLButtonElement>(null)
  const fill = Math.round(phaseProgress(row) * 100)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const next = el.getBoundingClientRect()
    const prev = lastRects.get(row.id)
    lastRects.set(row.id, next)
    if (!prev || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const dx = prev.left - next.left
    const dy = prev.top - next.top
    if (Math.abs(dx) < 2 && Math.abs(dy) < 2) return
    el.animate(
      [{ transform: `translate(${dx}px, ${dy}px)`, opacity: 0.72 }, { transform: 'none', opacity: 1 }],
      { duration: 460, easing: 'cubic-bezier(.2,.8,.2,1)' },
    )
  })
  return <button ref={ref} className="card board-card" data-run={row.id} aria-current={current} onClick={() => onOpen(row.id)}>
    <span className={`status ${row.stage}`}>
      {admin ? labels[row.stage] : friendly[row.stage]}
      {admin && row.stage === 'queued' && ` · ${row.queue_position}`}
    </span>
    <span className="goal">{row.goal}</span>
    <span className="meter" aria-hidden="true">
      <span className={`fill ${liveRun(row) ? 'live' : ''}`} style={{ width: `${fill}%` }} />
    </span>
  </button>
}

export function Board({
  runs, current, admin, onOpen,
}: { runs: Run[]; current?: string; admin: boolean; onOpen: (id: string) => void }) {
  return <div className="columns">
    {Object.entries(columns).map(([key, name]) => {
      const rows = runs.filter(row => column(row) === key)
      return <section key={key}>
        <h2><span className={`status ${key}`}>{name}</span> <small>{rows.length}</small></h2>
        {rows.map(row => <BoardCard key={row.id} row={row} current={row.id === current} admin={admin} onOpen={onOpen} />)}
        {!rows.length && <div className="blank">No runs</div>}
      </section>
    })}
  </div>
}
