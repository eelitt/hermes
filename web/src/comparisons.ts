import type { Brief, Run } from './runs'

function compatible(a: Brief, b: Brief) {
  if (a.asset_type !== b.asset_type || a.source !== b.source ||
      a.identity_checked === false || b.identity_checked === false) return false
  if (a.asset_type === 'crypto') return a.source.startsWith('coingecko:')
  return a.identity_checked && b.identity_checked && a.symbol === b.symbol &&
    a.name.trim().toLowerCase() === b.name.trim().toLowerCase()
}

export function comparisons(run: Run, runs: Run[], chosen: Record<string, string>) {
  const timestamp = run.created_at ?? run.started_at
  if (!timestamp || !run.analysis || run.status === 'failed' || run.status === 'cancelled') return []
  const start = Date.parse(timestamp)
  const earlier = runs.filter(r => r.id !== run.id && r.status === 'completed' && r.analysis &&
    r.finished_at && Date.parse(r.finished_at) <= start)
    .sort((a,b) => Date.parse(b.finished_at!) - Date.parse(a.finished_at!))
  return run.analysis.briefs.flatMap(current => {
    const options = earlier.flatMap(report => {
      const asset = report.analysis!.briefs.find(b => compatible(current, b))
      return asset ? [{ asset, report }] : []
    })
    if (!options.length) return []
    const selected = options.find(o => o.report.id === chosen[current.source]) ?? options[0]
    return [{ current, options, ...selected }]
  })
}

export type Comparison = ReturnType<typeof comparisons>[number]

const fields = ['price', 'price_usd', 'market_cap', 'revenue_growth', 'profit_margin',
  'trailing_pe', 'forward_pe', 'volume_24h', 'change_24h_pct', 'change_30d_pct']

export function changes({ current, asset }: Comparison) {
  const currency = (b: Brief) => b.facts.find(f => f.field === 'currency')?.value
  return fields.flatMap(field => {
    const before = asset.facts.find(f => f.field === field)
    const after = current.facts.find(f => f.field === field)
    if (!before?.as_of || !after?.as_of || !(Date.parse(before.as_of) < Date.parse(after.as_of))) return []
    if (['price','market_cap'].includes(field) && current.asset_type === 'equity' &&
        (!/^"[A-Z]{3}"$/.test(currency(current) ?? '') || currency(current) !== currency(asset))) return []
    if (!before.value.trim() || !after.value.trim()) return []
    const a = Number(before.value), b = Number(after.value)
    if (!Number.isFinite(a) || !Number.isFinite(b)) return []
    const ratio = ['profit_margin','revenue_growth'].includes(field)
    const points = ratio || field.endsWith('_pct')
    const multiple = field.endsWith('_pe')
    if (!points && !multiple && a <= 0) return []
    const delta = points ? (b-a) * (ratio ? 100 : 1) : multiple ? b-a : (b-a) / a * 100
    if (!Number.isFinite(delta)) return []
    const formatted = delta.toLocaleString('en-US', { signDisplay: 'exceptZero', maximumFractionDigits: 2 })
    return [{ before, after, delta, label: formatted + (points ? ' pp' : multiple ? 'x' : '%') }]
  })
}

export function argumentsFor(run: Run, asset: Brief) {
  return run.analysis?.findings?.filter(f =>
    ['bull','bear','risk','catalyst'].includes(f.topic) &&
    (f.asset === asset.source || (!f.asset && (run.analysis!.briefs.length === 1 || f.sources.includes(asset.source))))
  ) ?? []
}
