import formats from './formats.json' with { type: 'json' }
export const units = { absorbance: '吸光度', percent: '透过率 (%)', transmittance: '透过率 (0–1)' }
export type Kind = keyof typeof units
export type Spectrum = { id: string; x: number[]; y: number[]; unit: Kind }
export type Pair<T> = [T, T]

// Zero-based source order, using Excel's column labels A ... Z, AA ... AZ, BA ...
export function spectrumId(index: number): string {
  if (!Number.isSafeInteger(index) || index < 0) throw new RangeError('光谱序号无效。')
  let id = ''
  for (let n = index; n >= 0; n = Math.floor(n / 26) - 1)
    id = String.fromCharCode(65 + (n % 26)) + id
  return id
}

const palette = [
  '#087b6b',
  '#496bc3',
  '#bd6823',
  '#8655b1',
  '#b64162',
  '#27779c',
  '#66903b',
  '#89583a',
  '#a78b18',
  '#ad498a',
  '#444e91',
  '#2e866c',
  '#bb563b',
  '#236b81',
  '#a54b43',
  '#487636',
  '#7d4b76',
  '#197e88',
  '#586b9b',
  '#9b6d27',
  '#74549b',
  '#41845d',
  '#ad4856',
  '#316caf',
  '#806142',
  '#356376',
]
// Keep the familiar palette, then rotate the hue by the golden angle.
// Assignment depends only on source order, never on which traces happen to be visible.
export function spectrumColor(index: number): string {
  const hue = palette[index] ?? 'hsl(' + ((index * 137.507764) % 360).toFixed(4) + ' 54% 34%)'
  // Preserve series identity while lifting the same hue on dark backgrounds.
  return 'color-mix(in srgb, ' + hue + ', var(--ink) var(--trace-tint))'
}

export type Result = {
  spectra: Spectrum[]
  names: string[]
  warnings: string[]
}

// The plugin owns the view. Pointer hover is ephemeral.
export interface ViewState {
  peakTable?: boolean
  selectedPeak?: string
  stack: boolean
  hidden: string[]
  range: Pair<number> | null
  pinned: number | null
}

export function defaultView(): ViewState {
  return { stack: true, hidden: [], range: null, pinned: null }
}

export const accepted = [...formats.extensions, ...formats.numericExamples]
  .map((s) => '.' + s)
  .join(',')
export function validFileName(name: string): boolean {
  const pos = name.lastIndexOf('.')
  if (pos < 0) return false
  const suffix = name.slice(pos + 1).toLowerCase()
  return (
    formats.extensions.includes(suffix) || (!!formats.numericExtension && /^[0-9]+$/.test(suffix))
  )
}
export function validateSpectra(spectra: Spectrum[], count: number, kind: Kind) {
  if (
    !Array.isArray(spectra) ||
    spectra.length !== count ||
    spectra.some((s, i) => {
      return (
        s?.id !== spectrumId(i) ||
        s.unit !== kind ||
        !Array.isArray(s.x) ||
        !Array.isArray(s.y) ||
        s.x.length < 3 ||
        s.x.length !== s.y.length ||
        s.x.some(
          (v, j) => !Number.isFinite(v) || !Number.isFinite(s.y[j]) || (j > 0 && v <= s.x[j - 1]),
        )
      )
    })
  )
    throw new Error('未取得所有光谱的完整曲线，请检查样品编号、波数和强度列。')
}
// x follows the plugin's ascending sample order, even though the picture is reversed.
export function nearest(x: number[], value: number) {
  let lo = 0,
    hi = x.length - 1
  while (lo < hi) {
    const mid = (lo + hi) >>> 1
    if (x[mid] < value) lo = mid + 1
    else hi = mid
  }
  return lo > 0 && value - x[lo - 1] <= x[lo] - value ? lo - 1 : lo
}

export type Reading = { x: number; y: number }
export function readPoint(s: Spectrum, at: number): Reading | null {
  if (at < s.x[0] || at > s.x[s.x.length - 1]) return null
  const i = nearest(s.x, at)
  return { x: s.x[i], y: s.y[i] }
}

export function ticks(lo: number, hi: number, count: number) {
  const unit = (hi - lo) / count
  if (!Number.isFinite(unit) || unit <= 0) return []
  const magnitude = 10 ** Math.floor(Math.log10(unit))
  const step = ([1, 2, 2.5, 5, 10].find((k) => k * magnitude >= unit) ?? 10) * magnitude
  const start = Math.ceil(lo / step - 1e-8)
  return Array.from(
    { length: Math.min(50, Math.max(0, Math.floor(hi / step + 1e-8) - start + 1)) },
    (_, k) => Number(((start + k) * step).toPrecision(10)),
  )
}

// Retain extrema in each pixel column for large inputs. Cursor readings always use the original samples.
export function trace(
  s: Spectrum,
  lo: number,
  hi: number,
  width: number,
  px: (x: number) => number,
  py: (y: number) => number,
) {
  const start = Math.max(0, nearest(s.x, lo) - 1)
  const end = Math.min(s.x.length - 1, nearest(s.x, hi) + 1)
  let path = ''
  function add(i: number) {
    path += (path ? 'L' : 'M') + px(s.x[i]).toFixed(2) + ' ' + py(s.y[i]).toFixed(2)
  }
  if (end - start < width * 3) {
    for (let i = start; i <= end; i++) add(i)
    return path
  }
  for (let i = start; i <= end;) {
    const pixel = Math.floor(px(s.x[i]))
    let min = i,
      max = i,
      j = i + 1
    while (j <= end && Math.floor(px(s.x[j])) === pixel) {
      if (s.y[j] < s.y[min]) min = j
      if (s.y[j] > s.y[max]) max = j
      j++
    }
    add(i)
    for (const a of [Math.min(min, max), Math.max(min, max)])
      if (a > i && a < j - 1 && (a !== max || max !== min)) add(a)
    if (j > i + 1) add(j - 1)
    i = j
  }
  return path
}
