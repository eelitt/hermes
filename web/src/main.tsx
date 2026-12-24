import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/inter/index.css'
import '@fontsource-variable/newsreader/index.css'
import './style.css'
import { labels, useRuns, type Run } from './runs'
import { friendly } from './plain'
import { Contours, Icon } from './graphics'
import { Detail } from './Detail'
import { Operations, Evaluations } from './Observability'
import { AgentReports, EvaluationTabs } from './AgentReports'
import { Board } from './Board'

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

function Composer({ post, busy, developer, notice }: Pick<ReturnType<typeof useRuns>, 'post' | 'busy' | 'notice'> & { developer: boolean }) {
  const [goal, setGoal] = useState('')
  const [auto, setAuto] = useState(false)
  const input = useRef<HTMLTextAreaElement>(null)
  return <div className="desk">
    <div className="intro">
      <Contours />
      <h1>New research</h1>
      <p>Set a research goal for equities or crypto.</p>
      {notice && <p role="alert">{notice}</p>}
    </div>
    <form onSubmit={async event => {
      event.preventDefault()
      if (goal.trim() && !busy && await post('/runs', {
        id: crypto.randomUUID().replaceAll('-', ''), goal: goal.trim(), auto_approve: auto,
      })) {
        setGoal('')
        setAuto(false)
      }
    }}>
      <textarea aria-label="Research goal" placeholder="What would you like to research?"
        ref={input} value={goal} disabled={busy} onChange={e => setGoal(e.target.value)}
        onKeyDown={e => {
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) e.currentTarget.form?.requestSubmit()
        }}/>
      <div className="toolbar">
        <label title={developer ? 'Allow watchlist saves, notes and exports without asking for this run' : 'Save to the watchlist and write the report without asking'}>
          <input type="checkbox" role="switch" checked={auto} onChange={e => setAuto(e.target.checked)} disabled={busy}/>
          {developer ? 'Auto-approve writes' : 'Save without asking'}
        </label>
        <button className="primary" disabled={busy || !goal.trim()}>{busy ? 'Starting…' : 'Start run'} <Icon name="arrow" /></button>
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
  const { runs, run, select, connected, error, setError, setNotice } = state
  const [traceId, setTraceId] = useState<string|null>(null)
  const [dashboard, show] = useState('')
  const [board, setBoard] = useState(false)
  const [query, setQuery] = useState('')
  const [drawer, setDrawer] = useState(false)
  const [mode, setMode] = useState<Mode>(readMode)
  const developer = mode === 'developer'
  const filtered = runs.filter(row => row.goal.toLowerCase().includes(query.trim().toLowerCase()))
  useEffect(() => { localStorage.setItem('hermes.ui.mode', mode) }, [mode])
  function open(id: string | null) {
    setTraceId(dashboard === 'Operations' ? id : null)
    show('')
    select(id)
    setBoard(false)
    setDrawer(false)
    setError('')
    setNotice('')
    window.scrollTo(0, 0)
  }
  function card(row: Run) {
    return <button key={row.id} className="card" aria-current={row.id === run?.id} onClick={() => open(row.id)}>
      <span className={`status ${row.stage}`}>
        {developer ? labels[row.stage] : friendly[row.stage]}
        {developer && row.stage === 'queued' && ` · ${row.queue_position}`}
      </span>
      <span>{row.goal}</span>
    </button>
  }
  const newRun = <button className="primary new" onClick={() => open(null)}><Icon name="plus"/>New run</button>
  return <>
    <header>
      <button className="mobile" aria-label="Run history" aria-expanded={drawer} onClick={() => {show(''); setBoard(false); setDrawer(!drawer)}}><Icon name={drawer ? 'close' : 'menu'}/></button>
      <div className="brand"><img src="/wing.svg" alt="" />Hermes</div>
      <nav className="operator-nav">
        {(['detail','board'] as const).map(view => <button key={view} aria-pressed={!dashboard && board === (view === 'board')}
          onClick={() => { show(''); setDrawer(false); setBoard(view === 'board') }}>
          <Icon name={view}/>{view === 'board' ? 'Board' : 'Detail'}
        </button>)}
        {(developer ? ['Operations','Evaluations'] : ['Agent report']).map(name => <button key={name} aria-pressed={dashboard === name}
          onClick={() => {setBoard(false); setDrawer(false); show(name)}}>{name}</button>)}
      </nav>
      <div className="header-end">
        <div className="mode" role="group" aria-label="View mode">
          {(['researcher', 'developer'] as const).map(value =>
            <button key={value} aria-pressed={mode === value}
              title={value === 'developer' ? 'Inspect execution traces, costs and evaluations' : 'Review research, approvals and reports in plain language'}
              onClick={() => {show(''); setMode(value)}}>
              {value === 'developer' ? 'Developer' : 'Researcher'}
            </button>)}
        </div>
        <span className={`connection ${connected ? 'online' : ''}`} role="status">
          {connected === null ? 'Connecting' : connected ? 'Local server' : 'Disconnected'}
        </span>
      </div>
    </header>
    {connected === false && <div role="alert">Cannot load runs. Check the local Hermes server and reload to renew access. Retrying…</div>}
    {error && <div role="alert">{developer ? error : 'Something went wrong. Try again.'}<button aria-label="Dismiss" onClick={() => setError('')}><Icon name="close"/></button></div>}
    {developer && dashboard === 'Operations' && <Operations open={open}/>}
    {developer && dashboard === 'Evaluations' && <EvaluationTabs><Evaluations/></EvaluationTabs>}
    {!developer && dashboard === 'Agent report' && <main className="detail dashboard"><h1>Agent report</h1><AgentReports/></main>}
    {board && <main className="board">
      <div className="row"><h1>Run board</h1>{newRun}</div>
      <Board runs={runs} current={run?.id} developer={developer} onOpen={open} />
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
        <div hidden={!!run}><Composer post={state.post} busy={state.busy} developer={developer} notice={state.notice}/></div>
        {!dashboard && !board && run && <Detail initialTrace={traceId === run.id} key={run.id} {...state} run={run} developer={developer}/>}
      </main>
    </div>
  </>
}

createRoot(document.getElementById('root')!).render(<App/>)
