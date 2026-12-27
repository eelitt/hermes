import type { Brief, Progress, Proposal, Run } from './runs'

export const friendly = {
  queued: 'Waiting in line',
  planning: 'Planning',
  researching: 'Gathering evidence',
  analyzing: 'Analyzing and finalizing',
  awaiting_approval: 'Awaiting your review',
  stopped: 'Paused',
  done: 'Finished',
  failed: "Couldn't finish",
  cancelled: 'Cancelled',
} as const

const facts: Record<string, string> = {
  price_usd: 'Price',
  price: 'Price',
  market_cap: 'Market cap',
  volume_24h: '24-hour volume',
  average_volume: 'Average volume',
  change_24h_pct: '24-hour change',
  change_30d_pct: '30-day change',
  trailing_pe: 'P/E',
  forward_pe: 'Forward P/E',
  trailing_eps: 'Earnings per share',
  forward_eps: 'Forward earnings',
  revenue_growth: 'Revenue growth',
  profit_margin: 'Profit margin',
  sector: 'Sector',
  industry: 'Industry',
  currency: 'Currency',
}

const tools: Record<string, string> = {
  watchlist_list: 'Checking your watchlist',
  crypto_quote: 'Looking up the price',
  crypto_profile: 'Reading the coin profile',
  crypto_search: 'Searching for matching coins',
  equity_search: 'Checking the company and ticker',
  equity_quote: 'Looking up the stock price',
  equity_profile: 'Reading the company profile',
  equity_snapshot: 'Checking the latest snapshot',
  search_web: 'Searching the web',
  watchlist_add: 'Saving to your watchlist',
  note_save: 'Saving a note',
  export_markdown: 'Saving the report',
}

const nodes: Record<string, string> = {
  planner: 'Planning the research',
  researcher: 'Gathering market data',
  analyst: 'Writing the brief',
  actor: 'Preparing the next save',
}

export function factLabel(field: string) {
  return facts[field] ?? field.replaceAll('_', ' ')
}

export function activity(progress: Progress | null, run: Run): string {
  if (!progress) {
    if (run.stage === 'queued') return 'Waiting for an earlier run to finish.'
    if (run.stage === 'planning') return 'Working out what to look up.'
    if (run.stage === 'researching') return 'Collecting research evidence.'
    if (run.stage === 'analyzing') return 'Analyzing findings or processing proposed actions.'
    if (run.stage === 'awaiting_approval') return 'Waiting for you to approve or skip a save.'
    return ''
  }
  if (progress.tool_name) {
    const label = tools[progress.tool_name] ?? 'Looking something up'
    if (progress.event === 'tool.finished' && progress.ok === false) return `${label} didn't work.`
    return progress.event === 'tool.finished' ? `${label}.` : `${label}…`
  }
  if (progress.event.startsWith('llm.')) return progress.event.endsWith('finished') ? 'Finished thinking.' : 'Thinking…'
  return nodes[progress.name ?? ''] ?? activity(null, run)
}

export function outcome(run: Run) {
  if (run.research_quality === 'insufficient_evidence') return run.analysis?.summary || 'Insufficient evidence.'
  const { stage, error, plan } = run
  if (plan?.in_scope === false) return plan.refusal_reason || 'This request is outside the research scope.'
  if (stage === 'cancelled') return 'This run was cancelled. Any completed saves and exports remain in place.'
  if (stage !== 'failed' && stage !== 'stopped') return ''
  if (error?.startsWith('Uncertain write')) return 'Hermes could not confirm whether a save finished. Resume this run to retry the same approved action.'
  if (error?.startsWith('Missing XAI_API_KEY')) return 'The model or its API key is missing from the server configuration.'
  if (/timeout/i.test(error ?? '')) return 'An operation timed out before research could finish.'
  if (error?.startsWith('Invalid Plan:')) return 'The model could not produce a valid research plan.'
  if (error?.startsWith('Invalid Draft')) return 'The model could not produce a valid research brief.'
  if (/authentication|permissiondenied/i.test(error ?? '')) return 'The service rejected access. Check the configured credentials and permissions.'
  if (/ratelimit/i.test(error ?? '')) return 'A service rate limit interrupted research. Try again later.'
  if (/connectionerror/i.test(error ?? '')) return 'Hermes could not connect to a required service.'
  if (/schema|structured output/i.test(error ?? '')) return 'The model response did not match the required format.'
  if (stage === 'stopped') return 'Research paused before it finished. Resume from the saved step.'
  return 'Research could not finish. No further explanation is available.'
}

export function statusText(run: Run) {
  if (run.research_quality === 'insufficient_evidence') return 'Research unsuccessful'
  if (run.research_quality === 'partial' && run.stage === 'done') return 'Partial research'
  if (run.plan?.in_scope === false) return 'Outside research scope'
  if (run.stage === 'queued') return 'Queued · Position ' + run.queue_position
  return friendly[run.stage]
}

export function approvalTitle(action: Proposal) {
  const symbol = typeof action.arguments.symbol === 'string' ? action.arguments.symbol : ''
  const name = typeof action.arguments.name === 'string' ? action.arguments.name : symbol
  if (action.tool_name === 'watchlist_add') return `Save ${name || 'this asset'} to your watchlist?`
  if (action.tool_name === 'note_save') return 'Save a note?'
  if (action.tool_name === 'export_markdown') return 'Save the research report?'
  return 'Approve this save?'
}

export function approvalFields(action: Proposal) {
  const args = action.arguments
  if (action.tool_name === 'export_markdown') {
    const body = typeof args.body_markdown === 'string' ? args.body_markdown : ''
    return [
      ['Title', String(args.title ?? 'Research report')],
      ['Report', body],
    ] as const
  }
  const rows: [string, string][] = []
  for (const [key, label] of [
    ['name', 'Name'],
    ['symbol', 'Ticker'],
    ['asset_type', 'Type'],
    ['thesis', 'Why watch'],
    ['coin_id', 'CoinGecko ID'],
    ['entry_criteria', 'Entry criteria'],
    ['flip_if', 'What would change this'],
    ['confidence', 'Confidence'],
    ['title', 'Title'],
    ['body_markdown', 'Note'],
  ] as const) {
    const value = args[key]
    if (typeof value === 'string' && value) rows.push([label, value])
  }
  if (Array.isArray(args.tags)) rows.push(['Tags', args.tags.map(String).join(', ')])
  if (Array.isArray(args.risks) && args.risks.length) rows.push(['Risks', args.risks.map(String).join('\n')])
  return rows
}

export function keyFacts(facts: Brief['facts']) {
  const preferred = ['price_usd', 'price', 'market_cap', 'change_24h_pct', 'trailing_pe', 'sector']
  const ranked = [...facts].sort((a, b) => {
    const ai = preferred.indexOf(a.field)
    const bi = preferred.indexOf(b.field)
    return (ai < 0 ? 99 : ai) - (bi < 0 ? 99 : bi)
  })
  return ranked.slice(0, 5)
}
