import { useEffect, useState, useRef } from 'react'
import { createRoot } from 'react-dom/client'
import {
  FilePlus,
  FolderOpen,
  FloppyDisk,
  Export,
  Plus,
  X,
  ChartLine,
  SlidersHorizontal,
  WarningCircle,
} from '@phosphor-icons/react'
import './style.css'
import { Chart } from './Chart'
import { DetectedPeaks } from './DetectedPeaks'
import { Dialog } from './Panels'
import { units, accepted, spectrumColor, type Kind } from './spectra'
import * as P from './project'
import './ui.css'

type Panel = 'import' | 'append' | 'export' | 'analysis' | 'details' | null
const label = {
  fit: '分峰拟合',
  process: '光谱处理',
  bands: '区间积分',
  compare: '样品比较',
  peaks: '自动寻峰',
}
const fmt = (n?: number) => (n == null ? '—' : String(+n.toPrecision(6)))
function Import({
  append,
  initial,
  close,
}: {
  append: boolean
  initial: File[]
  close: () => void
}) {
  const [files, set] = useState(initial)
  const [kind, choose] = useState<Kind | ''>(append ? P.doc.samples[0]?.raw.unit || '' : '')
  const [read, change] = useState('')
  const [problem, message] = useState('')
  const load = () => {
    try {
      const params = { kind, ...(read.trim() ? { read: JSON.parse(read) } : {}) }
      close()
      void P.act(append ? 'append' : 'import', params, files)
    } catch {
      message('读取条件应当是 JSON 对象。')
    }
  }
  return (
    <Dialog title={append ? '添加光谱' : '导入光谱'} close={close}>
      <p>选择需要处理的完整原件，按文件顺序编号。可同时读取多份同单位文件。</p>
      <label className="picker">
        光谱文件
        <input
          type="file"
          aria-label="光谱文件"
          multiple
          accept={accepted}
          onChange={(e) => set([...(e.target.files || [])])}
        />
      </label>
      <div className="file-list">
        {files.map((file, i) => (
          <div key={i}>
            {i + 1}　{file.name}
          </div>
        ))}
      </div>
      <label>
        纵轴单位
        <select
          aria-label="纵轴单位"
          value={kind}
          disabled={append}
          onChange={(e) => choose(e.target.value as Kind)}
        >
          <option value="">根据原件选择…</option>
          {Object.entries(units).map(([id, text]) => (
            <option key={id} value={id}>
              {text}
            </option>
          ))}
        </select>
      </label>
      <details>
        <summary>更多读取条件</summary>
        <p>
          可指定工作表、列或数据块。例如 <code>{'{"block":1}'}</code>。仅在允许读取整份文件时使用。
        </p>
        <textarea aria-label="读取条件" value={read} onChange={(e) => change(e.target.value)} />
      </details>
      <p>支持 CSV、TXT、XLS、XLSX、JCAMP-DX 和部分 SPA、SPC、OPUS 成品谱。每份至多 20 MB。</p>
      {problem && <p role="alert">{problem}</p>}
      <div className="end">
        <button className="primary" disabled={!files.length || !kind} onClick={load}>
          导入并绘图
        </button>
      </div>
    </Dialog>
  )
}

const tableNames = {
  annotated: '带备注的峰表',
  peaks: '入选峰',
  raw: '原谱采样点',
  curves: '处理后曲线',
  bands: '区间积分',
  fit: '拟合参数',
  areas: '组分面积',
  components: '组分曲线',
  comparisons: '比较结果',
  difference: '差谱',
  qc: '质控提示',
}
const viewNames = {
  raw: '原始曲线',
  spectrum: '处理后曲线',
  stack: '错位叠图',
  peaks: '峰位置',
  fit: '拟合与残差',
  difference: '差谱',
}
function ExportPanel({ close }: { close: () => void }) {
  const [format, choose] = useState('csv')
  const [item, select] = useState(P.detection ? 'peaks' : 'raw')
  const type = format === 'png' ? 'view' : 'table'
  return (
    <Dialog title="导出文件" close={close}>
      <p>导出勾选的样品 {P.doc.selected.join('、')}。示意图用于核对分析结果。工程请另行保存。</p>
      <label>
        文件格式
        <select
          aria-label="文件格式"
          value={format}
          onChange={(e) => {
            choose(e.target.value)
            select('raw')
          }}
        >
          <option value="csv">CSV</option>
          <option value="xlsx">XLSX</option>
          <option value="png">PNG</option>
        </select>
      </label>
      <label>
        内容
        <select aria-label="导出内容" value={item} onChange={(e) => select(e.target.value)}>
          {Object.entries(format === 'png' ? viewNames : tableNames).map(([value, name]) =>
            value === 'annotated' && format !== 'csv' ? null : (
              <option key={value} value={value}>
                {name}
              </option>
            ),
          )}
        </select>
      </label>
      <div className="end">
        <button
          className="primary"
          onClick={() => {
            close()
            void P.act('export', {
              format,
              [type]: item,
              ids: P.doc.selected,
              ...(format === 'png' && P.doc.view.range ? { region: P.doc.view.range } : {}),
            })
          }}
        >
          选择保存位置
        </button>
      </div>
    </Dialog>
  )
}
type Component = { center: string; fwhm: string; height: string; shape: string }
const component = (): Component => ({ center: '', height: '', fwhm: '', shape: 'gaussian' })
function parseAdvanced(text: string): Record<string, unknown> | undefined {
  if (!text.trim()) return
  try {
    const value = JSON.parse(text)
    if (value && typeof value === 'object' && !Array.isArray(value)) return value
  } catch {
    // Incomplete JSON is editable, but never falls through to ordinary form values.
  }
}

// Omission is meaningful: the project retains each sample's own conditions.
function usePeakSpacing(ids: string[], advanced?: Record<string, unknown>) {
  const [pending, setPending] = useState<{ doc: typeof P.doc; source: string; value: string }>()
  const values = ids.map(id => P.jobs.get(id)?.config.peaks?.min_spacing ?? P.spacing(id))
  const mixed = values.some(n => n !== values[0])
  const source = JSON.stringify([ids, values])
  // 工程或目标变化时，本次渲染就不能再显示或提交旧草稿。切回原选择也不恢复旧值。
  const draft = pending?.doc === P.doc && pending.source === source ? pending.value : undefined
  if (pending && draft === undefined) setPending(undefined)
  const edit = (value?: string) => setPending(value === undefined ? undefined : { doc: P.doc, source, value })
  const override = advanced ? (advanced.minSpacing ?? draft) : draft
  const value = override === undefined ? (mixed ? '' : String(values[0] ?? 0)) : String(override)
  const valid = (value === '' && mixed) || (value !== '' && Number.isFinite(+value) && +value >= 0)
  const explicit = override !== undefined && value !== ''
  const hint = ids.length < 2 ? '' : explicit
    ? '统一应用到 ' + ids.join('、')
    : mixed ? '留空保留各自峰距' : ''
  return {
    value, valid, hint, edit, placeholder: mixed ? '多个值' : undefined,
    params: { ids, ...(explicit ? { minSpacing: +value } : {}) },
  }
}

function Analysis({ initial, close }: { initial: keyof typeof label; close: () => void }) {
  const [op, set] = useState(initial)
  const [low, start] = useState(''),
    [high, end] = useState('')
  const [rows, change] = useState<Component[]>([component()])
  const [ref, setRef] = useState(P.doc.selected[0])
  const [tolerance, adjust] = useState('5')
  const [diff, difference] = useState(false)
  const [strength, comparable] = useState(false)
  const [process, steps] = useState('baseline')
  const [json, edit] = useState('')
  const [problem, warn] = useState('')
  const advanced = parseAdvanced(json)
  const usingJSON = !!json.trim()
  const ids = advanced?.ids
  const validIds = Array.isArray(ids) && ids.length > 0 && new Set(ids).size === ids.length && ids.every(id =>
    typeof id === 'string' && P.doc.samples.some(s => s.raw.id === id))
  const targets = validIds ? ids : P.doc.selected
  const spacing = usePeakSpacing(targets, advanced)
  const badJSON = usingJSON && (!advanced || (ids !== undefined && !validIds) ||
    (op === 'peaks' && advanced.minSpacing !== undefined &&
      (typeof advanced.minSpacing !== 'number' || !spacing.valid)))
  function changeSpacing(value: string) {
    spacing.edit(value)
    if (advanced) {
      const next = { ...advanced }
      if (value) next.minSpacing = Number(value)
      else delete next.minSpacing
      edit(JSON.stringify(next, null, 2))
    }
  }
  function apply() {
    try {
      const region = [Number(low), Number(high)]
      let params: Record<string, unknown>
      if (badJSON || (op === 'peaks' && !spacing.valid)) return
      if (advanced) params = advanced
      else if (op === 'process') {
        const ops =
          process === 'smooth'
            ? [{ op: 'absorbance' }, { op: 'smooth' }, { op: 'baseline' }]
            : process === 'raw'
              ? []
              : [{ op: 'absorbance' }, { op: process }]
        params = { steps: ops }
      } else if (op === 'compare') {
        params = {
          reference: ref,
          tolerance: Number(tolerance),
          comparable: strength,
          ...(diff ? { difference: {} } : {}),
        }
      } else if (op === 'peaks') params = spacing.params
      else {
        if (!low || !high || region[0] === region[1]) throw Error('请指定不同的区间端点。')
        if (op === 'bands') params = { region }
        else {
          if (rows.some((r) => !r.center || !r.fwhm || !r.height))
            throw Error('请为每个组分填写初值。')
          params = {
            config: {
              range: region,
              peaks: rows.map(({ shape, center, fwhm, height }) => ({
                shape,
                center: +center,
                fwhm: +fwhm,
                height: +height,
              })),
            },
          }
        }
      }
      close()
      void P.act(op, { ids: targets, ...params })
    } catch (e) {
      warn(e instanceof SyntaxError ? '请检查 JSON 参数。' : String(e))
    }
  }
  return (
    <Dialog title="分析参数" close={close}>
      <p>应用到 {targets.join('、')}。调整寻峰条件后，仅重算受影响的样品。</p>
      <label>
        操作
        <select
          aria-label="分析操作"
          value={op}
          onChange={(e) => {
            set(e.target.value as typeof op)
            edit('')
            warn('')
            spacing.edit(undefined)
          }}
        >
          {Object.entries(label).map(([id, n]) => (
            <option key={id} value={id}>
              {n}
            </option>
          ))}
        </select>
      </label>
      <fieldset className="ordinary" disabled={usingJSON && (op !== 'peaks' || badJSON)}>
      {op === 'process' && (
        <label>
          处理步骤
          <select aria-label="处理步骤" value={process} onChange={(e) => steps(e.target.value)}>
            <option value="baseline">吸光度换算 + 自动基线校正</option>
            <option value="asls">吸光度换算 + AsLS</option>
            <option value="smooth">吸光度换算 + 平滑 + 自动基线校正</option>
            <option value="raw">使用原始读数</option>
          </select>
        </label>
      )}
      {op === 'peaks' && (
        <label>
          最小峰距 cm⁻¹
          <input
            aria-label="参数峰距"
            min="0"
            type="number"
            value={spacing.value}
            placeholder={spacing.placeholder}
            step="any"
            onChange={(e) => changeSpacing(e.target.value)}
          />
        </label>
      )}
      {op === 'peaks' && spacing.hint && <p>{spacing.hint}</p>}
      {op === 'compare' && (
        <>
          <label>
            参照样品
            <select aria-label="参照样品" value={ref} onChange={(e) => setRef(e.target.value)}>
              {P.doc.selected.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </label>
          <label>
            匹配容差 cm⁻¹
            <input
              type="number"
              value={tolerance}
              min="0"
              onChange={(e) => adjust(e.target.value)}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={strength}
              onChange={(e) => comparable(e.target.checked)}
            />
            我已确认采集和处理条件可比
          </label>
          <label>
            <input type="checkbox" checked={diff} onChange={(e) => difference(e.target.checked)} />
            同时计算差谱（目标减参照）
          </label>
        </>
      )}
      {(op === 'bands' || op === 'fit') && (
        <div className="bar">
          <label>
            区间 cm⁻¹
            <input
              aria-label="区间起点"
              type="number"
              value={low}
              onChange={(e) => start(e.target.value)}
            />
          </label>
          <label>
            至
            <input
              aria-label="区间终点"
              type="number"
              value={high}
              onChange={(e) => end(e.target.value)}
            />
          </label>
        </div>
      )}
      {op === 'fit' && (
        <>
          <p>组分初值由研究者给定。请核对基线、中心、半高全宽和峰高。</p>
          {rows.map((r, i) => (
            <div key={i} className="fit-input">
              <select
                aria-label={'组分形状 ' + (i + 1)}
                value={r.shape}
                onChange={(e) =>
                  change(rows.map((v, j) => (i === j ? { ...r, shape: e.target.value } : v)))
                }
              >
                <option value="gaussian">高斯</option>
                <option value="lorentzian">洛伦兹</option>
              </select>
              {(['center', 'fwhm', 'height'] as const).map((k, j) => (
                <input
                  key={k}
                  aria-label={['中心', '半高全宽', '峰高'][j] + ' ' + (i + 1)}
                  placeholder={['中心', '半高全宽', '峰高'][j]}
                  type="number"
                  value={r[k]}
                  onChange={(e) =>
                    change(rows.map((v, z) => (i === z ? { ...r, [k]: e.target.value } : v)))
                  }
                />
              ))}
              <button
                disabled={rows.length <= 1}
                onClick={() => change(rows.filter((_, z) => z !== i))}
              >
                <X />
              </button>
            </div>
          ))}
          <button className="text" onClick={() => change([...rows, component()])}>
            <Plus />
            添加组分
          </button>
        </>
      )}
      </fieldset>
      <details>
        <summary>高级参数{usingJSON && (badJSON ? ' · 请检查 JSON' : ' · JSON 已启用')}</summary>
        <p>{op === 'peaks' ? '峰距和 JSON 双向同步，省略 minSpacing 时沿用各样品的条件。' :
          '填写完整操作参数 JSON 后，普通控件停用。清空 JSON 恢复普通控件。'}</p>
        <textarea value={json} aria-label="高级参数" onChange={(e) => {
          edit(e.target.value)
          spacing.edit(undefined)
          warn('')
        }} />
      </details>
      {usingJSON && <button className="text" onClick={() => {
        edit('')
        spacing.edit(undefined)
      }}>清空 JSON，使用普通参数</button>}
      {badJSON && <p role="alert">请检查 JSON 对象、样品编号和峰距。</p>}
      {problem && <p role="alert">{problem}</p>}
      <div className="end">
        <button className="primary" onClick={apply} disabled={badJSON || (op === 'peaks' && !spacing.valid)}>
          应用并计算
        </button>
      </div>
    </Dialog>
  )
}

function Trace({ x, lines }: { x: number[]; lines: number[][] }) {
  let hi = -Infinity,
    lo = Infinity
  for (const line of lines)
    for (const y of line) {
      hi = Math.max(y, hi)
      lo = Math.min(y, lo)
    }
  const a = x[0],
    b = x[x.length - 1]
  const first = Math.max(1, Math.ceil(x.length / 5000))
  return (
    <figure className="mini">
    <svg viewBox="0 0 600 142" aria-label="分析曲线">
      {[0, 1, 2].map((i) => (
        <line key={i} x1={18} x2={582} y1={14 + i * 58} y2={14 + i * 58} stroke="var(--line)" />
      ))}
      {lines.map((line, i) => (
        <polyline
          key={i}
          fill="none"
          stroke={i ? spectrumColor(i + 1) : 'var(--green)'}
          strokeWidth="1.6"
          points={line
            .flatMap((y, j) =>
              j % first === 0 || j === line.length - 1
                ? [
                    18 +
                      (564 * (b - x[j])) / (b - a || 1) +
                      ',' +
                      (130 - (116 * (y - lo)) / (hi - lo || 1)),
                  ]
                : [],
            )
            .join(' ')}
        />
      ))}
    </svg>
    <figcaption><span>{fmt(b)}</span><span>{fmt(a)} cm⁻¹</span></figcaption>
    </figure>
  )
}
function Report({ kind, close }: { kind: P.ReportKind | 'details'; close: () => void }) {
  const cmp = P.doc.comparison
  return (
    <Dialog title={kind === 'details' ? '工程详情' : label[kind]} close={close}>
      <div className="report">
        {kind === 'details' && (
          <p>
            GhostFTIR {P.doc.engine} · {P.summary()}
          </p>
        )}
        {P.doc.samples.map(({ raw: s, analysis: a, name }) => (
          <section key={s.id}>
            {kind === 'details' && (
              <>
                <b>
                  {s.id}　{name}
                </b>
                <p>
                  {units[s.unit]} · {s.x.length} 个采样点 · {fmt(s.x[0])} – {fmt(s.x.at(-1))} cm⁻¹
                </p>
                <small>SHA-256　{s.meta.source_sha256}</small>
                {a && (
                  <>
                    <p>
                      分析版本 {a.revision} · {a.engine} · {new Date(a.time).toLocaleString()}
                    </p>
                    <pre>{JSON.stringify(a.config, null, 2)}</pre>
                    {a.warnings.length > 0 && <p className="caution">{a.warnings.join('、')}</p>}
                  </>
                )}
              </>
            )}
            {kind === 'process' && a && (
              <>
                <b>
                  {s.id}　{name}
                </b>
                <Trace x={a.curve.x} lines={[a.curve.y]} />
                <p>处理后曲线 · {a.curve.unit}</p>
              </>
            )}
            {kind === 'bands' &&
              a?.bands?.map((row, i) => (
                <div key={i}>
                  <b>
                    {s.id}　{name}
                  </b>
                  <p>
                    峰高 {fmt(row.height)}　区间面积 {fmt(row.area)}
                  </p>
                  <details>
                    <summary>测量条件与提示</summary>
                    <pre>{JSON.stringify(row, null, 2)}</pre>
                  </details>
                </div>
              ))}
            {kind === 'fit' && a?.fit && (
              <>
                <b>
                  {s.id}　{name}
                </b>
                <p>测量曲线与拟合曲线 · RMSE {fmt(a.fit.rmse)}</p>
                <Trace x={a.fit.x} lines={[a.fit.y, a.fit.total, ...a.fit.components]} />
                {a.fit.issues.length > 0 && (
                  <p className="caution">需复核　{a.fit.issues.join('、')}</p>
                )}
                <table aria-label="拟合组分">
                  <thead>
                    <tr>
                      <th>组分</th>
                      <th>中心</th>
                      <th>半高全宽</th>
                      <th>峰高</th>
                      <th>区间面积</th>
                    </tr>
                  </thead>
                  <tbody>
                    {a.fit.peaks.map((p) => (
                      <tr key={p.id}>
                        <td>{p.id}</td>
                        <td>{fmt(p.center)}</td>
                        <td>{fmt(p.fwhm)}</td>
                        <td>{fmt(p.height)}</td>
                        <td>{fmt(p.area_window)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <details>
                  <summary>残差</summary>
                  <Trace x={a.fit.x} lines={[a.fit.residual]} />
                </details>
              </>
            )}
          </section>
        ))}
        {kind === 'compare' && cmp && (
          <>
            <p>
              参照 {cmp.options.reference} · 匹配容差 {cmp.options.tolerance} cm⁻¹ ·{' '}
              {cmp.comparisons.length} 条记录
            </p>
            {!cmp.options.comparable && (
              <p className="caution">未确认可比性，仅核对位置，不据此判断强度变化。</p>
            )}
            {cmp.differences.map((d, i) => (
              <div key={i}>
                <b>{d.id} · 差谱</b>
                <Trace x={d.x} lines={[d.y]} />
              </div>
            ))}
            <table aria-label="比较结果">
              <thead>
                <tr>
                  <th>目标</th>
                  <th>波数</th>
                  <th>参照</th>
                  <th>波数</th>
                  <th>差值</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {cmp.comparisons.map((r, i) => (
                  <tr key={i}>
                    <td>{r.target}</td>
                    <td>{fmt(r.target_position)}</td>
                    <td>{r.reference}</td>
                    <td>{fmt(r.reference_position)}</td>
                    <td>{fmt(r.delta_position)}</td>
                    <td>{r.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </div>
    </Dialog>
  )
}
function App() {
  const [, draw] = useState(0)
  const [panel, set] = useState<Panel>(null)
  const [focus, expand] = useState(false)
  const [initial, files] = useState<File[]>([])
  const [analysis, configure] = useState<keyof typeof label>('process')
  const picker = useRef<HTMLInputElement>(null)
  const { doc, detection, display } = P
  const has = doc.samples.length > 0
  const spacing = usePeakSpacing(doc.selected)
  useEffect(() => {
    P.listen(() => draw((i) => i + 1))
    P.attach()
  }, [])
  function close() {
    set(null)
    files([])
    P.dismiss()
  }
  function config(k: keyof typeof label) {
    configure(k)
    set('analysis')
  }
  const find = () => {
    if (spacing.valid) void P.act('peaks', spacing.params)
  }
  const open = () => picker.current?.click()
  const add = () => set('import')
  const select = (ids: string[]) => P.setSelection(ids)
  const layers = doc.samples.map((s) => s.analysis)
  return (
    <div
      className={'app' + (focus ? ' expanded' : '')}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault()
        const list = Array.from(e.dataTransfer.files)
        if (!list.length) return
        if (list.length === 1 && list[0].name.endsWith('.gftir.json')) void P.act('open', {}, list)
        else {
          files(list)
          set(has ? 'append' : 'import')
        }
      }}
    >
      <input
        hidden
        type="file"
        aria-label="打开工程文件"
        ref={picker}
        accept=".json"
        onChange={(e) => {
          const f = e.target.files?.[0]
          e.target.value = ''
          if (f) void P.act('open', {}, [f])
        }}
      />
      {!focus && (
        <header className="bar doc-head">
          <button className="outline" onClick={add}>
            <FilePlus />
            导入光谱
          </button>
          <button onClick={open}>
            <FolderOpen />
            打开工程
          </button>
          {has && (
            <>
              <button aria-label="添加光谱" title="添加光谱" onClick={() => set('append')}>
                <Plus />
              </button>
              <span className="divider" />
              <button aria-label="处理与拟合" onClick={() => config('process')}>
                <SlidersHorizontal />
                处理与拟合
              </button>
              <button onClick={() => config('compare')}>比较</button>
              <button onClick={() => set('details')}>详情</button>
            </>
          )}
          <div className="grow" />
          {has && (
            <>
              <button onClick={() => set('export')}>
                <Export />
                导出
              </button>
              <button className="primary" onClick={() => void P.act('save')}>
                <FloppyDisk />
                保存工程
              </button>
            </>
          )}
        </header>
      )}
      {has && !focus && (
        <div className="targets bar">
          <span>计算样品</span>
          {doc.samples.map(({ raw: s, name }, i) => (
            <label title={name} key={s.id} className={P.jobs.has(s.id) ? 'pending' : ''}>
              <input
                aria-label={'计算样品 ' + s.id}
                type="checkbox"
                checked={doc.selected.includes(s.id)}
                onChange={(e) => {
                  const next = e.target.checked
                    ? [...doc.selected, s.id]
                    : doc.selected.filter((k) => k !== s.id)
                  if (next.length) select(next)
                }}
              />
              <b style={{ color: spectrumColor(i) }}>{s.id}</b>
            </label>
          ))}
          {doc.samples.length > 1 && (
            <button className="text" onClick={() => select(doc.samples.map((s) => s.raw.id))}>
              全选
            </button>
          )}
          <div className="grow" />
          {spacing.hint && <span className="spacing-hint">{spacing.hint}</span>}
          <label>
            最小峰距
            <input
              type="number"
              aria-label="最小峰距"
              min="0"
              step="any"
              value={spacing.value}
              placeholder={spacing.placeholder}
              onChange={(e) => spacing.edit(e.target.value)}
            />
            cm⁻¹
          </label>
          <button
            className="redo"
            onClick={find}
            disabled={!spacing.valid}
          >
            <ChartLine />
            {detection ? '重新寻峰' : '应用并寻峰'}
          </button>
        </div>
      )}
      {has ? (
        <main className="analysis-area">
          <Chart
            data={display}
            view={doc.view}
            detection={detection}
            focus={focus}
            onFocus={() => expand(!focus)}
            onView={P.view}
            canDetect={true}
            onSelectPeak={P.locate}
            onFind={() =>
              detection ? P.view({ ...doc.view, peakTable: !doc.view.peakTable }) : find()
            }
          />
          {detection && doc.view.peakTable && (
            <DetectedPeaks
              result={detection}
              view={doc.view}
              data={display}
              jump={P.jump}
              onSelect={P.locate}
              busy={!!P.jobs.size}
              download={() => void P.act('export', { format: 'csv', table: 'annotated' })}
              onNote={(peak, text) =>
                void P.act('note', { peak: { id: peak.id, near: peak.x }, text })
              }
              close={() => P.view({ ...doc.view, peakTable: false })}
            />
          )}
        </main>
      ) : (
        <section className="empty">
          <ChartLine size={46} />
          <h2>从原始光谱开始</h2>
          <p>拖入原件，或请 Agent 读取项目文件。</p>
          <div className="bar">
            <button className="primary" onClick={add}>
              选择光谱
            </button>
            <button className="outline" onClick={open}>
              打开已有工程
            </button>
          </div>
        </section>
      )}
      {!focus && (
        <div className="foot bar">
          {P.jobs.size > 0 ? (
            <span role="status">正在计算 {[...P.jobs.keys()].join('、')}…</span>
          ) : (
            <span title={P.notice}>{P.notice || 'GhostFTIR · 本机分析'}</span>
          )}
          <div className="grow" />
          {doc.comparison && <button onClick={() => P.showReport('compare')}>比较结果</button>}
          {layers.some((a) => a?.fit) && (
            <button onClick={() => P.showReport('fit')}>拟合结果</button>
          )}
          {layers.some((a) => a?.bands.length) && (
            <button onClick={() => P.showReport('bands')}>积分结果</button>
          )}
          {layers.some((a) => a) && (
            <button onClick={() => P.showReport('process')}>处理曲线</button>
          )}
        </div>
      )}
      {P.errorText && (
        <div role="alert" className="error">
          <WarningCircle />
          {P.errorText}
          <button onClick={P.dismiss}>
            <X />
          </button>
        </div>
      )}
      {(panel === 'import' || panel === 'append') && (
        <Import append={panel === 'append'} initial={initial} close={close} />
      )}
      {panel === 'export' && <ExportPanel close={close} />}
      {panel === 'analysis' && <Analysis initial={analysis} close={close} />}
      {(panel === 'details' || P.reportKind) && (
        <Report kind={P.reportKind || 'details'} close={close} />
      )}
    </div>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
