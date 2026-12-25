const icons = {
  settings: 'M10 3h4l.6 2.4 1.8 1 2.4-.7 2 3.5-1.8 1.7v2.2l1.8 1.7-2 3.5-2.4-.7-1.8 1L14 21h-4l-.6-2.4-1.8-1-2.4.7-2-3.5L5 13.1v-2.2L3.2 9.2l2-3.5 2.4.7 1.8-1z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  detail: 'M6 9l12-6 3 7-13 4zM7 12l-4 2-1-3 4-2m6 4-5 8m5-8 5 8m-5-8v5',
  board: 'M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0M3 19C-2 14 17 1 21 5S7 23 3 19Z',
  chart: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 5l1.6 5.4L19 12l-5.4 1.6L12 19l-1.6-5.4L5 12l5.4-1.6Z',
  signal: 'M5 5a10 10 0 0 0 0 14M19 5a10 10 0 0 1 0 14M8 8a6 6 0 0 0 0 8m8-8a6 6 0 0 1 0 8M14 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
  stars: 'M5 17l4-9 6 6 4-9M6 18a1.5 1.5 0 1 1-3 0 1.5 1.5 0 1 1 3 0M10 7a1 1 0 1 1-2 0 1 1 0 1 1 2 0M17 15a1.5 1.5 0 1 1-3 0 1.5 1.5 0 1 1 3 0M20 4h.1',
  plus: 'M10 4Q11 12 18 13Q11 14 10 22Q9 14 2 13Q9 12 10 4ZM19 2v6m-3-3h6',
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
