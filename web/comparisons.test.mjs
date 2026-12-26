import test from 'node:test'
import assert from 'node:assert/strict'
import { comparisons, changes, argumentsFor } from './src/comparisons.ts'

function report(id, month, currency = 'USD') {
  const date = '2026-0' + month + '-01'
  const facts = Object.entries({ currency: JSON.stringify(currency), price: String(100 * month),
    revenue_growth: String(month / 10), trailing_pe: String(20 - month) })
    .map(([field, value]) => ({field, value, as_of: date}))
  const brief = {source: 'yahoo:EX', asset_type: 'equity', symbol: 'EX', name: 'Example',
    identity_checked: true, facts}
  return {id, started_at: date, finished_at: date, status: 'completed', analysis: {
    briefs: [brief], findings: [{topic:'bull', asset:brief.source, text:id}, {topic:'risk',asset:'other'}]
  }}
}

test('latest matching baseline, manual choice and deleted baseline fallback', () => {
  const current = report('current',3), older = report('older',1), latest = report('latest',2)
  const rows = [older, current, report('future',4), latest, {...latest,status:'failed',id:'bad'}]
  const [pair] = comparisons(current, rows, {})
  assert.equal(pair.options.length,2)
  assert.equal(pair.report.id,'latest')
  assert.deepEqual(changes(pair).map(m => m.label),['+50%', '+10 pp', '-1x'])
  assert.deepEqual(argumentsFor(pair.report,pair.asset).map(f => f.text),['latest'])
  const choice = {'yahoo:EX':'older'}
  assert.equal(comparisons(current,rows,choice)[0].report.id,'older')
  assert.equal(comparisons(current,[latest],choice)[0].report.id,'latest')
})

test('incompatible units, missing dates, and uncertain identities', () => {
  const current = report('current',3), old = report('old',1,'EUR')
  const prior = old.analysis.briefs[0]
  prior.facts[2].as_of = null
  assert.deepEqual(changes(comparisons(current,[old],{})[0]).map(m => m.label),['-2x'])
  prior.name = 'Different issuer'
  assert.equal(comparisons(current,[old],{}).length,0)
  prior.name = 'Example'
  prior.identity_checked = false
  assert.equal(comparisons(current,[old],{}).length,0)
})

test('crypto matching requires the same CoinGecko ID', () => {
  const current = report('current',3), old = report('old',1)
  for (const r of [current,old]) Object.assign(r.analysis.briefs[0],{asset_type:'crypto',source:'coingecko:one'})
  assert.equal(comparisons(current,[old],{}).length,1)
  old.analysis.briefs[0].source = 'coingecko:two'
  assert.equal(comparisons(current,[old],{}).length,0)
})
