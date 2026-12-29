import type { Result, Spectrum, ViewState, Pair } from './spectra'
import type { Operation } from './session'

// A peak belongs to a particular analysis and measured sample. The energy
// coordinate alone is ambiguous even on just two spectra of the same material.
export type Peak = {
  id: string
  index: number
  x: number
  height: number
  prominence: number
  widthCm1: number
  snr: number | null
  detectionArea: number
  areaRegion: Pair<number>
}
export type Detection = {
  peaks: Peak[]
  notes?: Record<string, string>
  version: string
  warnings: string[]
  times?: Record<string, number>
  engines?: Record<string, string>
  spacing?: Record<string, number>
  minSpacing: number
  time: number
}
export const peakKey = (peak: Peak) => peak.id + ':' + peak.index
const validNumber = (v: number) => Number.isFinite(v)
const invalid = '寻峰结果与当前光谱不符，已保留原工程。'
export function validateDetection(result: Detection, spectra: Spectrum[], view?: ViewState) {
  if (
    !result ||
    typeof result.version !== 'string' ||
    !result.version ||
    !validNumber(result.time) ||
    !validNumber(result.minSpacing) ||
    result.minSpacing < 0 ||
    !Array.isArray(result.peaks) ||
    !Array.isArray(result.warnings) ||
    result.warnings.some((s) => typeof s !== 'string')
  )
    throw Error(invalid)
  const sources = new Map(spectra.map((s) => [s.id, s]))
  const seen = new Set<string>()
  for (const peak of result.peaks) {
    const s = peak && sources.get(peak.id)
    if (
      !s ||
      !Number.isSafeInteger(peak.index) ||
      !validNumber(peak.x) ||
      s.x[peak.index] !== peak.x ||
      ![peak.height, peak.prominence, peak.widthCm1, peak.detectionArea].every(validNumber) ||
      peak.widthCm1 <= 0 ||
      peak.prominence < 0 ||
      (peak.snr !== null && (!validNumber(peak.snr) || peak.snr < 0)) ||
      !Array.isArray(peak.areaRegion) ||
      peak.areaRegion.length !== 2 ||
      !peak.areaRegion.every(validNumber) ||
      peak.areaRegion[0] < s.x[0] ||
      peak.areaRegion[1] > s.x[s.x.length - 1] ||
      peak.areaRegion[1] - peak.areaRegion[0] !== peak.widthCm1 ||
      peak.areaRegion[0] > peak.x ||
      peak.areaRegion[1] < peak.x ||
      seen.has(peakKey(peak))
    )
      throw Error(invalid)
    seen.add(peakKey(peak))
  }
  if (
    result.notes !== undefined &&
    (!result.notes ||
      typeof result.notes !== 'object' ||
      Array.isArray(result.notes) ||
      Object.entries(result.notes).some(
        ([id, note]) =>
          !seen.has(id) || typeof note !== 'string' || !note.trim() || note.length > 500,
      ))
  )
    throw Error(invalid)
  if (
    view &&
    ((view.peakTable !== undefined && typeof view.peakTable !== 'boolean') ||
      (view.selectedPeak !== undefined && normalizePeak(view, result).selectedPeak === undefined))
  )
    throw Error(invalid)
}

export function normalizePeak(view: ViewState, result?: Detection): ViewState {
  if (view.selectedPeak === undefined) return view
  const match = result?.peaks.find((p) => peakKey(p) === view.selectedPeak)
  if (
    match &&
    match.x === view.pinned &&
    !view.hidden.includes(match.id) &&
    (!view.range || (match.x >= view.range[0] && match.x <= view.range[1]))
  )
    return view
  const { selectedPeak, ...rest } = view
  return rest
}

// Selecting a row outside the zoomed interval pans at the same magnification.
// Do not snap to the sampling grid of the first / previously active spectrum.
export function locatePeak(data: Result, view: ViewState, peak: Peak): ViewState {
  let range = view.range
  if (range && (peak.x < range[0] || peak.x > range[1])) {
    const width = range[1] - range[0]
    let lo = Infinity,
      hi = -Infinity
    for (const s of data.spectra) {
      lo = Math.min(lo, s.x[0])
      hi = Math.max(hi, s.x[s.x.length - 1])
    }
    const from = Math.max(lo, Math.min(hi - width, peak.x - width / 2))
    range = [from, Math.min(hi, Math.max(peak.x, from + width))]
  }
  return {
    ...view,
    range,
    hidden: view.hidden.filter((id) => id !== peak.id),
    pinned: peak.x,
    selectedPeak: peakKey(peak),
    peakTable: true,
  }
}
export const prominenceOrder = (a: Peak, b: Peak) =>
  b.prominence - a.prominence || b.x - a.x || a.id.localeCompare(b.id)
export function resolvePeak(
  result: Detection,
  op: NonNullable<Operation['peak']>,
): Peak | undefined {
  const list = result.peaks.filter((p) => p.id === op.id)
  if (op.near !== undefined && op.rank === undefined && Number.isFinite(op.near)) {
    const target = op.near
    const dist = (p: Peak) => Math.abs(p.x - target)
    list.sort((a, b) => dist(a) - dist(b))
    // Don't choose arbitrarily between two equally close peaks.
    if (list.length > 1 && dist(list[0]) === dist(list[1])) return
    return list[0]
  }
  if (
    op.rank !== undefined &&
    op.near === undefined &&
    Number.isSafeInteger(op.rank) &&
    op.rank > 0
  )
    return list.sort(prominenceOrder)[op.rank - 1]
}

// An annotation belongs to one detected sample in one analysis version, never to the instrument data.
export function annotatePeak(result: Detection, peak: Peak, value: string): Detection {
  const key = peakKey(peak)
  const text = value.trim()
  if (!result.peaks.includes(peak) || text.length > 500) throw Error(invalid)
  if ((result.notes?.[key] || '') === text) return result
  const notes = { ...result.notes }
  if (text) notes[key] = text
  else delete notes[key]
  return { ...result, notes: Object.keys(notes).length ? notes : undefined }
}

export function peakCSV(result: Detection, spectra: Spectrum[]) {
  const map = new Map(spectra.map((s) => [s.id, s]))
  const columns = [
    '谱代号',
    '原谱升序索引_从0开始',
    '波数_cm-1',
    '原谱读数',
    '原谱单位',
    '校正峰高_吸光度',
    '突出度',
    '半突出度宽_cm-1',
    '信噪比',
    '检测面积_吸光度cm-1',
    '积分下限_cm-1',
    '积分上限_cm-1',
    '最小峰距_cm-1',
    '引擎',
    '计算时间_UTC',
  ]
  if (result.notes) columns.push('人工备注')
  const rows = result.peaks.map((p) => {
    const note = result.notes?.[peakKey(p)] || ''
    const safeNote = /^[=+@－＋＝＠-]/.test(note) ? "'" + note : note
    const s = map.get(p.id)!
    const engine =
      'GhostFTIR ' + (result.engines?.[p.id] ?? result.version).replace(/^GhostFTIR\s*/i, '')
    return [
      p.id,
      p.index,
      p.x,
      s.y[p.index],
      s.unit,
      p.height,
      p.prominence,
      p.widthCm1,
      p.snr ?? '',
      p.detectionArea,
      ...p.areaRegion,
      result.spacing?.[p.id] ?? result.minSpacing,
      '"' + engine.replaceAll('"', '""') + '"',
      new Date(result.times?.[p.id] ?? result.time).toISOString(),
      ...(result.notes ? ['"' + safeNote.replaceAll('"', '""') + '"'] : []),
    ].join(',')
  })
  return '\uFEFF' + [columns.join(','), ...rows, ''].join('\r\n')
}
