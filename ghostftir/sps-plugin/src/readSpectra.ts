import type { Result, ViewState } from './spectra'
import type { Detection } from './detection'
type FigureDoc = { result: Result; view: ViewState; detection?: Detection; origins?: string[] }
import type { Operation } from './session'
import type { Spectrum } from './spectra'

export type ReadSection = 'summary' | 'points' | 'peaks'
export type SpectrumPage = {
  section: ReadSection
  rows: (string | number | null)[][]
  total: number
  offset: number
  nextOffset: number | null
  selectedPeak?: string
  pinnedCm1?: number
  analysis?: { version: string; minSpacing: number | null; warnings: string[] }
}

// Each trace may have a different, irregular grid. Return inclusive range bounds
// without interpolating or allocating a copy of the full figure for every page.
function boundary(x: number[], value: number, after: boolean) {
  let lo = 0,
    hi = x.length
  while (lo < hi) {
    const i = Math.floor((lo + hi) / 2)
    if (x[i] < value || (after && x[i] === value)) lo = i + 1
    else hi = i
  }
  return lo
}

function sample(s: Spectrum, i: number) {
  return [s.id, s.unit, i, s.x[i], s.y[i]]
}

export function readSpectra(
  doc: FigureDoc,
  args: Operation,
): { code: string; data?: SpectrumPage } {
  const { result, detection, view } = doc
  const { section, ids, offset = 0, limit = 128 } = args
  if (!result) return { code: 'no_plot' }
  if (!section) return { code: 'unsupported' }
  if (section === 'peaks' && !detection) return { code: 'no_peaks' }
  const wanted = ids && new Set(ids)
  const traces = new Map(
    result.spectra.filter((s) => !wanted || wanted.has(s.id)).map((s) => [s.id, s]),
  )
  if (wanted && traces.size !== wanted.size) return { code: 'unknown_spectrum' }
  if ([args.from, args.to].some((v) => v !== undefined && !Number.isFinite(v)))
    return { code: 'invalid_range' }
  const low = args.from === undefined ? -Infinity : Math.min(args.from, args.to ?? Infinity)
  const high = args.to === undefined ? Infinity : Math.max(args.from ?? -Infinity, args.to)
  const rows: SpectrumPage['rows'] = []
  let total = 0,
    size = 0
  // Back off before the HTTP and model tool-output limits. Always return a cursor.
  function append(row: SpectrumPage['rows'][number]) {
    if (rows.length >= limit) return false
    size += JSON.stringify(row).length + 1
    if (size > 9000) return false
    rows.push(row)
    return true
  }

  if (section === 'points') {
    for (const s of traces.values()) {
      const start = boundary(s.x, low, false)
      const end = boundary(s.x, high, true)
      for (let i = start + Math.max(0, offset - total); i < end; i++) {
        if (!append(sample(s, i))) break
      }
      total += end - start
    }
  } else if (section === 'peaks') {
    for (const p of detection!.peaks) {
      const s = traces.get(p.id)
      if (!s || p.x < low || p.x > high) continue
      if (total++ < offset || rows.length >= limit || size > 9000) continue
      append([
        ...sample(s, p.index),
        p.height,
        p.prominence,
        p.widthCm1,
        p.snr,
        p.detectionArea,
        p.areaRegion[0],
        p.areaRegion[1],
      ])
    }
  } else {
    const counts = new Map<string, number>()
    for (const p of detection?.peaks ?? []) counts.set(p.id, (counts.get(p.id) ?? 0) + 1)
    total = traces.size
    let n = 0
    for (const [index, { id, x, y, unit }] of result.spectra.entries()) {
      if (!traces.has(id)) continue
      if (n++ < offset) continue
      if (rows.length >= limit) break
      let min = 0,
        max = 0
      for (let i = 1; i < y.length; i++) {
        if (y[i] < y[min]) min = i
        if (y[i] > y[max]) max = i
      }
      const origin = doc.origins?.[index] || 'input'
      if (
        !append([
          id,
          unit,
          origin,
          x.length,
          x[0],
          x[x.length - 1],
          y[min],
          x[min],
          y[max],
          x[max],
          detection ? (counts.get(id) ?? 0) : null,
        ])
      )
        break
    }
  }
  if (offset > total) return { code: 'invalid_offset' }
  const data: SpectrumPage = {
    section,
    rows,
    total,
    offset,
    nextOffset: offset + rows.length < total ? offset + rows.length : null,
  }
  if (view.selectedPeak && traces.has(view.selectedPeak.split(':')[0]))
    data.selectedPeak = view.selectedPeak
  if (view.pinned != null) data.pinnedCm1 = view.pinned
  if (detection && section !== 'points') {
    const { version, minSpacing, warnings } = detection
    data.analysis = { version, minSpacing, warnings: [...new Set(warnings)] }
  }
  return { code: 'ok', data }
}
