const icons = {
  detail: 'M3 4h18v16H3z M9 4v16',
  board: 'M3 4h18v16H3z M9 4v16 M15 4v16',
  plus: 'M5 12h14 M12 5v14',
  arrow: 'M4 12h16m-7-7 7 7-7 7',
  insert: 'M6 18 18 6M7 6h11v11',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-2 5 6 6',
  history: 'M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v6l4 2',
  compare: 'M3 7h17l-4-4M21 17H4l4 4',
  equity: 'M3 20h18M5 16v-5m6 5V7m6 9V3',
  watch: 'M5 4q0-1 1-1h12q1 0 1 1v17l-7-5-7 5z',
  close: 'M6 6l12 12M18 6 6 18',
  menu: 'M3 6h18M3 12h18M3 18h18',
}

export function Icon({ name }: { name: keyof typeof icons }) {
  return <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <path d={icons[name]} />
  </svg>
}

export function Contours() {
  return <svg aria-hidden="true" className="contours" viewBox="0 0 360 135" fill="none">
    <defs>
      <linearGradient id="ink">
        <stop stopColor="#007568" stopOpacity="0"/>
        <stop offset=".64" stopColor="#007568" stopOpacity=".8"/>
        <stop offset="1" stopColor="#007568" stopOpacity=".12"/>
      </linearGradient>
    </defs>
    {Array.from({length: 33}, (_, i) => (
      <path key={i} stroke="url(#ink)" strokeWidth=".85"
        d={`M0 ${96+i*1.9} C70 ${130-i*2.4} 85 ${35+i*3.2} 142 ${74+i*1.45}
        S224 ${-53+i*6} 278 ${45+i*2.4} Q313 ${105-i*1.9} 360 ${56+i*3}`} />
    ))}
  </svg>
}
