import {
  type Result,
  type Spectrum,
  type ViewState,
  units,
  defaultView,
  spectrumId,
  validateSpectra,
  validFileName,
} from './spectra.ts'
import {
  locatePeak,
  normalizePeak,
  resolvePeak,
  validateDetection,
  peakCSV,
  peakKey,
  type Peak,
  type Detection,
} from './detection.ts'
import { changeView } from './session.ts'
import { readSpectra } from './readSpectra.ts'

type Params = Record<string, any>
type Context = {
  files: File[]
  signal: AbortSignal
  actor: 'agent' | 'human'
  run: (params: Params, files?: File[], signal?: AbortSignal) => Promise<any>
}
declare global {
  const SPS: {
    readonly appearance: Readonly<{ theme: string; fontSize: number }> | null
    attach: (api: {
      snapshot: () => object
      execute: (op: string, p: Params, c: Context) => Promise<unknown>
      saved: (path: string, version: number) => void
      appearanceChanged: () => void
    }) => void
    action: (op: string, p?: Params, files?: File[]) => Promise<{ summary: string }>
    changed: (summary: string, affects?: boolean) => void
    state: () => void
  }
}
type Raw = Spectrum & { meta: { source_sha256: string; format: string }; history: Params[] }
type Fit = {
  status: string
  issues: string[]
  peaks: Params[]
  rmse: number
  x: number[]
  y: number[]
  total: number[]
  residual: number[]
  components: number[][]
}
type Config = { steps?: Params[]; peaks?: Params; fit?: Params; bands?: Params[] }
type Analysis = {
  curve: Raw
  peaks: Params[]
  warnings: string[]
  baselines: Raw[]
  bands: Params[]
  fit?: Fit
  config: Config
  time: number
  engine: string
  revision: number
}
type Sample = { name: string; raw: Raw; analysis?: Analysis }
type Comparison = {
  ids: string[]
  options: Params
  comparisons: Params[]
  differences: Raw[]
  versions: number[]
}
type Doc = {
  samples: Sample[]
  selected: string[]
  view: ViewState
  notes: Record<string, string>
  comparison?: Comparison
  engine: string
}
export type ReportKind = 'fit' | 'bands' | 'compare' | 'process'
function empty(): Doc {
  return { samples: [], selected: [], notes: {}, view: defaultView(), engine: '' }
}
export let doc = empty()
let version = 0,
  dirty = false,
  name = '未命名工程',
  resultId = crypto.randomUUID()
export let display: Result = { spectra: [], names: [], warnings: [] }
export let detection: Detection | undefined
export let notice = '',
  errorText = '',
  jump = 0
export let reportKind: ReportKind | undefined
export const jobs = new Map<
  string,
  { id: string; ctrl: AbortController; pending: Promise<void>; config: Config }
>()
let refresh = () => {}
export function listen(callback: () => void) {
  refresh = callback
}
export function dismiss() {
  reportKind = undefined
  errorText = ''
  refresh()
}
export function showReport(k: ReportKind) {
  reportKind = k
  refresh()
}
export function summary() {
  return (
    doc.samples.length +
    ' 份光谱 · 已选 ' +
    doc.selected.join('、') +
    (detection ? ' · ' + detection.peaks.length + ' 个峰' : '') +
    (doc.view.selectedPeak ? ' · 定位 ' + doc.view.selectedPeak : '') +
    (jobs.size ? ' · 正在计算 ' + [...jobs.keys()].join('、') : '') +
    ' · 版本 ' +
    version
  )
}
function snapshot() {
  return { version, name, dirty, current: summary() + ' · ' + resultId }
}
export function spacing(id: string) {
  return Number(doc.samples.find((s) => s.raw.id === id)?.analysis?.config.peaks?.min_spacing ?? 0)
}
export function chosen() {
  return detection?.peaks.find((p) => peakKey(p) === doc.view.selectedPeak)
}
function fail(message: string, code = 'invalid_parameters'): never {
  throw Object.assign(Error(message), { code })
}
function ensure(check: unknown, message: string): asserts check {
  if (!check) fail(message)
}
function stale(): never {
  return fail('旧结果已失效，请按当前工程重新查询，从第一页开始。', 'stale')
}
function fields(p: Params, allowed: string) {
  const names = new Set(allowed.split(' '))
  for (const k of Object.keys(p)) if (!names.has(k)) fail('不支持的参数 ' + k)
}
function selected(ids?: string[], all = false) {
  const use = ids ?? (all ? doc.samples.map((s) => s.raw.id) : doc.selected)
  ensure(
    Array.isArray(use) && use.length > 0 && new Set(use).size === use.length,
    '请选择要处理的样品。',
  )
  return use.map((id) => doc.samples.find((s) => s.raw.id === id) ?? fail('工程中没有该样品。'))
}
const ok = (summary: string) => ({ ok: true, code: 'ok', summary, version, resultId })
function rebuild() {
  display = {
    spectra: doc.samples.map((s) => s.raw),
    names: doc.samples.map((s) => s.name),
    warnings: doc.samples.flatMap((s) => s.analysis?.warnings ?? []),
  }
  const rows = doc.samples.filter((s) => s.analysis?.config.peaks)
  if (!rows.length) detection = undefined
  else {
    const peaks: Peak[] = rows.flatMap(({ raw, analysis: a }) =>
      a!.peaks
        .filter((p) => p.selected)
        .map((p) => ({
          id: raw.id,
          index: p.index,
          x: p.position,
          height: p.height,
          prominence: p.prominence,
          widthCm1: p.width_cm1,
          snr: p.snr ?? null,
          detectionArea: p.detection_area,
          areaRegion: p.area_region,
        })),
    )
    const keys = new Set(peaks.map(peakKey))
    const notes = Object.fromEntries(Object.entries(doc.notes).filter(([k]) => keys.has(k)))
    const main = doc.selected[0] || rows[0].raw.id
    detection = {
      peaks,
      version: rows[0].analysis!.engine,
      time: Math.max(...rows.map((s) => s.analysis!.time)),
      minSpacing: spacing(main),
      times: Object.fromEntries(rows.map((s) => [s.raw.id, s.analysis!.time])),
      engines: Object.fromEntries(rows.map((s) => [s.raw.id, s.analysis!.engine])),
      spacing: Object.fromEntries(rows.map((s) => [s.raw.id, spacing(s.raw.id)])),
      warnings: display.warnings,
      ...(Object.keys(notes).length ? { notes } : {}),
    }
    validateDetection(detection, display.spectra)
  }
  doc.view = normalizePeak(doc.view, detection)
}
function updated(change = true, redraw = true, humanChange?: string) {
  version++
  resultId = crypto.randomUUID()
  if (change) dirty = true
  if (redraw) rebuild()
  // The SDK's changed() already includes the matching state snapshot.
  if (humanChange) SPS.changed(humanChange)
  else SPS.state()
  refresh()
}
function notify(c: Context, detail: string) {
  if (c.actor === 'human') SPS.changed(detail)
}
export function view(next: ViewState) {
  doc.view = normalizePeak(next, detection)
  SPS.state()
  refresh()
}
export function locate(peak: Peak) {
  jump++
  view(locatePeak(display, doc.view, peak))
}
export function setSelection(ids?: string[], actor: Context['actor'] = 'human') {
  const next = selected(ids).map((s) => s.raw.id)
  if (next.length === doc.selected.length && next.every((id, i) => id === doc.selected[i])) return
  doc.selected = next
  updated(false, true, actor === 'human' ? '样品选择已变为 ' + next.join('、') : undefined)
}
function asNumber(value: any, label: string) {
  ensure(typeof value === 'number' && Number.isFinite(value) && value >= 0, '请核对' + label)
  return value
}
function conditions(op: string, p: Params, s: Sample): Config {
  const previous = jobs.get(s.raw.id)?.config ?? s.analysis?.config ?? {}
  const cfg: Config = { ...previous }
  if (op === 'peaks' || op === 'compare') {
    if (op === 'peaks') fields(p, 'ids minSpacing prominence region')
    cfg.peaks = {
      ...previous.peaks,
      min_spacing: asNumber(p.minSpacing ?? previous.peaks?.min_spacing ?? 0, '最小峰距'),
    }
    if (p.prominence !== undefined) cfg.peaks.prominence = asNumber(p.prominence, '突出度')
    if (p.region !== undefined) cfg.peaks.region = p.region
  } else if (op === 'process') {
    fields(p, 'ids steps')
    ensure(
      Array.isArray(p.steps) &&
        p.steps.every((x: Params) =>
          ['absorbance', 'baseline', 'asls', 'smooth', 'normalize'].includes(x?.op),
        ),
      '处理步骤无效或会改变原始采样网格。',
    )
    cfg.steps = p.steps
    if (!cfg.peaks) cfg.peaks = { min_spacing: 0 }
  } else if (op === 'fit') {
    fields(p, 'ids config')
    ensure(
      Array.isArray(p.config?.range) && Array.isArray(p.config?.peaks),
      '请指定区间与拟合组分。',
    )
    cfg.fit = p.config
  } else if (op === 'bands') {
    fields(p, 'ids region reference')
    ensure(Array.isArray(p.region), '请指定积分区间。')
    cfg.bands = [{ region: p.region, reference: p.reference }]
    cfg.peaks ??= { min_spacing: 0 }
  }
  return cfg
}
function formatSummary(id: string, cfg: Config) {
  return (
    id +
    (cfg.peaks ? ' 最小峰距 ' + cfg.peaks.min_spacing + ' cm⁻¹' : '') +
    (cfg.fit ? ' · 分峰' : '')
  )
}
function sameConfig(cfg: Config, other?: Config) {
  return !!other && JSON.stringify(other) === JSON.stringify(cfg)
}
function analyze(s: Sample, cfg: Config, c: Context, force = false) {
  const id = s.raw.id,
    previous = jobs.get(id)
  if (previous && sameConfig(cfg, previous.config)) return previous.pending
  if (!force && !previous && sameConfig(cfg, s.analysis?.config)) return Promise.resolve()
  const ctrl = new AbortController()
  const task = { id, ctrl, pending: Promise.resolve(), config: cfg }
  jobs.set(id, task)
  previous?.ctrl.abort()
  task.pending = (async () => {
    try {
      const result = await c.run({ raw: s.raw, config: cfg }, [], ctrl.signal)
      c.signal.throwIfAborted()
      if (jobs.get(id) !== task || !doc.samples.includes(s)) stale()
      const value: Analysis = {
        ...result.sample,
        time: Date.now(),
        revision: (s.analysis?.revision || 0) + 1,
        engine: result.engine,
      }
      ensure(
        value.curve.x.length === s.raw.x.length && value.curve.x.every((x, i) => x === s.raw.x[i]),
        '分析坐标和原件不符。',
      )
      const old = s.analysis
      s.analysis = value
      try {
        rebuild()
      } catch (e) {
        s.analysis = old
        rebuild()
        throw e
      }
      if (doc.comparison?.ids.includes(id)) doc.comparison = undefined
      updated(true, false)
    } catch (e) {
      // A superseding GUI action owns the new sample. The in-flight comparison
      // waits for it, preserving all completed work on other samples.
      const replacement = jobs.get(id)
      if (replacement && replacement !== task && !c.signal.aborted) return replacement.pending
      throw e
    } finally {
      if (jobs.get(id) === task) jobs.delete(id)
      refresh()
      SPS.state()
    }
  })()
  return task.pending
}

let requestNumber = 0
async function compare(ids: string[], options: Params, c: Context) {
  const no = ++requestNumber
  const items = selected(ids)
  for (;;) {
    c.signal.throwIfAborted()
    if (no !== requestNumber) stale()
    const pending = items.map((s) => jobs.get(s.raw.id)?.pending).filter(Boolean)
    if (pending.length) {
      await Promise.all(pending)
      continue
    }
    const versions = items.map((s) => s.analysis!.revision)
    const result = await c.run({ samples: items, options })
    c.signal.throwIfAborted()
    if (no !== requestNumber || items.some((s) => !doc.samples.includes(s))) stale()
    if (items.some((s, i) => jobs.has(s.raw.id) || s.analysis?.revision !== versions[i])) continue
    doc.comparison = {
      ids,
      options,
      versions,
      comparisons: result.comparisons,
      differences: result.differences,
    }
    updated(true, false)
    return
  }
}
async function compute(op: string, p: Params, c: Context) {
  const samples = selected(p.ids)
  const ids = samples.map((s) => s.raw.id)
  const isCompare = op === 'compare'
  if (isCompare) {
    fields(p, 'ids reference tolerance comparable difference')
    ensure(ids.length > 1, '至少选择两条光谱进行比较。')
    ensure(ids.includes(p.reference ?? ids[0]), '请勾选参照样品。')
  }
  const plan = samples.map((s) => ({ s, cfg: conditions(op, p, s) }))
    .filter(({ s, cfg }) => op !== 'peaks' || jobs.has(s.raw.id) || !sameConfig(cfg, s.analysis?.config))
  if (!plan.length) {
    doc.view.peakTable = true
    refresh()
    return ok(ids.join('、') + ' · 寻峰条件未变，沿用已有结果')
  }
  const previous = doc.comparison
  const desc = plan.map(({ s, cfg }) => formatSummary(s.raw.id, cfg)).join('，')
  updated(false, false)
  notify(c, '已应用新的计算条件。' + desc + '。请等待本次计算结果。')
  // No protocol-level global queue. The independent task for each sample
  // can be superseded without touching its siblings.
  const operations = plan.map(({ s, cfg }) => analyze(s, cfg, c, !isCompare && op !== 'peaks'))
  refresh()
  const outcomes = await Promise.allSettled(operations)
  c.signal.throwIfAborted()
  const failed = outcomes.find((r) => r.status === 'rejected')
  if (failed) throw failed.reason
  if (isCompare) {
    const options = {
      reference: p.reference ?? ids[0],
      tolerance: p.tolerance ?? 5,
      comparable: p.comparable ?? false,
      difference: p.difference,
    }
    await compare(ids, options, c)
  } else if (
    previous &&
    plan.some(({ s }) => previous.ids.includes(s.raw.id)) &&
    (!doc.comparison || previous === doc.comparison)
  ) {
    await compare(previous.ids, previous.options, c)
  }
  c.signal.throwIfAborted()
  if (op === 'peaks') doc.view.peakTable = true
  if (op === 'fit' || op === 'bands' || op === 'process' || op === 'compare') reportKind = op
  const total = samples.reduce(
    (n, s) => n + (s.analysis?.peaks.filter((p) => p.selected).length || 0),
    0,
  )
  const qc = samples.flatMap((s) => s.analysis?.warnings ?? [])
  const summary =
    ids.join('、') +
    ' · ' +
    (op === 'compare'
      ? '已更新比较'
      : op === 'fit'
        ? '拟合完成'
        : op === 'bands'
          ? '积分完成'
          : op === 'process'
            ? '处理完成'
            : '检出 ' + total + ' 个峰') +
    (qc.length ? ' · ' + qc.length + ' 条质控提示' : '')
  refresh()
  notify(c, summary + '。最新结果 ' + resultId)
  return ok(summary)
}
function validColumn(values: unknown, size?: number) {
  return (
    Array.isArray(values) &&
    values.length > 0 &&
    (size === undefined || values.length === size) &&
    values.every(Number.isFinite)
  )
}
function validLabels(values: unknown) {
  return Array.isArray(values) && values.every((s) => typeof s === 'string')
}
function checkAnalysis(a: Analysis, raw: Raw) {
  ensure(
    a.curve.id === raw.id &&
      Array.isArray(a.peaks) &&
      Array.isArray(a.bands) &&
      validLabels(a.warnings) &&
      a.curve.x.length === raw.x.length &&
      validColumn(a.curve.y, raw.x.length) &&
      a.curve.x.every((x, i) => x === raw.x[i]) &&
      Object.hasOwn(units, a.curve.unit) &&
      a.config &&
      typeof a.config === 'object' &&
      !Array.isArray(a.config) &&
      Number.isSafeInteger(a.revision) &&
      a.revision > 0 &&
      typeof a.engine === 'string' &&
      Number.isFinite(new Date(a.time).getTime()),
    '处理结果与样品不匹配。',
  )
  if (a.config.peaks) asNumber(a.config.peaks.min_spacing, '最小峰距')
  ensure(
    a.bands.every((item) => Number.isFinite(item?.height) && Number.isFinite(item?.area)),
    '积分结果不完整。',
  )
  if (a.fit) {
    const f = a.fit
    ensure(
      validColumn(f.x) &&
        validLabels(f.issues) &&
        Number.isFinite(f.rmse) &&
        Array.isArray(f.peaks) &&
        f.peaks.every(
          (p) =>
            typeof p?.id === 'string' &&
            [p.center, p.height, p.fwhm, p.area_window].every(Number.isFinite),
        ) &&
        Array.isArray(f.components) &&
        [f.y, f.total, f.residual, ...f.components].every((ys) => validColumn(ys, f.x.length)),
      '拟合数据不完整。',
    )
  }
}
function checkDoc(value: Doc) {
  ensure(
    value &&
      typeof value.engine === 'string' &&
      Array.isArray(value.samples) &&
      value.samples.length &&
      Array.isArray(value.selected) &&
      value.view &&
      Array.isArray(value.view.hidden) &&
      typeof value.view.stack === 'boolean' &&
      value.notes &&
      typeof value.notes === 'object',
    '工程结构无效。',
  )
  const unit = value.samples[0].raw.unit
  ensure(Object.hasOwn(units, unit), '未知的原件单位。')
  validateSpectra(
    value.samples.map((s) => s.raw),
    value.samples.length,
    unit,
  )
  const all = new Set(value.samples.map((s) => s.raw.id))
  ensure(
    value.selected.length > 0 &&
      value.selected.every((id) => all.has(id)) &&
      value.view.hidden.every((id) => all.has(id)) &&
      new Set(value.view.hidden).size < all.size,
    '样品选区无效。',
  )
  const { pinned, range } = value.view
  ensure(
    (pinned === null || Number.isFinite(pinned)) &&
      (!range || (range.length === 2 && range.every(Number.isFinite) && range[0] < range[1])) &&
      !('styles' in value.view),
    '视图参数无效。',
  )
  ensure(
    !Array.isArray(value.notes) &&
      Object.entries(value.notes).every(([key, note]) => {
        const [id, index] = key.split(':')
        const owner = value.samples.find((s) => s.raw.id === id)
        return (
          typeof note === 'string' &&
          note.length <= 500 &&
          !!owner &&
          /^[A-Z]+:\d+$/.test(key) &&
          Number(index) < owner.raw.x.length
        )
      }),
    '备注无效。',
  )
  for (const s of value.samples) {
    ensure(
      typeof s.name === 'string' && /^[\da-f]{64}$/i.test(s.raw.meta?.source_sha256),
      '缺少原件来源。',
    )
    if (s.analysis) checkAnalysis(s.analysis, s.raw)
  }
  if (value.comparison) {
    const cmp = value.comparison
    ensure(
      Array.isArray(cmp.ids) &&
        cmp.ids.length >= 2 &&
        Array.isArray(cmp.versions) &&
        cmp.ids.length === cmp.versions.length &&
        cmp.options &&
        cmp.ids.includes(cmp.options.reference) &&
        Number.isFinite(cmp.options.tolerance) &&
        Array.isArray(cmp.comparisons) &&
        cmp.comparisons.every(
          (r) =>
            cmp.ids.includes(r?.target) &&
            cmp.ids.includes(r.reference) &&
            typeof r.status === 'string' &&
            [r.target_position, r.reference_position, r.delta_position].every(
              (x) => x == null || Number.isFinite(x),
            ),
        ) &&
        Array.isArray(cmp.differences) &&
        cmp.differences.every(
          (d) => typeof d?.id === 'string' && validColumn(d.x) && validColumn(d.y, d.x.length),
        ) &&
        cmp.ids.every(
          (id, i) =>
            Number.isSafeInteger(cmp.versions[i]) &&
            value.samples.find((s) => s.raw.id === id)?.analysis?.revision === cmp.versions[i],
        ),
      '比较结果版本不匹配。',
    )
  }
}
function replace(value: Doc, path: string, saved: boolean) {
  checkDoc(value)
  const old = doc
  doc = value
  try {
    rebuild()
  } catch (e) {
    doc = old
    rebuild()
    throw e
  }
  name = path
  dirty = !saved
  reportKind = undefined
  requestNumber++
  updated(false, false)
}
async function load(op: string, p: Params, c: Context) {
  const files = c.files
  if (op === 'open') {
    fields(p, '')
    ensure(files.length === 1, '请选择一个已保存的工程。')
    const file = JSON.parse(await files[0].text())
    c.signal.throwIfAborted()
    ensure(file.format === 'ghostftir' && file.schema === 1, '不支持该工程版本。')
    replace(file.document, files[0].name, true)
    notify(c, '打开另一份工程，旧结果已关闭。')
    return ok('已重新打开工程 · ' + summary())
  }
  fields(p, 'kind mode read')
  ensure(p.mode === undefined || ['overlay', 'stack'].includes(p.mode), '请指定叠加或错位显示。')
  ensure(
    files.length > 0 && files.every((f) => f.size && f.size <= 20e6 && validFileName(f.name)),
    '请提供插件支持的光谱原件，每份至多 20 MB。',
  )
  ensure(Object.hasOwn(units, p.kind), '请先确认输入光谱的纵轴单位。')
  const append = op === 'append' && doc.samples.length
  if (append) ensure(p.kind === doc.samples[0].raw.unit, '同一份工程请选择相同的强度单位。')
  const start = doc
  const answer = await c.run({ kind: p.kind, read: p.read }, files)
  c.signal.throwIfAborted()
  if (start !== doc) stale()
  const next = append ? { ...doc } : empty()
  const parsed: Sample[] = answer.rows.map((r: Params, i: number) => ({
    name: files[r.file].name + (r.parts > 1 ? ' · ' + r.part : ''),
    raw: { ...r.raw, id: spectrumId(next.samples.length + i) },
  }))
  next.samples = [...next.samples, ...parsed]
  next.selected = next.samples.map((s) => s.raw.id)
  if (!append) next.view.stack = p.mode !== 'overlay'
  next.engine = answer.engine
  replace(next, append ? name : '未命名工程', false)
  notify(c, '工程中已导入 ' + parsed.length + ' 份光谱。')
  return ok('已导入 ' + parsed.length + ' 份光谱 · ' + next.samples.length + ' 份在当前工程')
}
function page(p: Params) {
  fields(p, 'ids section offset limit from to resultId')
  const { section = 'summary', offset = 0, limit = 64 } = p
  ensure(
    Number.isInteger(offset) && offset >= 0 && Number.isInteger(limit) && limit > 0 && limit <= 128,
    '请检查分页参数。',
  )
  if ((offset > 0 && !p.resultId) || (p.resultId && p.resultId !== resultId)) stale()
  const items = selected(p.ids, true)
  if (items.some((s) => jobs.has(s.raw.id))) fail('所选样品正在重算，请稍后读取。', 'busy')
  const versions = items.map((s) => ({
    id: s.raw.id,
    revision: s.analysis?.revision ?? 0,
    minSpacing: s.analysis?.config.peaks?.min_spacing,
  }))
  let data: Params
  if (['points', 'processed', 'summary', 'peaks'].includes(section)) {
    if (section === 'processed')
      ensure(
        items.every((s) => s.analysis),
        '请先处理所选样品。',
      )
    const result =
      section === 'processed'
        ? { ...display, spectra: doc.samples.map((s) => s.analysis?.curve || s.raw) }
        : display
    const read = readSpectra(
      { result, detection, view: doc.view },
      { ...p, offset, limit, section: section === 'processed' ? 'points' : section },
    )
    if (!read.data) fail('该工程中没有所需结果。', read.code)
    if (read.data.analysis) {
      read.data.analysis.warnings = [...new Set(items.flatMap((s) => s.analysis?.warnings ?? []))]
      const common = versions[0].minSpacing
      read.data.analysis.minSpacing =
        common !== undefined && versions.every(v => v.minSpacing === common) ? common : null
    }
    const columns =
      section === 'summary'
        ? ['id', 'unit', 'origin', 'points', 'low', 'high', 'min', 'minX', 'max', 'maxX', 'peaks']
        : [
            'id',
            'unit',
            'index',
            'cm-1',
            'y',
            ...(section === 'peaks'
              ? ['height', 'prominence', 'widthCm1', 'snr', 'area', 'low', 'high']
              : []),
          ]
    data = { ...read.data, section, columns, versions }
  } else {
    let rows: unknown[] = []
    if (section === 'parameters')
      rows = items.map((s) => ({
        id: s.raw.id,
        config: s.analysis?.config,
        warnings: s.analysis?.warnings,
      }))
    else if (section === 'notes')
      rows = Object.entries(doc.notes).filter(([key]) =>
        items.some((s) => key.startsWith(s.raw.id + ':')),
      )
    else if (section === 'fit')
      rows = items.flatMap((s) => {
        const f = s.analysis?.fit
        return f
          ? [{ id: s.raw.id, status: f.status, issues: f.issues, rmse: f.rmse, peaks: f.peaks }]
          : []
      })
    else if (section === 'bands')
      rows = items.flatMap((s) => (s.analysis?.bands || []).map((b) => ({ id: s.raw.id, ...b })))
    else if (section === 'comparisons' || section === 'difference') {
      ensure(doc.comparison, '请先比较所选样品。')
      const ids = new Set(items.map((s) => s.raw.id))
      if (section === 'comparisons')
        rows = doc.comparison.comparisons.filter((r) => ids.has(r.target) && ids.has(r.reference))
      else rows = doc.comparison.differences.flatMap((d) => d.x.map((x, i) => [d.id, x, d.y[i]]))
    } else fail('没有该明细类型。')
    ensure(offset <= rows.length, '分页起点超出范围。')
    let slice = rows.slice(offset, offset + limit)
    while (slice.length > 1 && JSON.stringify(slice).length > 9000) slice = slice.slice(0, -1)
    data = {
      section,
      versions,
      rows: slice,
      offset,
      total: rows.length,
      nextOffset: offset + slice.length < rows.length ? offset + slice.length : null,
    }
  }
  return { ...ok('已读取 ' + data.rows.length + ' 行 · ' + section), data }
}

async function output(op: string, p: Params, c: Context) {
  if (jobs.size) fail('请先等待样品计算完成，或停止该计算。', 'busy')
  if (op === 'save') {
    fields(p, '')
    const file = { format: 'ghostftir', schema: 1, document: doc }
    return {
      ...ok('工程已准备好'),
      name: name.endsWith('.gftir.json') ? name : name + '.gftir.json',
      output: new Blob([JSON.stringify(file)], { type: 'application/json' }),
    }
  }
  const original = resultId
  const samples = selected(p.ids, true)
  const { format = 'csv', table = 'peaks', view = 'raw', region } = p
  fields(p, 'format table ids view region')
  ensure(['csv', 'xlsx', 'png'].includes(format), '请使用 CSV、XLSX 或 PNG。')
  ensure(
    format === 'png' ? p.table === undefined : p.view === undefined && p.region === undefined,
    '请核对图像与表格的导出参数。',
  )
  ensure(table !== 'annotated' || format === 'csv', '带备注的峰表使用 CSV 格式。')
  if (table === 'comparisons' || table === 'difference' || view === 'difference') {
    ensure(doc.comparison, '请先比较样品。')
    ensure(
      doc.comparison.ids.every((id) => samples.some((s) => s.raw.id === id)),
      '请选择比较涉及的全部样品后再导出。',
    )
  }
  const filename = 'GhostFTIR-' + (format === 'png' ? view : table) + '.' + format
  if (table === 'annotated' && format === 'csv') {
    ensure(detection, '请先寻峰。')
    const peaks = detection.peaks.filter((item) => samples.some((s) => s.raw.id === item.id))
    ensure(peaks.length, '所选样品没有自动峰。')
    return {
      ...ok('峰表已准备好'),
      name: filename,
      output: new Blob([peakCSV({ ...detection, peaks }, display.spectra)], { type: 'text/csv' }),
    }
  }
  const result = await c.run({
    samples,
    format,
    table,
    view,
    region,
    comparisons: doc.comparison?.comparisons,
    differences: doc.comparison?.differences,
  })
  if (original !== resultId) stale()
  const data = Uint8Array.from(atob(result.content), (v) => v.charCodeAt(0))
  return { ...ok('导出已准备好'), name: filename, output: new Blob([data]) }
}
export async function execute(op: string, p: Params, c: Context) {
  c.signal.throwIfAborted()
  errorText = ''
  if (['import', 'append', 'open'].includes(op)) return load(op, p, c)
  ensure(doc.samples.length, '请先导入红外光谱或打开工程。')
  if (op === 'read') return page(p)
  if (op === 'save' || op === 'export') return output(op, p, c)
  if (op === 'select') {
    fields(p, 'ids')
    setSelection(p.ids, c.actor)
    return ok(summary())
  }
  if (op === 'note') {
    fields(p, 'text peak resultId')
    if (p.resultId && p.resultId !== resultId) stale()
    const item = p.peak && detection ? resolvePeak(detection, p.peak) : chosen()
    ensure(
      item && typeof p.text === 'string' && p.text.length <= 500,
      '请选中一个峰并检查备注长度。',
    )
    const key = peakKey(item)
    const note = p.text.trim()
    if (note) doc.notes[key] = note
    else delete doc.notes[key]
    updated()
    notify(c, '样品 ' + item.id + ' 的峰备注已更新。')
    return ok('已更新 ' + item.id + ' 的峰备注')
  }
  if (op === 'view') {
    fields(p, 'ids mode visibility zoom from to peakTable peak resultId')
    if (p.resultId && p.resultId !== resultId) stale()
    ensure(
      (!p.mode || ['stack', 'overlay'].includes(p.mode)) &&
        (!p.visibility || ['only', 'show', 'hide', 'show_all'].includes(p.visibility)) &&
        (!p.zoom || ['in', 'out', 'reset', 'interval'].includes(p.zoom)) &&
        (!p.peakTable || ['open', 'close'].includes(p.peakTable)),
      '显示参数无效。',
    )
    const next = changeView(display, doc.view, p)
    ensure(next, '请选择有效范围，至少显示一份样品。')
    if (p.peakTable) {
      ensure(detection, '请先寻峰。')
      next.peakTable = p.peakTable === 'open'
    }
    if (p.peak) {
      const item = detection && resolvePeak(detection, p.peak)
      ensure(item, '未能唯一确定目标峰。')
      jump++
      view(locatePeak(display, next, item))
    } else view(next)
    return ok('视图已更新')
  }
  if (['peaks', 'compare', 'process', 'fit', 'bands'].includes(op)) return compute(op, p, c)
  fail('不支持的操作。')
}
export function attach() {
  SPS.attach({
    snapshot,
    appearanceChanged: () => refresh(),
    saved: (path, v) => {
      if (version === v) {
        name = path.split('/').pop()!
        dirty = false
      }
      notice = '已保存 ' + path
      refresh()
    },
    execute: async (op, p, c) => {
      try {
        const result = await execute(op, p, c)
        if (c.actor === 'agent') notice = result.summary
        return result
      } catch (e) {
        if (!c.signal.aborted) errorText = e instanceof Error ? e.message : '操作未完成。'
        throw e
      } finally {
        refresh()
      }
    },
  })
}
export async function act(op: string, p: Params = {}, files: File[] = []) {
  errorText = ''
  try {
    notice = (await SPS.action(op, p, files)).summary
    refresh()
    return true
  } catch (e: any) {
    if (e.code === 'cancelled') notice = '操作已取消。'
    else errorText = e.message
    refresh()
    return false
  }
}
