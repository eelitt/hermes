import { useLayoutEffect, useState } from 'react'
import { Horizon } from './Horizon'
import type { Run } from './runs'

function preference(key: string, values: string[]) {
  const saved = localStorage.getItem('hermes.ui.' + key)
  return saved && values.includes(saved) ? saved : values[0]
}

const themes = ['system', 'dark', 'light']
const backgrounds = ['animated', 'still', 'off']

export function Appearance() {
  const [theme, setTheme] = useState(() => preference('theme', themes))
  const [background, setBackground] = useState(() => preference('background', backgrounds))
  useLayoutEffect(() => {
    const device = matchMedia('(prefers-color-scheme: dark)')
    function apply() {
      document.documentElement.dataset.theme = theme === 'system' ? device.matches ? 'dark' : 'light' : theme
      document.documentElement.dataset.background = background
    }
    apply()
    localStorage.setItem('hermes.ui.theme', theme)
    localStorage.setItem('hermes.ui.background', background)
    device.addEventListener('change', apply)
    return () => device.removeEventListener('change', apply)
  }, [theme, background])
  return <>
    <button className="appearance" aria-label="Appearance" title="Appearance" popoverTarget="appearance">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
        <circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16Z" fill="currentColor"/>
      </svg>
    </button>
    <div id="appearance" popover="auto" className="popover">
      <h2>Appearance</h2>
      <label>Theme<select value={theme} onChange={e => setTheme(e.target.value)}>
        <option value="system">System</option><option value="dark">Dark · Deep Space</option>
        <option value="light">Light · Orbital Dawn</option>
      </select></label>
      <label>Background<select value={background} onChange={e => setBackground(e.target.value)}>
        <option value="animated">Animated</option><option value="still">Still</option><option value="off">Off</option>
      </select></label>
      <small className="reduced">Device settings limit animation.</small>
    </div>
  </>
}

export function Sky({ ascending, rows, stage, board, dashboard, connected, submitting }: {
  ascending: boolean; rows: Run[]; stage?: Run['stage']; board: boolean; dashboard: boolean; connected: boolean | null; submitting: boolean
}) {
  const overall = rows.find(row => row.stage === 'awaiting_approval')
    ?? rows.find(row => row.queue_position === 0) ?? rows.find(row => row.stage === 'queued')
  const state = !connected || dashboard ? 'idle' : board ? overall?.stage : submitting ? 'planning' : stage
  const scene = board || dashboard ? 'orbit' : 'earth'
  return <div className="sky" data-scene={scene} data-ascent={ascending} data-quiet={dashboard || (!board && !!stage)} data-stage={state ?? 'idle'} aria-hidden="true">
    <Horizon scene={scene} ascending={ascending} stage={state ?? 'idle'}/>
  </div>
}
