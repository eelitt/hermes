import { useCallback, useEffect, useRef, useState } from 'react'

export const columns = {
  planning: 'Planning', researching: 'Researching', analyzing: 'Analyzing',
  awaiting_approval: 'Awaiting approval', done: 'Done', failed: 'Failed',
}
export const labels = { ...columns, queued: 'Queued', stopped: 'Stopped', cancelled: 'Cancelled' }
const stopped = { planner: 'planning', researcher: 'researching', analyst: 'analyzing', actor: 'awaiting_approval' }

export function column(run: Run) {
  if (run.plan?.in_scope === false) return null
  if (run.research_quality === 'insufficient_evidence') return 'failed'
  if (run.stage === 'stopped') return stopped[run.next_node ?? 'planner']
  if (run.stage === 'queued') return 'planning'
  if (run.stage === 'cancelled') return 'failed'
  return run.stage
}

export function coverage(run: Run) {
  const steps = run.plan?.steps ?? []
  const done = steps.filter(s => s.status === 'done').length
  const skipped = steps.filter(s => s.status === 'skipped').length
  return { done, skipped, failed: steps.filter(s => s.status === 'failed').length, total: steps.length }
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

export interface Finding {
  topic: 'context' | 'catalyst' | 'risk' | 'valuation' | 'monitor' | 'comparison' | 'news' | 'bull' | 'bear' | 'event'
  asset?: string | null
  basis?: string
  warning?: string | null
  signal?: string | null
  timing?: string | null
  event_date?: string | null
  event_end?: string | null
  text: string
  sources: string[]
  impact?: string | null
}

export interface Article {
  title: string
  url: string
  publisher: string
  category?: string
  published_at: string | null
  retrieved_at: string
  recent: boolean
}

export interface Brief extends Candidate {
  identity_checked?: boolean
  prior_risks?: string[]
  prior_criteria?: string | null
  prior_flip?: string | null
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

interface Quality {
  research_quality?: 'complete' | 'partial' | 'insufficient_evidence' | null
  quality_reasons?: string[] | null
}

export interface Run extends Quality {
  id: string
  goal: string
  status: 'running' | 'interrupted' | 'completed' | 'failed' | 'cancelled'
  stage: keyof typeof labels
  next_node: keyof typeof stopped | null
  queue_position: number | null
  created_at?: string | null
  started_at?: string | null
  finished_at?: string | null
  deep?: boolean
  read_limit?: number
  research_rounds: number
  plan: { steps: { id: string; objective: string; status: string; tool_names: string[] }[]; in_scope: boolean; refusal_reason: string | null } | null
  notes: { claim: string; source: string; kind: string }[]
  analysis: Quality & { findings?: Finding[]; articles?: Article[]; limitations?: string[] | null; summary: string; briefs: Brief[]; gaps: string[]; candidates: Candidate[] } | null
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

class RequestError extends Error {
  constructor(readonly code: string, message: string) { super(message) }
}

export async function request(url: string, init?: RequestInit) {
  const response = await fetch(url, init)
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new RequestError(body?.error?.code, body?.error?.message || `Request failed (${response.status})`)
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
  const [cleanupId, setCleanupId] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const uncertain = useRef<{ id: string; goal: string; auto_approve: boolean; deep: boolean } | null>(null)
  const [submitting, setSubmitting] = useState(false)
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
    let disposed = false
    stream.addEventListener('snapshot', event => {
      if (disposed) return
      const row: Run = JSON.parse(event.data)
      snapshot(row)
      if (row.status !== 'running' || row.stage === 'stopped') {
        disposed = true
        stream.close()
      }
    })
    stream.addEventListener('progress', event => {
      if (!disposed) setProgress(JSON.parse(event.data) as Progress)
    })
    stream.onerror = refresh
    return () => { disposed = true; stream.close() }
  }, [selected, live])

  async function post(url: string, body?: object): Promise<Run | null> {
    const previous = version.current
    setBusy(true)
    setError('')
    try {
      const response = await request(url, {
        method: 'POST',
        ...(body && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
      })
      const row: Run = await response.json()
      if (previous === version.current || url === '/runs') snapshot(row)
      return row
    } catch (err) {
      if (url === '/runs' && (!(err instanceof RequestError) || !err.code)) throw err
      setError(err instanceof RequestError ? err.message : 'Could not confirm the action. Check the latest run status.')
      return null
    } finally {
      setBusy(false)
      refresh()
    }
  }

  async function deleteRun(id: string) {
    setBusy(true)
    setError('')
    try {
      const result = await request(path(id) + '/delete', { method: 'POST' })
      setCleanupId(result.status === 202 ? id : null)
      version.current++
      setRuns(rows => rows.filter(row => row.id !== id))
      select(current => current === id ? null : current)
    } catch (err) {
      setError(err instanceof RequestError ? err.message : 'Could not confirm deletion. Check run history.')
    } finally {
      setBusy(false)
      refresh()
    }
  }

  async function start(goal: string, auto: boolean, deep: boolean) {
    const saved = uncertain.current
    const submission = saved && saved.goal === goal && saved.auto_approve === auto && saved.deep === deep
      ? saved : { id: crypto.randomUUID().replaceAll('-', ''), goal, auto_approve: auto, deep }
    setSubmitting(true)
    try {
      const row = await post('/runs', submission)
      uncertain.current = null
      return row
    } catch {
      // A lost response can hide an accepted run. Reuse its id on retry.
      uncertain.current = submission
      try {
        const row: Run = await (await request(path(submission.id))).json()
        snapshot(row)
        uncertain.current = null
        return row
      } catch {
        setError('Could not confirm the start. Retry the same request to check without duplicating it.')
        return null
      }
    } finally {
      setSubmitting(false)
    }
  }

  return { runs, run, select, start, deleteRun, cleanupId, submitting, post, error, setError, connected, busy: busy || submitting, progress: live ? progress : null }
}
