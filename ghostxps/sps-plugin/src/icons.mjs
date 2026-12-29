const iconPaths = {
  arrow: 'M20 12H4m6-6-6 6 6 6',
  right: 'M9 5l7 7-7 7',
  left: 'M15 5l-7 7 7 7',
  down: 'M5 9l7 7 7-7',
  compare: 'M12 3v18M8 5H4q-1 0-1 1v12q0 1 1 1h4 M16 5h4q1 0 1 1v12q0 1-1 1h-4 M6 12h3m6 0h3',
  tune: 'M3 6h4m4 0h10M3 12h10m4 0h4M3 18h5m4 0h9 M11 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0M17 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0M12 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
  enter: 'M10 4H4V10 M14 20H20V14 M20 10V4H14 M4 14V20H10',
  expand: 'M6 18 18 6M7 6h11v11',
  info: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 11v6m0-10v.1',
  x: 'M5 5l14 14M19 5 5 19',
  plus: 'M5 12h14M12 5v14',
  minus: 'M5 12h14',
  check: 'M4 12l5 5L20 6',
  swap: 'M4 8h16l-4-4M20 16H4l4 4',
  cal: 'M3 5h18M3 19h18M7 3v4m5-4v4m5-4v4M4 12h16M7 9l-3 3 3 3m10-6 3 3-3 3',
  focus: 'M3 9V4h5M16 4h5V9M3 15v5h5m8 0h5v-5M3 14q5 0 7-5t4 0 7 5',
  folder: 'M3 6V4h7l3 3h8v13H3V6 M3 10h18',
  lock: 'M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3M12 14v3',
  waves: 'M2 14h3l3-6 3 10 3-14 3 10h5',
  undo: 'M4 9v-6M4 9h6M4 9a9 9 0 1 1-1 6',
  list: 'M4 6h1m4 0h11M4 12h1m4 0h11M4 18h1m4 0h11',
}
function I(k, w = 17) {
  return `<svg width="${w}" height="${w}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${iconPaths[k]}"/></svg>`
}
const icons = (id, k, title, cl = '', n = 17) =>
  `<button type="button" class="icon ${cl}" title="${title}" aria-label="${title}" data-act="${id}">${I(k, n)}</button>`
