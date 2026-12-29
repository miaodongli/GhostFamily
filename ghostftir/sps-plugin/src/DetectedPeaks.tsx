import { useMemo, useRef, useState, useLayoutEffect } from 'react'
import { PencilSimple, X, DownloadSimple, Info, CaretDown, CaretUp } from '@phosphor-icons/react'
import { Dialog } from './Panels'
import { units, spectrumColor, type Result, type ViewState } from './spectra'
import { peakKey, prominenceOrder, type Detection, type Peak } from './detection'
import './detection.css'

const precise = (v: number, digits = 4) => String(+v.toFixed(digits))
function reading(n: number | null) {
  if (n === null) return '—'
  return n !== 0 && Math.abs(n) < 1e-5 ? n.toExponential(3) : n.toFixed(6)
}
type Props = {
  jump: number
  data: Result
  result: Detection
  view: ViewState
  onSelect: (p: Peak) => void
  onNote: (p: Peak, text: string) => void
  close: () => void
  download: () => void
  busy: boolean
}
type Order = 'prominence' | 'x' | 'height' | 'widthCm1'
function Method({ result, close }: { result: Detection; close: () => void }) {
  const { minSpacing, version, time, warnings } = result
  return (
    <Dialog title="寻峰依据" close={close}>
      <p>
        {version.toLowerCase().includes('ghostftir') ? version : 'GhostFTIR ' + version} ·{' '}
        {new Date(time).toLocaleString('zh-CN')}
      </p>
      <p>
        默认对勾选样品转吸光度并自动校正基线，再用多尺度方法寻峰。各样品处理条件见参数。最小峰距为{' '}
        {Object.entries(result.spacing || {})
          .map(([id, v]) => id + ' ' + v)
          .join('、') || minSpacing}{' '}
        cm⁻¹。显示区间、隐藏曲线和错位偏移不参与计算。
      </p>
      <p>
        标记落在原谱采样点上。校正峰高是寻峰曲线的吸光度，突出度以两侧较高的谷底为参照，峰宽按半突出度计算。信噪比无法计算时留空。导出的检测面积只用于检查峰形。
      </p>
      {warnings.length > 0 && (
        <p>
          插件提示　
          {warnings
            .map((w) =>
              w === 'baseline_overshoot_bridged'
                ? '局部基线插值超出两端范围，GhostFTIR 已改用直线连接。'
                : w,
            )
            .join('、')}
        </p>
      )}
    </Dialog>
  )
}
export function DetectedPeaks({
  jump,
  data,
  result,
  view,
  onSelect,
  onNote,
  close,
  download,
  busy,
}: Props) {
  const [filter, choose] = useState('')
  const [order, sort] = useState<{ by: Order; desc: boolean }>({ by: 'prominence', desc: true })
  const [editing, editNote] = useState<Peak>()
  const [note, updateNote] = useState('')
  const chosen = result.peaks.find((p) => peakKey(p) === view.selectedPeak)
  const [info, show] = useState(false)
  const scroller = useRef<HTMLDivElement>(null)
  const selected = useRef<HTMLTableRowElement>(null)
  const series = useMemo(() => new Map(data.spectra.map((s, i) => [s.id, { s, i }])), [data])
  const options = useMemo(() => {
    const totals = new Map<string, number>()
    for (const p of result.peaks) totals.set(p.id, (totals.get(p.id) || 0) + 1)
    return totals
  }, [result])
  const rows = useMemo(() => {
    const list = result.peaks.filter((p) => !filter || p.id === filter)
    return list.sort(
      (a, b) => (order.desc ? 1 : -1) * (b[order.by] - a[order.by] || prominenceOrder(a, b)),
    )
  }, [filter, result, order])
  const key = view.selectedPeak
  // A graph or agent selection may originate outside the current table filter.
  useLayoutEffect(() => {
    if (filter && (!series.has(filter) || (key && !key.startsWith(filter + ':')))) choose('')
  }, [key, jump, series])
  useLayoutEffect(() => {
    const row = selected.current,
      box = scroller.current
    if (!row || !box) return
    const top = row.getBoundingClientRect().top - box.getBoundingClientRect().top
    const header = box.querySelector('thead')!.offsetHeight
    if (top < header || top + row.offsetHeight > box.clientHeight)
      box.scrollTop += top - (box.clientHeight + header - row.offsetHeight) / 2
  }, [key, rows, jump])
  function heading(by: Order, label: string) {
    const current = order.by === by
    return (
      <th scope="col" aria-sort={current ? (order.desc ? 'descending' : 'ascending') : 'none'}>
        <button onClick={() => sort({ by, desc: !current || !order.desc })}>
          {label}
          {current && (order.desc ? <CaretDown /> : <CaretUp />)}
        </button>
      </th>
    )
  }
  return (
    <section className="peak-dock" aria-label="寻峰结果">
      <div className="peak-head">
        <strong>峰表</strong>
        <span className="peak-total">{rows.length}</span>
        <select aria-label="按光谱筛选峰表" value={filter} onChange={(e) => choose(e.target.value)}>
          <option value="">全部光谱</option>
          {data.spectra.map(({ id }, i) => (
            <option key={id} value={id}>
              {id} · {data.names[i]} ({options.get(id) || 0})
            </option>
          ))}
        </select>
        <button
          aria-label="寻峰依据"
          title="查看寻峰方法、版本及质控提示"
          className={'icon' + (result.warnings.length ? ' peak-warn' : '')}
          onClick={() => show(true)}
        >
          <Info />
        </button>
        <button
          className="peak-note"
          aria-label="编辑峰备注"
          title={chosen ? '编辑当前峰的人工备注' : '选择一个峰后即可编辑备注'}
          disabled={!chosen || busy}
          onClick={() => {
            if (chosen) {
              editNote(chosen)
              updateNote(result.notes?.[peakKey(chosen)] || '')
            }
          }}
        >
          <PencilSimple />
          <span>备注</span>
        </button>
        <div className="grow" />
        <button
          className="icon"
          aria-label="导出自动峰表"
          title="导出全部自动寻峰结果为 CSV"
          disabled={!result.peaks.length}
          onClick={download}
        >
          <DownloadSimple />
        </button>
        <button className="icon" aria-label="收起峰表" title="收起峰表" onClick={close}>
          <X />
        </button>
      </div>
      <div ref={scroller} className="peak-list">
        <table aria-label="自动寻峰结果">
          <thead>
            <tr>
              <th scope="col">光谱</th>
              {result.notes && <th scope="col">人工备注</th>}
              {heading('x', '波数 (cm⁻¹)')}
              <th scope="col">原谱{units[data.spectra[0].unit]}</th>
              {heading('height', '校正峰高')}
              {heading('prominence', '突出度')}
              {heading('widthCm1', '峰宽 (cm⁻¹)')}
              <th scope="col">信噪比</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((p) => {
              const { s, i } = series.get(p.id)!
              const id = peakKey(p)
              const active = key === id
              const name = data.names[i]
              const color = spectrumColor(i)
              return (
                <tr
                  key={id}
                  data-peak={id}
                  data-spectrum={p.id}
                  data-wn={p.x}
                  aria-selected={active}
                  ref={active ? selected : undefined}
                  onClick={() => onSelect(p)}
                  onKeyDown={(e) => {
                    if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
                      e.preventDefault()
                      const other =
                        e.key === 'ArrowUp'
                          ? e.currentTarget.previousElementSibling
                          : e.currentTarget.nextElementSibling
                      other?.querySelector('button')?.focus()
                      other?.querySelector('button')?.click()
                    }
                  }}
                >
                  <td>
                    <button title={name} aria-label={'定位 ' + p.id + ' 峰 ' + p.x + ' cm⁻¹'}>
                      <span style={{ background: color }} />
                      <b style={{ color }}>{p.id}</b>
                      <span>{name}</span>
                    </button>
                  </td>
                  {result.notes && (
                    <td className="note-text" title={result.notes[id]}>
                      {result.notes[id] || '—'}
                    </td>
                  )}
                  <td>{precise(p.x, 5)}</td>
                  <td>{reading(s.y[p.index])}</td>
                  <td>{reading(p.height)}</td>
                  <td>{reading(p.prominence)}</td>
                  <td>{p.widthCm1.toFixed(2)}</td>
                  <td>{p.snr === null ? '—' : p.snr.toFixed(1)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
        {!rows.length && (
          <p className="peak-none">
            {filter
              ? '这条光谱没有入选峰。'
              : '本次没有入选峰。可核对输入单位或调整最小峰距后重试。'}
          </p>
        )}
      </div>
      {editing && result.peaks.includes(editing) && (
        <Dialog title="编辑峰备注" close={() => editNote(undefined)}>
          <div className="note-form">
            <strong>
              {editing.id} · {editing.x} cm⁻¹
            </strong>
            <textarea
              autoFocus
              maxLength={500}
              aria-label="人工备注"
              value={note}
              placeholder="填写归属、疑问或复核意见"
              onChange={(e) => updateNote(e.target.value)}
            />
            <p>修改保留在当前工程。请另行保存工程，或导出带备注的峰表。清空即可删除。</p>
            <div className="bar">
              <div className="grow" />
              <button onClick={() => editNote(undefined)}>取消</button>
              <button
                className="primary"
                disabled={busy}
                onClick={() => {
                  onNote(editing, note)
                  editNote(undefined)
                }}
              >
                应用备注
              </button>
            </div>
          </div>
        </Dialog>
      )}
      {info && <Method result={result} close={() => show(false)} />}
    </section>
  )
}
