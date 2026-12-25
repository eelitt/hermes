import { useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Horizon } from './Horizon'
import { factLabel, keyFacts } from './plain'
import { path, request, type Brief, type Run } from './runs'
import './journal.css'

type Fact = Brief['facts'][number]
type Props = { run: Run; analysis: NonNullable<Run['analysis']> }

// Decode quoted JSON strings only. Keep the exact decimal representation of numbers.
function scalar(value: string): string {
  if (!value.startsWith('"')) return value
  try { return JSON.parse(value) } catch { return value }
}

function unit(asset: Brief, field: string) {
  if (field.endsWith('_pct')) return '%'
  if (field === 'price_usd' || field === 'volume_24h') return 'USD'
  if (field === 'market_cap' && asset.asset_type === 'crypto') return 'USD'
  if (['market_cap', 'price', 'trailing_eps', 'forward_eps'].includes(field)) {
    const currency = asset.facts.find(f => f.field === 'currency')
    return currency ? scalar(currency.value) : 'currency unknown'
  }
  return ''
}

export function observation(asset: Brief, fact: Fact, exact = false) {
  const suffix = unit(asset, fact.field)
  const value = !exact && /^-?\d+(\.\d+)?$/.test(fact.value)
    ? fact.value.replace(/^-?\d+/, digits => digits.replace(/\B(?=(\d{3})+(?!\d))/g, ','))
    : scalar(fact.value)
  return suffix === '%' ? value + '%' : [value, suffix].filter(Boolean).join(' ')
}

function source(fact: Fact) {
  return <small>{fact.source}<br/>{fact.as_of
    ? <time dateTime={fact.as_of}>{fact.as_of.replace('T', ' ')}</time>
    : 'Timestamp unavailable'}</small>
}

function Market({ assets }: { assets: Brief[] }) {
  const groups = new Map<string, { asset: Brief; fact: Fact; value: number }[]>()
  for (const asset of assets) {
    for (const fact of asset.facts) {
      if (!['market_cap', 'change_24h_pct', 'change_30d_pct', 'trailing_pe', 'forward_pe'].includes(fact.field)) continue
      const value = Number(fact.value)
      const suffix = unit(asset, fact.field)
      if (!Number.isFinite(value) || suffix === 'currency unknown') continue
      const key = factLabel(fact.field) + (suffix && suffix !== '%' ? ' · ' + suffix : '')
      const rows = groups.get(key) ?? []
      rows.push({ asset, fact, value })
      groups.set(key, rows)
    }
  }
  const comparisons = [...groups].filter(([, rows]) => rows.length > 1)
  if (!comparisons.length) return <>
    {assets.length > 1 && <p>No shared, comparable metrics were recorded.</p>}
    {assets.map(asset => <div key={asset.source}>
      <h3>{asset.name} · {asset.symbol}</h3>
      <Observations asset={asset} facts={keyFacts(asset.facts)} />
    </div>)}
  </>
  return <>
    <p>Each comparison includes only assets with a recorded value in the same unit. Observation times may differ.</p>
    {comparisons.map(([label, rows]) => {
      const max = Math.max(...rows.map(row => Math.abs(row.value)))
      const centered = rows[0].fact.field.endsWith('_pct') || rows.some(row => row.value < 0)
      return <table key={label}>
        <caption>{label}</caption>
        <tbody>{rows.map(({ asset, fact, value }) => {
          const width = max ? Math.abs(value) / max * (centered ? 50 : 100) : 0
          return <tr key={asset.source}>
            <th scope="row">{asset.symbol}{source(fact)}</th>
            <td><div className={centered ? 'scale signed' : 'scale'} aria-hidden="true">
              <i style={{ width: width + '%', left: (centered ? 50 : 0) - (value < 0 ? width : 0) + '%' }}/>
            </div></td>
            <td>{observation(asset, fact)}</td>
          </tr>
        })}</tbody>
      </table>
    })}
  </>
}

function Observations({ asset, facts, exact }: { asset: Brief; facts: Fact[]; exact?: boolean }) {
  if (!facts.length) return <p>No observations recorded for {asset.source}.</p>
  return <dl>{facts.map(fact => <div key={fact.field}>
    <dt>{factLabel(fact.field)}{source(fact)}</dt>
    <dd>{observation(asset, fact, exact)}</dd>
  </div>)}</dl>
}

function Chapter({ asset }: { asset: Brief }) {
  return <>
    <div className="journal-label">{asset.asset_type} · {asset.source}</div>
    <p>On watchlist at time of research · {asset.already_watched == null ? 'Unknown' : asset.already_watched ? 'Yes' : 'No'}</p>
    {asset.prior_thesis && <p><b>Previous watchlist thesis</b> {asset.prior_thesis}</p>}
    <h3>Recorded observations</h3>
    <Observations asset={asset} facts={keyFacts(asset.facts)}/>
    <div className="interpretation">
      <div className="journal-label">Analyst interpretation</div>
      {asset.what_it_is && asset.what_it_is !== 'unknown' && <p>{asset.what_it_is}</p>}
      {asset.thesis && <><h3>Thesis</h3><p>{asset.thesis}</p></>}
      {!!asset.risks.length && <><h3>Risks</h3><ul>{asset.risks.map((risk, i) => <li key={i}>{risk}</li>)}</ul></>}
      {asset.entry_criteria && <><h3>Entry criteria</h3><p>{asset.entry_criteria}</p></>}
      <h3>What would change the assessment</h3><p>{asset.flip_if}</p>
      <h3>Confidence · {asset.confidence}</h3><p>{asset.confidence_basis}</p>
    </div>
  </>
}

function Outcomes({ run }: { run: Run }) {
  if (!run.actions.length) return <p>No actions recorded.</p>
  const names: Record<string, string> = { watchlist_add: 'Watchlist addition', note_save: 'Note save', export_markdown: 'Markdown export' }
  return <dl>{run.actions.map(action => <div key={action.action_id}>
    <dt>{names[action.tool_name] ?? action.tool_name}
      <small>{String(action.arguments.symbol ?? action.arguments.title ?? '')}</small>
    </dt><dd>{action.status}</dd>
  </div>)}</dl>
}

function Reader({ run, analysis, close }: Props & { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [active, setActive] = useState(-1)
  const [error, setError] = useState(false)
  const { briefs, gaps } = analysis
  const count = briefs.reduce((n, asset) => n + asset.facts.length, 0)
  const chapters = [
    { title: 'Executive summary', body: <>
      <div className="journal-label">Analyst interpretation</div>
      <p className="journal-lead">{analysis.summary}</p>
      <small>Model-generated analysis. Numerical claims in the commentary are not independently checked.</small>
    </> },
    { title: 'Market overview', body: count ? <Market assets={briefs}/> : <p>No market observations recorded.</p> },
    ...briefs.map(asset => ({ title: asset.name + ' · ' + asset.symbol, body: <Chapter asset={asset}/> })),
    { title: 'Research limitations', body: gaps.length
      ? <ul>{gaps.map((gap, i) => <li key={i}>{gap}</li>)}</ul> : <p>No gaps were recorded.</p> },
    { title: 'Actions taken', body: <Outcomes run={run}/> },
    { title: 'Evidence and sources', body: briefs.length ? briefs.map(asset =>
      <div key={asset.source}><h3>{asset.symbol} · {asset.source}</h3>
        <Observations asset={asset} facts={asset.facts} exact/>
      </div>) : <p>No asset evidence was recorded.</p> },
  ]

  useLayoutEffect(() => {
    const element = dialog.current!
    const top = window.scrollY
    element.showModal()
    return () => {
      element.close()
      window.scrollTo(0, top)
    }
  }, [])

  function jump(index: number) {
    if (index === -1) {
      dialog.current!.scrollTo(0, 0)
      return
    }
    const section = dialog.current!.querySelectorAll('section')[index]
    section.focus({ preventScroll: true })
    section.scrollIntoView({ block: 'start' })
    setActive(index)
  }
  function track() {
    const reader = dialog.current!
    const sections = [...reader.querySelectorAll('section')]
    const current = sections.filter(s => s.getBoundingClientRect().top <= 150).length - 1
    setActive(reader.scrollTop + reader.clientHeight >= reader.scrollHeight - 1 ? sections.length - 1 : current)
  }
  async function download() {
    setError(false)
    try {
      const file = await (await request(path(run.id) + '/export')).blob()
      const link = document.createElement('a')
      link.href = URL.createObjectURL(file)
      link.download = 'hermes-' + run.id + '.md'
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 1000)
    } catch { setError(true) }
  }
  return <dialog className="journal" ref={dialog} onCancel={close} onScroll={track} aria-labelledby="journal-title">
    <div className="journal-tools">
      <div className="row">
        <button onClick={close}>← Back to overview</button>
        {run.artifact_path && <button onClick={download}>Download Markdown ↓</button>}
      </div>
      <select aria-label="Report chapter" value={active} onChange={event => jump(Number(event.target.value))}>
        <option value={-1}>Report cover</option>
        {chapters.map(({ title }, i) => <option value={i} key={i}>{title}</option>)}
      </select>
      {error && <div role="alert">The saved Markdown file is unavailable.</div>}
    </div>
    <div className="journal-cover">
      <Horizon/>
      <svg viewBox="0 0 500 300" aria-hidden="true">
        <g transform="rotate(-27 250 150)" stroke="currentColor" fill="none">
          <ellipse cx="250" cy="150" rx="230" ry="76"/>
          <ellipse cx="250" cy="150" rx="260" ry="92" strokeDasharray="2 7"/>
          <circle cx="250" cy="74" r="4" fill="white"/>
          <circle cx="250" cy="74" r="10"/>
        </g>
      </svg>
      <div className="journal-heading">
        <div className="journal-label">Hermes &nbsp; / &nbsp; Field journal</div>
        <h1 id="journal-title">{run.goal}</h1>
        <span>{briefs.length} asset{briefs.length === 1 ? '' : 's'} &nbsp; · &nbsp; {count} observation{count === 1 ? '' : 's'} &nbsp; · &nbsp; {gaps.length} gap{gaps.length === 1 ? '' : 's'}</span>
      </div>
    </div>
    <div className="journal-body">
      <nav aria-label="Report chapters">
        <div className="journal-label">Contents</div>
        {chapters.map(({ title }, i) => <button key={i} aria-current={Math.max(0, active) === i ? 'location' : undefined} onClick={() => jump(i)}>
          <span>{String(i + 1).padStart(2, '0')}</span>{title}
        </button>)}
      </nav>
      <div>{chapters.map(({ title, body }, i) => <section key={i} tabIndex={-1}>
        <h2><span>{String(i + 1).padStart(2, '0')}</span>{title}</h2>
        {body}
      </section>)}</div>
    </div>
  </dialog>
}

export function Journal(props: Props) {
  const [open, setOpen] = useState(false)
  return <>
    <div className="journal-invite row">
      <div><div className="journal-label">Field journal</div><h2>Research report</h2></div>
      <button onClick={() => setOpen(true)} aria-haspopup="dialog">Read full report ↗</button>
    </div>
    {open && createPortal(<Reader {...props} close={() => setOpen(false)}/>, document.body)}
  </>
}
