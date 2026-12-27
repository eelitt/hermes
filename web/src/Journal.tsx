import { useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { argumentsFor, changes, type Comparison } from './comparisons'
import { Horizon } from './Horizon'
import { factLabel, keyFacts } from './plain'
import { path, request, type Article, type Finding, type Brief, type Run } from './runs'
import './journal.css'

type Fact = Brief['facts'][number]
type HistoryProps = { run: Run; pairs: Comparison[]; selectBaseline: (source: string, id: string) => void }
type Props = HistoryProps & { analysis: NonNullable<Run['analysis']> }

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
  const number = Number(fact.value)
  if (!exact && Number.isFinite(number) && fact.value.trim()) {
    if (['revenue_growth', 'profit_margin'].includes(fact.field))
      return (number * 100).toLocaleString('en-US', { maximumFractionDigits: 2 }) + '%'
    if (['trailing_pe', 'forward_pe'].includes(fact.field))
      return number.toLocaleString('en-US', { maximumFractionDigits: 2 }) + '×'
    if (['market_cap', 'volume_24h', 'average_volume'].includes(fact.field))
      return [number.toLocaleString('en-US', { notation: 'compact', maximumFractionDigits: 2 }), suffix].filter(Boolean).join(' ')
  }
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
    <dt>{factLabel(fact.field)}{source(fact)}
      {definitions[fact.field] && <details><summary>About this metric</summary>{definitions[fact.field]}</details>}
    </dt>
    <dd>{observation(asset, fact, exact)}</dd>
  </div>)}</dl>
}

const definitions: Record<string, string> = {
  market_cap: 'Market value of the outstanding shares or circulating coins. It does not measure available cash.',
  trailing_pe: 'Price divided by earnings per share over the past year. Small earnings can make this ratio very high.',
  forward_pe: 'Price relative to expected earnings per share. Estimates can change.',
  revenue_growth: 'Change in revenue relative to the provider’s comparison period.',
  profit_margin: 'The share of revenue left as profit after expenses.',
  change_24h_pct: 'Percentage price change over the preceding 24 hours.',
}

export function limitations(analysis: Props['analysis']) {
  return analysis.limitations ?? (analysis.gaps.length
    ? ['Some evidence was unavailable in this older report. Research again to check current coverage.'] : [])
}

function Citation({ article }: { article: Article }) {
  const title = /^https?:\/\//i.test(article.url)
    ? <a href={article.url} target="_blank" rel="noopener noreferrer">{article.title} ↗</a>
    : article.title
  return <div className="citation">{title}
    <small><b>{article.category ?? 'Unclassified'}</b> / {article.publisher} · {article.published_at?.slice(0,10) ?? 'Publication date unknown'}</small>
  </div>
}

const topics = {
  context: 'At a glance', valuation: 'Valuation', comparison: 'Comparisons',
  bull: 'Bull case', bear: 'Bear case', catalyst: 'Potential catalysts', risk: 'Key risks',
  event: 'Upcoming events', news: 'Recent developments', monitor: 'What to monitor',
}

export function Changes({ run, pairs, selectBaseline, preview = false }: HistoryProps & { preview?: boolean }) {
  if (!pairs.length) return null
  return <div className="changes">
    {preview && <h3>What changed</h3>}
    {pairs.map(pair => {
      const { current, asset, options, report } = pair
      const metrics = changes(pair)
      const sides = [report, run].map((r,i) => argumentsFor(r, i ? current : asset))
      return <div key={current.source}>
        <label>{current.symbol} compared with
          <select aria-label={'Earlier report for ' + current.symbol} value={report.id}
            onChange={e => selectBaseline(current.source, e.target.value)}>
            {options.map(o => <option key={o.report.id} value={o.report.id}>
              {o.report.finished_at!.slice(0,16).replace('T',' ')} UTC / {o.report.goal.slice(0,55)}
            </option>)}
          </select>
        </label>
        {!metrics.length && <p>No comparable dated observations.</p>}
        {metrics.slice(0, preview ? 3 : undefined).map(({ before, after, label }) =>
          <div className="change-row" key={after.field}>
            <strong>{factLabel(after.field)}</strong><b>{label}</b>
            <small>{observation(asset,before)} ({before.as_of!.slice(0,10)})</small>
            <small>{observation(current,after)} ({after.as_of!.slice(0,10)})</small>
          </div>)}
        {!preview && sides.some(rows => rows.length) && <div className="arguments">
          {sides.map((rows,i) => <div key={i}><h3>{i ? 'Current' : 'Previous'}</h3>
            {!rows.length && <p>No recorded arguments.</p>}
            {rows.map((f,j) => <p key={j}><b>{topics[f.topic]}</b> {f.text}</p>)}
          </div>)}
        </div>}
      </div>
    })}
  </div>
}

export function Findings({ analysis, topic, preview = false }: Pick<Props, 'analysis'> & {topic: Finding['topic']; preview?: boolean}) {
  const rows = analysis.findings?.filter(f => f.topic === topic) ?? []
  if (!rows.length) return null
  return <div className={'findings ' + topic}>
    {preview && <h3>{topic === 'event' ? 'Next event' : topics[topic]}</h3>}
    {rows.slice(0, preview && topic !== 'context' ? topic === 'event' ? 1 : 2 : undefined).map((item, i) => <article key={i}>
      {topic === 'news' && item.sources.map(ref => {
        const article = analysis.articles?.find(a => a.url === ref)
        return article && <Citation key={ref} article={article}/>
      })}
      {topic === 'event' && <strong>{item.event_date}{item.event_end && ' to ' + item.event_end} / {item.timing}</strong>}
      {analysis.briefs.length > 1 && item.asset && <small>{analysis.briefs.find(b => b.source === item.asset)?.symbol ?? item.asset}</small>}
      {item.basis && topic !== 'context' && topic !== 'event' && <small className="basis">{item.basis}</small>}
      <p>{item.text}</p>
      {item.signal && <p><b>Watch for</b> {item.signal}</p>}
      {item.warning && <small className="warning">{item.warning}</small>}
      {item.impact && (!preview || topic === 'event') && <p><b>Why it matters</b> {item.impact}</p>}
      {topic !== 'news' && item.sources.map(ref => {
        const article = analysis.articles?.find(a => a.url === ref)
        return article ? <Citation key={ref} article={article}/> :
          <a className="citation" key={ref} target="_blank" rel="noopener noreferrer"
            href={ref.startsWith('yahoo:') ? 'https://finance.yahoo.com/quote/' + encodeURIComponent(ref.slice(6)) :
              'https://www.coingecko.com/en/coins/' + encodeURIComponent(ref.slice(10))}>
            Market data / {ref.replace('yahoo:', 'Yahoo Finance · ').replace('coingecko:', 'CoinGecko · ')} ↗
          </a>
      })}
    </article>)}
  </div>
}

export function showProfile(analysis: Props['analysis'], asset: Brief) {
  return asset.what_it_is && asset.what_it_is !== 'unknown' && !analysis.findings?.some(f =>
    f.topic === 'context' && (f.asset === asset.source || (!f.asset && (analysis.briefs.length === 1 || f.sources.includes(asset.source)))))
}

function Chapter({ asset, analysis }: { asset: Brief; analysis: Props['analysis'] }) {
  return <>
    {showProfile(analysis, asset) && <p>{asset.what_it_is}</p>}
    {asset.prior_thesis && <p><b>Previously saved thesis</b> {asset.prior_thesis}</p>}
    {asset.thesis && <p><b>Proposed thesis</b> {asset.thesis}</p>}
    {!!asset.risks.length && <><h3>Watchlist risks</h3><ul>{asset.risks.map((risk, i) => <li key={i}>{risk}</li>)}</ul></>}
    {asset.entry_criteria && <p><b>Entry criteria</b> {asset.entry_criteria}</p>}
    {asset.disposition === 'watch' && <p><b>What would change the thesis</b> {asset.flip_if}</p>}
    <small>Assessment confidence · {asset.confidence}</small>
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

function Reader({ run, analysis, pairs, selectBaseline, close }: Props & { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [active, setActive] = useState(-1)
  const [error, setError] = useState(false)
  const { briefs } = analysis
  const gaps = limitations(analysis)
  const sections = (Object.keys(topics) as Finding['topic'][]).filter(topic =>
    analysis.findings?.some(f => f.topic === topic)
  ).map(topic => ({ topic, title: topics[topic], body: <Findings analysis={analysis} topic={topic}/> }))
  const count = briefs.reduce((n, asset) => n + asset.facts.length, 0)
  const snapshot = count > 0
  const partialLead = run.research_quality === 'partial' && !snapshot
  const chapters = [
    { title: 'Executive summary', body: <>
      <div className="journal-label">{partialLead ? 'Partial research' : 'Analyst interpretation'}</div>
      {partialLead && <ul>{run.quality_reasons?.map(reason => <li key={reason}>{reason}</li>)}</ul>}
      {run.research_quality === 'partial' && snapshot && <p>Some requested coverage is incomplete. The summary and market overview remain usable; remaining gaps are listed as limitations.</p>}
      <p className="journal-lead">{analysis.summary}</p>
      {run.started_at && <small>Research as of {run.started_at.slice(0,10)}. Event dates reflect what was known then.</small>}
      <small>Model-generated analysis. Numerical claims in the commentary are not independently checked.</small>
    </> },
    ...sections.filter(section => section.topic === 'context'),
    ...briefs.map(asset => ({ title: asset.name + ' · ' + asset.symbol, body: <Chapter asset={asset} analysis={analysis}/> })),
    ...(count ? [{ title: 'Market overview', body: <Market assets={briefs}/> }] : []),
    ...sections.filter(section => ['valuation','comparison'].includes(section.topic)),
    ...(pairs.length ? [{ title: 'What changed', body: <Changes run={run} pairs={pairs} selectBaseline={selectBaseline}/> }] : []),
    ...sections.filter(section => !['context','valuation','comparison'].includes(section.topic)),
    ...(gaps.length ? [{ title: 'Research limitations', body: <ul>{gaps.map((gap, i) => <li key={i}>{gap}</li>)}</ul> }] : []),
    { title: 'Evidence and sources', body: <>
      {analysis.articles?.length ? <><p>Web evidence comes from search excerpts. Open the source for full context.</p>
        {analysis.articles.map(article => <div key={article.url}><Citation article={article}/>
          <small>Retrieved {article.retrieved_at.slice(0,10)} · {article.recent ? 'Within 30 days of research' : 'Background'}</small>
        </div>)}</> : null}
      {briefs.length ? briefs.map(asset =>
      <div key={asset.source}><h3>{asset.symbol} · {asset.source}</h3>
        <Observations asset={asset} facts={asset.facts} exact/>
      </div>) : <p>No asset evidence was recorded.</p>}</> },
    { title: 'Research actions', body: <><Outcomes run={run}/>{run.pending_interrupt && <p>Awaiting your review. Close this report to approve or skip the proposed save.</p>}</> },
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
        <div className="journal-label">Hermes &nbsp; / &nbsp; {partialLead ? 'Partial research' : 'Field journal'}</div>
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
      <div><div className="journal-label">Field journal</div><h2>{props.run.research_quality === 'partial' && !props.analysis.briefs.some(asset => asset.facts.length) ? 'Partial report' : 'Research report'}</h2>{props.run.pending_interrupt && <span>Analysis ready · Awaiting your review</span>}</div>
      <button onClick={() => setOpen(true)} aria-haspopup="dialog">Read full report ↗</button>
    </div>
    {open && createPortal(<Reader {...props} close={() => setOpen(false)}/>, document.body)}
  </>
}
