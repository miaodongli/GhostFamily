import {
  useEffect,
  useEffectEvent,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent,
} from 'react'
import {
  ChartLine,
  ArrowsIn,
  ArrowsOut,
  ArrowCounterClockwise,
  EyeSlash,
  MagnifyingGlassMinus,
  MagnifyingGlassPlus,
  PushPinSimple,
} from '@phosphor-icons/react'
import {
  spectrumColor,
  nearest,
  readPoint,
  ticks,
  trace,
  units,
  type Pair,
  type Result,
  type ViewState,
} from './spectra'
import { peakKey, type Detection, type Peak } from './detection'
import { usePlotText } from './plotText'
import './chart.css'

function limits(data: Result) {
  const { spectra } = data
  let low = Infinity,
    high = -Infinity,
    bottom = Infinity,
    top = -Infinity
  for (const s of spectra) {
    low = Math.min(low, s.x[0])
    high = Math.max(high, s.x[s.x.length - 1])
    for (const y of s.y) {
      bottom = Math.min(bottom, y)
      top = Math.max(top, y)
    }
  }
  if (top === bottom) {
    bottom -= 0.5
    top += 0.5
  }
  if (bottom > 0 && bottom < (top - bottom) * 0.2) bottom = 0
  return { low, high, bottom, top }
}

function fmt(n: number, decimals = 3) {
  return String(+n.toFixed(decimals))
}
function clamp(n: number, lo: number, hi: number) {
  return Math.max(lo, Math.min(hi, n))
}

type Props = {
  data: Result
  detection?: Detection
  onSelectPeak: (p: Peak) => void
  onFind: () => void
  canDetect: boolean
  focus: boolean
  onFocus: () => void
  view: ViewState
  onView: (next: ViewState) => void
}

export function Chart({
  data,
  focus,
  onFocus,
  view,
  onView,
  detection,
  onFind,
  canDetect,
  onSelectPeak,
}: Props) {
  const { spectra } = data
  const { low, high, bottom, top } = useMemo(() => limits(data), [data])
  const { stack, hidden, range } = view
  const [lo, hi] = range ?? [low, high]
  const [hover, setHover] = useState<number | null>(null)
  const pinValue =
    view.pinned !== null && view.pinned >= lo && view.pinned <= hi ? view.pinned : null
  const pinned = pinValue !== null
  const cursor = pinValue ?? (hover !== null && hover >= lo && hover <= hi ? hover : (lo + hi) / 2)
  const colors = useMemo(() => spectra.map((_, i) => spectrumColor(i)), [spectra])
  const labels = data.names
  // Cache the row lookup once per visibility change, not once per sample.
  const { visible, positions } = useMemo(() => {
    const omitted = new Set(hidden)
    const visible = spectra.map((_, i) => i).filter((i) => !omitted.has(spectra[i].id))
    if (!visible.length) visible.push(0)
    return { visible, positions: new Map(visible.map((i, row) => [i, row])) }
  }, [spectra, hidden])
  const selected = detection?.peaks.find((p) => peakKey(p) === view.selectedPeak)
  const active = selected ? spectra.findIndex((s) => s.id === selected.id) : visible[0]
  const markerRow = useMemo(() => new Map(spectra.map((s, i) => [s.id, i])), [spectra])
  const split = stack && visible.length > 1
  const rows = split ? visible.length : 1
  const clipId = useId()
  const [drag, setDrag] = useState<Pair<number> | null>(null)
  const svg = useRef<SVGSVGElement>(null)
  const [size, resize] = useState({ width: 840, height: 440 })
  useLayoutEffect(() => {
    const ro = new ResizeObserver(([e]) =>
      resize({ width: Math.floor(e.contentRect.width), height: Math.floor(e.contentRect.height) }),
    )
    ro.observe(svg.current!)
    return () => ro.disconnect()
  }, [])
  const { width: w, height: h } = size
  const many = rows > 2
  const text = usePlotText()
  const label = units[spectra[0].unit] + (split ? '（错位显示）' : '')
  const badgeHeight = text.badge.height + 4
  const start = Math.ceil(text.ticks.height / 2) + 5
  const end = h - badgeHeight - text.title.height - 14
  const height = Math.max(20, end - start)
  const span = top - bottom
  // Each visible trace uses exactly the same y scale. Never write the offset into the samples.
  const band = height / rows
  const yTicks = ticks(bottom, top, Math.max(2, band / (text.ticks.height * 2.6)))
  const idWidth = many ? Math.max(...visible.map(i => text.badge.width(spectra[i].id))) + 8 : 0
  const left = text.title.height + idWidth + 12 +
    Math.max(text.ticks.size, ...yTicks.map(y => text.ticks.width(fmt(y, 5))))
  const right = w - 10
  const width = Math.max(20, right - left)
  const px = (x: number) => left + ((hi - x) / (hi - lo)) * width
  const py = (y: number, i: number) =>
    end - band * ((split ? positions.get(i)! : 0) + 0.08 + (0.84 * (y - bottom)) / span)
  const paths = useMemo(
    () => visible.map((i) => ({ i, d: trace(spectra[i], lo, hi, width, px, (y) => py(y, i)) })),
    [data, lo, hi, width, left, end, band, split, visible],
  )
  const xTicks = ticks(lo, hi, Math.max(3, width / (text.ticks.size * 5.5)))
  const labeledTicks = new Set<number>()
  let lastLabel = Infinity
  const firstLabel = py(yTicks[0], active)
  for (const y of yTicks) {
    const ypos = py(y, active)
    if (lastLabel - ypos < text.ticks.height ||
      (split && ypos < firstLabel - band + text.ticks.height)) continue
    labeledTicks.add(y)
    lastLabel = ypos
  }
  const mouseX = (clientX: number) =>
    hi -
    ((clamp(clientX - svg.current!.getBoundingClientRect().left, left, right) - left) / width) *
      (hi - lo)
  const minSpan = (high - low) / 120
  function adjust(from: number, to: number, keepPin = true) {
    const n = Math.min(high - low, Math.max(minSpan, to - from))
    const l = clamp(from, low, high - n)
    const inBounds = cursor >= l && cursor <= l + n
    onView({
      ...view,
      range: n >= high - low ? null : [l, l + n],
      pinned: keepPin && pinned && inBounds ? cursor : null,
    })
    setHover(inBounds ? cursor : null)
    setDrag(null)
  }
  function pin(value: number | null) {
    const sample = value === null ? undefined : readPoint(spectra[active], value)?.x
    const at = sample !== undefined && sample >= lo && sample <= hi ? sample : value
    setHover(at ?? cursor)
    onView({ ...view, pinned: at })
  }
  function toggle(i: number) {
    const id = spectra[i].id
    if (positions.has(i) && visible.length === 1) return
    onView({ ...view, hidden: positions.has(i) ? [...hidden, id] : hidden.filter((v) => v !== id) })
  }
  function zoom(ratio: number, anchor = pinned ? cursor : (lo + hi) / 2) {
    const r = Math.max(ratio, minSpan / (hi - lo))
    adjust(anchor + (lo - anchor) * r, anchor + (hi - anchor) * r)
  }
  function reset() {
    onView({ ...view, range: null, pinned: null })
    setHover(null)
    setDrag(null)
  }
  // A tall stack needs vertical scrolling over the plot as well as at its edges.
  const minHeight = Math.max(245, start + (h - end) + Math.max(
    rows * (text.ticks.height + 6), text.title.width(label) + 12, 2 * (badgeHeight + 13),
  ))
  const tall = rows > 8 && minHeight > window.innerHeight * 0.6
  const wheel = useEffectEvent((e: WheelEvent) => {
    if (e.ctrlKey || e.metaKey || (tall && !e.altKey)) return
    e.preventDefault()
    zoom(Math.exp(clamp(e.deltaY, -180, 180) / 450), mouseX(e.clientX))
  })
  useEffect(() => {
    const node = svg.current!
    node.addEventListener('wheel', wheel, { passive: false })
    return () => node.removeEventListener('wheel', wheel)
  }, [])
  function down(e: PointerEvent<SVGSVGElement>) {
    if (e.button !== 0 || !e.isPrimary) return
    e.currentTarget.setPointerCapture(e.pointerId)
    const x = mouseX(e.clientX)
    setDrag([x, x])
  }
  function move(e: PointerEvent<SVGSVGElement>) {
    if (!e.isPrimary) return
    const x = mouseX(e.clientX)
    if (drag) setDrag([drag[0], x])
    else if (!pinned) setHover(x)
  }
  function up(e: PointerEvent<SVGSVGElement>) {
    if (!drag || !e.isPrimary) return
    const x = mouseX(e.clientX),
      from = drag[0]
    if (Math.abs(px(x) - px(from)) > 6) {
      adjust(Math.min(x, from), Math.max(x, from), false)
    } else {
      pin(pinned ? null : x)
      setHover(x)
    }
    setDrag(null)
  }
  const values = spectra.map((s) => readPoint(s, cursor))
  const reading = fmt(values[active]?.x ?? cursor, 2)
  const readWidth = text.badge.width(reading) + 18
  const anchorX = clamp(px(cursor), left + readWidth / 2, right - readWidth / 2)
  const tickY = end + 4 + badgeHeight / 2
  let lastEdge = -Infinity
  const tickLabels = new Set(xTicks.filter(x => {
    const center = px(x)
    const half = text.ticks.width(fmt(x)) / 2 + 5
    // The wavenumber axis runs right to left.
    if (center + half > w || center - half < 0 || -center - half < lastEdge ||
        Math.abs(center - anchorX) < readWidth / 2 + half) return false
    lastEdge = -center + half
    return true
  }))
  return (
    <section
      className={
        'spectral-chart' +
        (spectra.length > 2 ? ' multi' : '') +
        (spectra.length > 5 ? ' dense' : '')
      }
      aria-label="光谱图"
    >
      <div className="plotbar">
        <div className="legend">
          {spectra.map((s, i) => (
            <button
              key={s.id}
              className={positions.has(i) ? '' : 'faded'}
              aria-pressed={positions.has(i)}
              aria-label={s.id + ' · ' + labels[i]}
              aria-disabled={visible.length === 1 && i === active}
              title={
                visible.length === 1 && i === active
                  ? '至少保留一条光谱 · ' + data.names[i]
                  : (positions.has(i) ? '隐藏 ' : '显示 ') + data.names[i]
              }
              onClick={() => toggle(i)}
            >
              {!positions.has(i) ? (
                <EyeSlash size="1.2em" />
              ) : (
                <span className="swatch" style={{ background: colors[i] }} />
              )}
              <span>
                {s.id}
                <span className="legend-extra"> · {labels[i]}</span>
              </span>
            </button>
          ))}
        </div>
        <div className="actions">
          <button
            className="find-peaks"
            aria-label={detection ? '峰表' : '寻峰'}
            title={
              detection
                ? view.peakTable
                  ? '收起峰表'
                  : '展开峰表'
                : canDetect
                  ? '为勾选样品自动寻峰'
                  : '自动寻峰需要可用的 GhostFTIR'
            }
            aria-pressed={detection ? !!view.peakTable : undefined}
            disabled={!detection && !canDetect}
            onClick={onFind}
          >
            <ChartLine />
            {detection ? '峰表' : '寻峰'}
          </button>
          <div className="seg">
            {(['错位', '重叠'] as const).map((title, i) => (
              <button
                key={title}
                aria-pressed={stack === (i === 0)}
                onClick={() => onView({ ...view, stack: i === 0 })}
              >
                {title}
              </button>
            ))}
          </div>
          <div className="divider" />
          <button
            className="icon"
            title="放大"
            aria-label="放大"
            disabled={hi - lo <= minSpan * 1.0001}
            onClick={() => zoom(0.65)}
          >
            <MagnifyingGlassPlus />
          </button>
          <button
            className="icon"
            title="缩小"
            aria-label="缩小"
            disabled={hi - lo >= high - low}
            onClick={() => zoom(1.55)}
          >
            <MagnifyingGlassMinus />
          </button>
          <button className="icon" title="恢复全谱" aria-label="恢复全谱" onClick={reset}>
            <ArrowCounterClockwise />
          </button>
          <button
            className="icon"
            title={focus ? '退出专注模式' : '专注模式'}
            aria-label={focus ? '退出专注模式' : '专注模式'}
            onClick={onFocus}
          >
            {focus ? <ArrowsIn /> : <ArrowsOut />}
          </button>
        </div>
      </div>
      <div className="plot" data-lo={lo} data-hi={hi} style={{ minHeight }}>
        <svg
          ref={svg}
          style={tall ? { touchAction: 'pan-y' } : undefined}
          role="application"
          aria-label="红外叠图，左右箭头移动光标，加减键缩放，双击复位"
          tabIndex={0}
          onPointerDown={down}
          onPointerMove={move}
          onPointerUp={up}
          onPointerCancel={() => setDrag(null)}
          onDoubleClick={reset}
          onKeyDown={(e) => {
            const x = spectra[active].x
            if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
              e.preventDefault()
              const next =
                x[clamp(nearest(x, cursor) + (e.key === 'ArrowLeft' ? 1 : -1), 0, x.length - 1)]
              if (next >= lo && next <= hi) pin(next)
            } else if (e.key === '+' || e.key === '=') zoom(0.7, cursor)
            else if (e.key === '-') zoom(1.5, cursor)
            else if (e.key === 'Home') reset()
            else if (e.key === 'Escape') {
              if (pinned) pin(null)
              setDrag(null)
            }
          }}
        >
          <defs>
            <clipPath id={clipId}>
              <rect x={left} y={start} width={width} height={height} />
            </clipPath>
          </defs>
          {xTicks.map((x) => (
            <g key={x}>
              <line x1={px(x)} x2={px(x)} y1={start} y2={end} className="vgrid" />
              {tickLabels.has(x) && (
                <text x={px(x)} y={tickY} dominantBaseline="central" textAnchor="middle">
                  {fmt(x)}
                </text>
              )}
            </g>
          ))}
          {(split ? visible : [active]).map((i) => (
            <g key={i}>
              {many && (
                <text
                  x={text.title.height + idWidth / 2 + 2}
                  y={py((top + bottom) / 2, i)} dominantBaseline="central"
                  textAnchor="middle"
                  style={{ fill: colors[i], fontWeight: 700 }}
                >
                  {spectra[i].id}
                </text>
              )}
              {yTicks.map((y) => (
                <g key={y}>
                  <line x1={left} x2={right} y1={py(y, i)} y2={py(y, i)} className="hgrid" />
                  {labeledTicks.has(y) && (
                    <text x={left - 5} y={py(y, i)} dominantBaseline="central" textAnchor="end">
                      {fmt(y, 5)}
                    </text>
                  )}
                </g>
              ))}
            </g>
          ))}
          <path className="axis" d={'M' + left + ' ' + start + 'V' + end + 'H' + right} />
          <text
            className="axisTitle"
            transform={'translate(' + (text.title.height * 0.76) + ' ' + (start + height / 2) + ')rotate(-90)'}
            textAnchor="middle"
          >
            {label}
          </text>
          <text className="axisTitle" x={left + width / 2} y={h - text.title.height * 0.33} textAnchor="middle">
            波数 (cm⁻¹)
          </text>
          <g clipPath={'url(#' + clipId + ')'}>
            {paths.map(({ i, d }) => (
              <path key={i} className="curve" data-curve={spectra[i].id} d={d} stroke={colors[i]} />
            ))}
            <line
              stroke={pinned ? 'var(--green)' : 'var(--soft)'}
              strokeDasharray={pinned ? '' : '4 4'}
              x1={px(cursor)}
              x2={px(cursor)}
              y1={start}
              y2={end}
            />
            {values.map(
              (v, i) =>
                v &&
                positions.has(i) && (
                  <circle
                    key={i}
                    r={4.6}
                    fill={colors[i]}
                    stroke="var(--surface)"
                    strokeWidth={1.8}
                    cx={px(v.x)}
                    cy={py(v.y, i)}
                  />
                ),
            )}
            {detection?.peaks.map((peak) => {
              const i = markerRow.get(peak.id)!
              if (!positions.has(i) || peak.x < lo || peak.x > hi) return null
              const key = peakKey(peak)
              const active = view.selectedPeak === key
              const x = px(peak.x),
                y = py(spectra[i].y[peak.index], i)
              const label = peak.id + ' · ' + fmt(peak.x, 4) + ' cm⁻¹'
              return (
                <g
                  key={key}
                  data-peak={key}
                  data-spectrum={peak.id}
                  data-wn={peak.x}
                  className="peak-marker"
                  role="button"
                  tabIndex={0}
                  aria-label={'峰 ' + label}
                  aria-pressed={active}
                  style={{ color: colors[i] }}
                  transform={'translate(' + x + ' ' + y + ')'}
                  onPointerDown={(e) => e.stopPropagation()}
                  onPointerUp={(e) => e.stopPropagation()}
                  onClick={(e) => {
                    e.stopPropagation()
                    onSelectPeak(peak)
                  }}
                  onDoubleClick={(e) => e.stopPropagation()}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.stopPropagation()
                      e.preventDefault()
                      onSelectPeak(peak)
                    }
                  }}
                >
                  <title>{label + ' · 查看峰表'}</title>
                  <circle className="peak-hit" r={active ? 7 : 6} />
                  <circle className="peak-dot" r={active ? 4.8 : 3.2} />
                </g>
              )
            })}
            {selected &&
              (() => {
                const i = markerRow.get(selected.id)!
                const tag = selected.id + ' · ' + fmt(selected.x, 4)
                const size = text.badge.width(tag) + 18
                const x = clamp(px(selected.x), left + size / 2, right - size / 2)
                const y = py(spectra[i].y[selected.index], i)
                const offset = badgeHeight / 2 + 11
                const tagY = y < start + badgeHeight + 12 ? y + offset : y - offset
                return (
                  <g
                    pointerEvents="none"
                    transform={'translate(' + x + ' ' + tagY + ')'}
                  >
                    <rect x={-size / 2} y={-badgeHeight / 2} height={badgeHeight} width={size} rx="5" fill={colors[i]} />
                    <text className="peak-tag" textAnchor="middle" dominantBaseline="central">
                      {tag}
                    </text>
                  </g>
                )
              })()}
            {drag && (
              <rect
                x={Math.min(px(drag[0]), px(drag[1]))}
                width={Math.abs(px(drag[0]) - px(drag[1]))}
                y={start}
                height={height}
                fill="var(--green)" fillOpacity={0.13}
                stroke="var(--green)"
              />
            )}
          </g>
          <rect className="cursor-box" fill="var(--green)" x={anchorX - readWidth / 2}
            y={end + 4} width={readWidth} height={badgeHeight} rx={4} />
          <text className="cursor-value" x={anchorX} y={tickY} dominantBaseline="central" textAnchor="middle">
            {reading}
          </text>
        </svg>
      </div>
      <div className="readout">
        <div className="readHead">
          <b>{pinned ? '已固定读数' : '光标读数'}</b>
          <button
            className={'icon pin ' + (pinned ? 'locked' : '')}
            aria-pressed={pinned}
            aria-label={pinned ? '解除固定' : '固定读数'}
            title={pinned ? '解除固定' : '固定读数'}
            onClick={() => pin(pinned ? null : cursor)}
          >
            <PushPinSimple weight={pinned ? 'fill' : 'regular'} />
          </button>
        </div>
        {spectra.map((s, i) => {
          const v = values[i]
          return (
            <div key={s.id} className="value" title={data.names[i]} data-slot={s.id}>
              <strong style={{ color: colors[i] }}>{s.id}</strong>
              <div>
                {!positions.has(i) ? (
                  '已隐藏'
                ) : !v ? (
                  '超出范围'
                ) : (
                  <>
                    <span className="mono">{fmt(v.x, 4)}</span> <span className="hint">cm⁻¹</span>
                    <span className="mono yVal" style={{ color: colors[i] }}>
                      {v.y.toFixed(6)}
                    </span>
                  </>
                )}
              </div>
            </div>
          )
        })}
      </div>
    </section>
  )
}
