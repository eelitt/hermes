import { useCallback, useEffect, useRef, useState } from 'react'

export const columns = {
  planning: 'Planning', researching: 'Researching', analyzing: 'Analyzing',
  awaiting_approval: 'Awaiting approval', done: 'Done', failed: 'Failed',
}
export const labels = { ...columns, queued: 'Queued', stopped: 'Stopped', cancelled: 'Cancelled' }
const stopped = { planner: 'planning', researcher: 'researching', analyst: 'analyzing', actor: 'awaiting_approval' }

export function column(run: Run) {
  if (run.plan?.in_scope === false) return null
  if (run.stage === 'stopped') return stopped[run.next_node ?? 'planner']
  if (run.stage === 'queued') return 'planning'
  if (run.stage === 'cancelled') return 'failed'
  return run.stage
}

function settled(steps: { status: string }[]) {
  return steps.filter(step => step.status === 'done' || step.status === 'skipped').length
}

export function phaseProgress(run: Run) {
  const col = column(run)
  if (run.stage === 'done') return 1
  if (col === 'planning') {
    if (run.stage === 'queued') return 0.12
    const steps = run.plan?.steps ?? []
    return steps.length ? 0.28 + 0.72 * (settled(steps) / steps.length) : 0.4
  }
  if (col === 'researching') {
    const steps = run.plan?.steps ?? []
    if (steps.length) return Math.max(0.1, settled(steps) / steps.length)
    return Math.min(0.9, Math.max(0.2, run.research_rounds / 2))
  }
  if (col === 'analyzing') return run.analysis ? 0.86 : 0.38
  if (col === 'awaiting_approval') {
    const total = run.actions.length
    if (!total) return 0.18
    const done = run.actions.filter(action => ['completed', 'rejected', 'failed'].includes(action.status)).length
    return Math.max(0.12, done / total)
  }
  if (run.stage === 'failed' || run.stage === 'cancelled') {
    if (run.analysis) return 0.7
    if (run.plan) return 0.45
    return 0.2
  }
  return 0
}

export function liveRun(run: Run) {
  return run.queue_position !== null || (run.status === 'running' && run.stage !== 'stopped')
}

export interface Proposal {
  action_id: string
  tool_name: string
  reason: string
  arguments: Record<string, unknown>
}

export interface Candidate {
  name: string
  symbol: string
  asset_type: string
  thesis: string | null
  entry_criteria: string | null
  risks: string[]
  flip_if: string
  confidence: string
}

export interface Brief extends Candidate {
  source: string
  what_it_is: string
  disposition: string
  confidence_basis: string
  already_watched: boolean | null
  prior_thesis: string | null
  facts: { field: string; value: string; source: string; as_of: string | null }[]
}

export interface Progress {
  event: string
  name?: string
  tool_name?: string
  step_id?: string | null
  ok?: boolean | null
  error_code?: string
  duration_ms?: number
  prompt_tokens?: number
  completion_tokens?: number
}

export interface Run {
  id: string
  goal: string
  status: 'running' | 'interrupted' | 'completed' | 'failed' | 'cancelled'
  stage: keyof typeof labels
  next_node: keyof typeof stopped | null
  queue_position: number | null
  research_rounds: number
  plan: { steps: { id: string; objective: string; status: string; tool_names: string[] }[]; in_scope: boolean; refusal_reason: string | null } | null
  notes: { claim: string; source: string; kind: string }[]
  analysis: { summary: string; briefs: Brief[]; gaps: string[]; candidates: Candidate[] } | null
  actions: (Proposal & { status: string; result: string | null })[]
  pending_interrupt: Proposal | null
  artifact_path: string | null
  error: string | null
  llm: { provider: string; model: string } | null
  estimate: { prompt_tokens: number; method: string } | null
  usage: { prompt_tokens: number | null; completion_tokens: number | null } | null
  checker: Record<string, number | boolean> | null
}

export function path(id: string) {
  return `/runs/${encodeURIComponent(id)}`
}

export async function request(url: string, init?: RequestInit) {
  const response = await fetch(url, init)
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new Error(body?.error?.message || `Request failed (${response.status})`)
  }
  return response
}

function merge(rows: Run[], run: Run) {
  return rows.some(row => row.id === run.id)
    ? rows.map(row => row.id === run.id ? run : row)
    : [run, ...rows]
}

export function useRuns() {
  const [runs, setRuns] = useState<Run[]>([])
  const [selected, select] = useState<string | null>(null)
  const [connected, setConnected] = useState<boolean | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [progress, setProgress] = useState<Progress | null>(null)
  const version = useRef(0)
  const run = runs.find(row => row.id === selected)
  const live = run?.status === 'running' && run.stage !== 'stopped'
  const busyBoard = runs.some(liveRun)

  const refresh = useCallback(async () => {
    const current = ++version.current
    try {
      const rows: Run[] = await (await request('/runs')).json()
      if (current !== version.current) return
      setRuns(rows)
      setConnected(true)
    } catch {
      if (current === version.current) setConnected(false)
    }
  }, [])

  useEffect(() => {
    refresh()
    const timer = window.setInterval(refresh, busyBoard ? 1000 : 5000)
    return () => clearInterval(timer)
  }, [refresh, busyBoard])

  function snapshot(row: Run) {
    version.current++
    setRuns(rows => merge(rows, row))
    setProgress(null)
  }

  useEffect(() => {
    setProgress(null)
    if (!selected || !live) return
    const stream = new EventSource(`${path(selected)}/events`)
    stream.addEventListener('snapshot', event => {
      const row: Run = JSON.parse(event.data)
      snapshot(row)
      if (row.status !== 'running' || row.stage === 'stopped') stream.close()
    })
    stream.addEventListener('progress', event => setProgress(JSON.parse(event.data) as Progress))
    stream.onerror = refresh
    return () => stream.close()
  }, [selected, live])

  async function planned(id: string, row: Run) {
    while (!row.plan && row.status !== 'failed' && row.status !== 'cancelled') {
      await new Promise(resolve => window.setTimeout(resolve, 200))
      row = await (await request(path(id))).json()
      snapshot(row)
    }
    return row
  }

  async function post(url: string, body?: object) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const response = await request(url, {
        method: 'POST',
        ...(body && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
      })
      let row: Run = await response.json()
      snapshot(row)
      if (url === '/runs') {
        row = await planned(row.id, row)
        if (row.plan?.in_scope) select(row.id)
        else {
          setNotice(
            row.plan?.refusal_reason
            || row.analysis?.summary
            || row.error
            || 'Hermes only researches crypto and public equities.',
          )
          return false
        }
      }
      return true
    } catch (err) {
      setError((err as Error).message)
      return false
    } finally {
      setBusy(false)
      refresh()
    }
  }

  return { runs, run, select, post, error, setError, notice, setNotice, connected, busy, progress: live ? progress : null }
}
