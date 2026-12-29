import type { Result, ViewState } from './spectra'
import type { ReadSection } from './readSpectra'

export type Operation = {
  section?: ReadSection
  offset?: number
  limit?: number
  mode?: 'keep' | 'overlay' | 'stack'
  visibility?: 'keep' | 'show_all' | 'only' | 'show' | 'hide'
  ids?: string[]
  zoom?: 'keep' | 'reset' | 'in' | 'out' | 'interval'
  from?: number
  to?: number
  minSpacing?: number
  peakTable?: 'open' | 'close'
  peak?: { id: string; near?: number; rank?: number }
}
// Apply a patch to the current document, preserving every unrelated manual edit.
export function changeView(data: Result, prev: ViewState, op: Operation): ViewState | null {
  const next = { ...prev }
  const all = data.spectra.map((s) => s.id)
  const known = new Set(all)
  if (op.ids !== undefined && !Array.isArray(op.ids)) return null
  const ids = new Set(op.ids)
  for (const id of ids) if (!known.has(id)) return null
  if (op.mode && op.mode !== 'keep') next.stack = op.mode === 'stack'
  if (op.visibility === 'show_all') next.hidden = []
  else if (op.visibility && op.visibility !== 'keep') {
    if (!ids.size) return null
    if (op.visibility === 'only') next.hidden = all.filter((id) => !ids.has(id))
    else if (op.visibility === 'show') next.hidden = prev.hidden.filter((id) => !ids.has(id))
    else if (op.visibility === 'hide') {
      const hidden = new Set(prev.hidden)
      next.hidden = all.filter((id) => hidden.has(id) || ids.has(id))
    }
  }
  if (next.hidden.length >= all.length) return null
  if (op.zoom === 'reset') next.range = null
  else if (op.zoom && op.zoom !== 'keep') {
    let low = Infinity,
      high = -Infinity
    for (const { x } of data.spectra) {
      low = Math.min(low, x[0])
      high = Math.max(high, x[x.length - 1])
    }
    const [l, h] = prev.range || [low, high]
    const center = prev.pinned ?? (l + h) / 2
    const half = Math.max((high - low) / 240, (h - l) * (op.zoom === 'in' ? 0.325 : 0.8))
    let from = center - half,
      to = center + half
    if (op.zoom === 'interval') {
      if (op.from === undefined || op.to === undefined) return null
      from = Math.min(op.from, op.to)
      to = Math.max(op.from, op.to)
    }
    from = Math.max(low, from)
    to = Math.min(high, to)
    if (!Number.isFinite(from) || !Number.isFinite(to) || from >= to) return null
    next.range = from === low && to === high ? null : [from, to]
    if (prev.pinned !== null && (prev.pinned < from || prev.pinned > to)) next.pinned = null
  }
  return next
}
