import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/inter/index.css'
import '@fontsource-variable/newsreader/index.css'
import './style.css'
import { labels, useRuns, type Run } from './runs'
import { outcome, statusText } from './plain'
import { Icon } from './graphics'
import { Detail } from './Detail'
import { Operations, Evaluations } from './Observability'
import { AgentReports, EvaluationTabs } from './AgentReports'
import { Watchlist } from './Watchlist'
import { Board } from './Board'
import { Activity, summary } from './Activity'
import { Appearance, Sky } from './Appearance'
import './space.css'

const examples = [
  ['compare', 'Crypto comparison', 'Compare Bitcoin and Ethereum as a one-week watch.'],
  ['equity', 'Equity research', 'Research NVIDIA (NVDA) and summarize its catalysts and key risks.'],
  ['watch', 'Watchlist', 'Research Microsoft (MSFT) and save it to my watchlist with entry criteria.'],
] as const

type Mode = 'researcher' | 'developer'

function readMode(): Mode {
  const saved = localStorage.getItem('hermes.ui.mode')
  return saved === 'developer' || saved === 'admin' ? 'developer' : 'researcher'
}

function Composer({ start, busy, developer, draft, setDraft }: {
  start: (goal: string, auto: boolean, deep: boolean) => Promise<boolean>
  busy: boolean; developer: boolean
  draft: { goal: string; auto: boolean; deep: boolean }
  setDraft: (draft: { goal: string; auto: boolean; deep: boolean }) => void
}) {
  const { goal, auto, deep } = draft
  const setGoal = (goal: string) => setDraft({ goal, auto, deep })
  const input = useRef<HTMLTextAreaElement>(null)
  return <div className="desk">
    <div className="intro">
      <div className="eyebrow">Hermes <span>/</span> Research observatory</div>
      <h1>New research</h1>
      <p>Set a research goal for equities or crypto.</p>
    </div>
    <form onSubmit={async event => {
      event.preventDefault()
      if (goal.trim() && !busy && await start(goal.trim(), auto, deep)) {
        setDraft({ goal: '', auto: false, deep: false })
      }
    }}>
      <textarea aria-label="Research goal" placeholder="What would you like to research?"
        ref={input} value={goal} disabled={busy} onChange={e => setGoal(e.target.value)}
        onKeyDown={e => {
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) e.currentTarget.form?.requestSubmit()
        }}/>
      <div className="toolbar">
        <label title="Check primary sources and upcoming dates with up to 20 reads by default">
          <input type="checkbox" role="switch" checked={deep} onChange={e => setDraft({ ...draft, deep: e.target.checked })} disabled={busy}/>
          Deep research
        </label>
        <label title={developer ? 'Allow watchlist saves, notes and exports without asking for this run' : 'Save to the watchlist and write the report without asking'}>
          <input type="checkbox" role="switch" checked={auto} onChange={e => setDraft({ ...draft, auto: e.target.checked })} disabled={busy}/>
          {developer ? 'Auto-approve writes' : 'Save without asking'}
        </label>
        <button className="launch start" disabled={busy || !goal.trim()}>{busy ? 'Starting…' : 'Start research'} <Icon name="arrow" /></button>
      </div>
    </form>
    <h2 className="caption">Example goals</h2>
    <div className="examples">
      {examples.map(([icon, title, prompt]) =>
        <button key={title} disabled={busy} onClick={() => { setGoal(prompt); input.current?.focus() }}>
          <span className="tile"><Icon name={icon} /></span>
          <span><strong>{title}</strong><span>{prompt}</span></span>
          <Icon name="insert"/>
        </button>)}
    </div>
  </div>
}

function App() {
  const state = useRuns()
  const { runs, run, select, connected, error, setError } = state
  const [traceId, setTraceId] = useState<string|null>(null)
  const [dashboard, show] = useState('')
  const [board, setBoard] = useState(false)
  const [query, setQuery] = useState('')
  const [drawer, setDrawer] = useState(false)
  const [mode, setMode] = useState<Mode>(readMode)
  const developer = mode === 'developer'
  const filtered = runs.filter(row => row.goal.toLowerCase().includes(query.trim().toLowerCase()))
  useEffect(() => { localStorage.setItem('hermes.ui.mode', mode) }, [mode])
  const [draft, setDraft] = useState({ goal: '', auto: false, deep: false })
  const [follow, setFollow] = useState<string | null>(null)
  const navigation = useRef(0)
  function leave() {
    navigation.current++
    setFollow(null)
    setDrawer(false)
    show('')
    setError('')
    window.scrollTo(0, 0)
  }
  function showBoard() {
    leave()
    setBoard(true)
  }
  async function start(goal: string, auto: boolean, deep: boolean) {
    const origin = navigation.current
    const accepted = await state.start(goal, auto, deep)
    if (!accepted) return false
    if (origin === navigation.current) {
      showBoard()
      select(accepted.id)
      setFollow(accepted.id)
    }
    return true
  }
  useEffect(() => {
    if (follow && board && run?.id === follow && outcome(run)) open(follow)
  }, [follow, board, run])

  function open(id: string | null) {
    setTraceId(dashboard === 'Operations' ? id : null)
    leave()
    select(id)
    setBoard(false)
    requestAnimationFrame(() => document.querySelector<HTMLElement>(id ? '.workspace .detail h1' : '.workspace textarea')?.focus({ preventScroll: true }))
  }
  function card(row: Run) {
    return <button key={row.id} className="card" aria-current={row.id === run?.id} onClick={() => open(row.id)}>
      <span className={`status ${row.stage}`}>
        {developer && !row.research_quality ? labels[row.stage] : statusText(row)}
        {developer && row.stage === 'queued' && ` · ${row.queue_position}`}
      </span>
      <span>{row.goal}</span>
    </button>
  }
  const newRun = <button className="launch new" onClick={() => open(null)}>
    <span className="launch-icon"><Icon name="plus"/></span>New research
  </button>
  function research(goal: string, deep = false) {
    if (draft.goal && draft.goal !== goal && !window.confirm('Replace your current draft with this research goal?')) return
    setDraft({ goal, auto: false, deep })
    open(null)
  }
  const pages = developer ? ['Watchlist','Operations','Evaluations'] : ['Watchlist','Agent report']
  const activeTab = dashboard ? 2 + pages.indexOf(dashboard) : Number(board)
  return <>
    <Sky ascending={!!follow && board} rows={runs} stage={run?.stage} board={board} dashboard={!!dashboard} connected={connected} submitting={state.submitting}/>
    <header>
      <button className="mobile" aria-label="Run history" aria-expanded={drawer} onClick={() => {leave(); setBoard(false); setDrawer(!drawer)}}><Icon name={drawer ? 'close' : 'menu'}/></button>
      <div className="brand"><img src="/wing.svg" alt="" />Hermes</div>
      <nav className="operator-nav" aria-label="Workspace" style={{ '--active': activeTab } as CSSProperties}>
        {(['detail','board'] as const).map(view => <button key={view} aria-pressed={!dashboard && board === (view === 'board')}
          onClick={() => { leave(); setBoard(view === 'board') }}>
          <Icon name={view}/>{view === 'board' ? 'Board' : 'Detail'}
        </button>)}
        {pages.map(name => <button key={name} aria-pressed={dashboard === name}
          onClick={() => {leave(); setBoard(false); show(name)}}><Icon name={name === "Watchlist" ? "watch" : name === "Operations" ? "signal" : name === "Evaluations" ? "stars" : "chart"}/>{name}</button>)}
      </nav>
      <div className="header-end">
        <Activity rows={runs} current={!board && !dashboard && !drawer ? run?.id : undefined} open={open} board={showBoard} connected={connected}/>
        <Appearance/>
        <button className="settings" title="Settings" aria-label="Settings" popoverTarget="settings">
          <Icon name="settings"/>
        </button>
        <div className="popover" id="settings" popover="auto">
          <h2>Settings</h2>
          <div className="mode" role="group" aria-label="View mode">
            {(['researcher', 'developer'] as const).map(value =>
              <button key={value} aria-pressed={mode === value}
                title={value === 'developer' ? 'Inspect execution traces, costs and evaluations' : 'Review research, approvals and reports in plain language'}
                onClick={event => {
                  if (mode !== value) { show(''); setMode(value) }
                  event.currentTarget.closest<HTMLElement>('[popover]')?.hidePopover()
                }}>
                {value === 'developer' ? 'Developer' : 'Researcher'}
              </button>)}
          </div>
          <p>{developer ? 'Inspect execution traces, costs and evaluations.' : 'Review research, approvals and reports in plain language.'}</p>
        </div>
        <span title={connected === null ? 'Connecting' : connected ? 'Local server connected' : 'Disconnected'} className={`connection ${connected ? 'online' : ''}`} role="status">
          {connected === null ? 'Connecting' : connected ? 'Local server' : 'Disconnected'}
        </span>
      </div>
    </header>
    {connected === false && <div role="alert">Cannot load runs. Check the local Hermes server and reload to renew access. Retrying…</div>}
    {state.cleanupId && <div role="alert">Removed from history. Check file access to finish cleanup.
      <button disabled={state.busy} onClick={() => state.cleanupId && state.deleteRun(state.cleanupId)}>Retry cleanup</button>
    </div>}
    {error && <div role="alert">{error}<button aria-label="Dismiss" onClick={() => setError('')}><Icon name="close"/></button></div>}
    {dashboard === 'Watchlist' && <Watchlist runs={runs} open={open} research={research}/>}
    {developer && dashboard === 'Operations' && <Operations open={open}/>}
    {developer && dashboard === 'Evaluations' && <EvaluationTabs><Evaluations/></EvaluationTabs>}
    {!developer && dashboard === 'Agent report' && <main className="detail dashboard"><h1>Agent report</h1><AgentReports/></main>}
    {board && <main className="board">
      <div className="row"><h1>Run board</h1>{newRun}</div>
      <p className="board-summary">{summary(runs) || 'No active research'}</p>
      <Board follow={follow} progress={state.progress} runs={runs} current={run?.id} developer={developer} onOpen={open} />
    </main>}
    <div className="workspace" hidden={board || !!dashboard}>
      <aside className={drawer ? 'expanded' : ''}>
        {newRun}
        <h2>Run history <small>{runs.length}</small></h2>
        <label className="search"><Icon name="search"/><input type="search" placeholder="Search runs" aria-label="Search runs" value={query} onChange={e => setQuery(e.target.value)}/></label>
        {filtered.map(card)}
        {!filtered.length && <div className="empty">
          <Icon name="history"/>
          <strong>{runs.length ? 'No matches' : connected === null ? 'Loading…' : 'No runs yet'}</strong>
          {connected && !runs.length && <p>Your research runs will appear here.</p>}
        </div>}
      </aside>
      <main>
        <div hidden={!!run}><Composer start={start} busy={state.busy} developer={developer} draft={draft} setDraft={setDraft}/></div>
        {!dashboard && !board && run && <Detail board={showBoard} edit={() => research(run.goal, run.deep)} initialTrace={traceId === run.id} key={run.id} {...state} run={run} developer={developer}/>}
      </main>
    </div>
  </>
}

createRoot(document.getElementById('root')!).render(<App/>)
