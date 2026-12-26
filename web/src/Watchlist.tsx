import { useEffect, useState } from 'react'
import { request, type Candidate, type Run } from './runs'
import { Icon } from './graphics'

interface Saved extends Candidate {
  updated_at: string
  coin_id: string | null
  source_run_id: string
}

const size = 12

export function Watchlist({ runs, open, research }: {
  runs: Run[]; open: (id: string) => void; research: (goal: string) => void
}) {
  const [query, search] = useState('')
  const [kind, filter] = useState('')
  const [offset, move] = useState(0)
  const [retry, refresh] = useState(0)
  const [page, setPage] = useState<{items: Saved[]; has_more: boolean} | null>(null)
  const [error, fail] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    const params = new URLSearchParams({ q: query, asset_type: kind, offset: String(offset), limit: String(size) })
    fail(false)
    setPage(null)
    const timer = setTimeout(async () => {
      try {
        const data = await (await request('/watchlist?' + params, { signal })).json()
        if (!signal.aborted) setPage(data)
      } catch {
        if (!signal.aborted) fail(true)
      }
    }, query ? 180 : 0)
    return () => { clearTimeout(timer); controller.abort() }
  }, [query, kind, offset, retry])

  function revisit(asset: Saved) {
    const identity = asset.coin_id ? 'CoinGecko ID ' + asset.coin_id : 'equity ticker ' + asset.symbol
    research(`Research ${asset.name} (${identity}) again. Compare current evidence with my saved thesis. Cover recent developments, catalysts, changed assumptions, key risks and what to monitor. Do not update my watchlist.`)
  }
  return <main className="watchlist dashboard detail">
    <div className="eyebrow">Saved research</div>
    <h1>Watchlist</h1>
    <p>Revisit your saved theses and check what has changed. Hermes stores them locally. It doesn’t track prices, monitor news or send alerts.</p>
    <div className="row filters">
      <label className="search"><Icon name="search"/><input type="search" aria-label="Search watchlist"
        placeholder="Search by name, ticker or coin ID" value={query} onChange={e => {search(e.target.value); move(0)}}/></label>
      <select aria-label="Asset type" value={kind} onChange={e => {filter(e.target.value); move(0)}}>
        <option value="">All assets</option><option value="equity">Equities</option><option value="crypto">Crypto</option>
      </select>
    </div>
    {error ? <p role="alert">Couldn’t load your watchlist. <button onClick={() => refresh(retry + 1)}>Retry</button></p>
      : !page ? <p role="status">Loading saved research…</p>
      : !page.items.length && <section>{query || kind || offset ? 'No matching assets.' :
        'To start, ask Hermes to research an asset and save it to your watchlist. You can review each proposed save before approving it.'}</section>}
    <div className="saved-grid">{page?.items.map(asset =>
      <section key={asset.asset_type + asset.symbol}>
        <div className="row"><strong>{asset.symbol}</strong><small>{asset.asset_type} · {asset.updated_at.slice(0,10)}</small></div>
        <h2>{asset.name}</h2>
        <p>{asset.thesis}</p>
        <details><summary>Risks and criteria</summary>
          <ul>{asset.risks.map((risk,i) => <li key={i}>{risk}</li>)}</ul>
          <h3>Entry criteria</h3><p>{asset.entry_criteria}</p>
          <h3>What would change the thesis</h3><p>{asset.flip_if}</p>
        </details>
        <div className="buttons">
          <button className="primary" onClick={() => revisit(asset)}>Research again <Icon name="insert"/></button>
          {runs.some(run => run.id === asset.source_run_id) && <button onClick={() => open(asset.source_run_id)}>Original research</button>}
        </div>
      </section>
    )}</div>
    {(offset > 0 || page?.has_more) && <div className="row">
      <button disabled={!offset} onClick={() => move(offset-size)}>Previous</button>
      Page {offset/size+1}
      <button disabled={!page?.has_more} onClick={() => move(offset+size)}>Next</button>
    </div>}
  </main>
}
