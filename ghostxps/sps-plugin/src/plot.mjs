const textContext = document.createElement('canvas').getContext('2d')
function plotFonts(small) {
  const css = getComputedStyle(document.documentElement)
  const px = (name) => parseFloat(css.getPropertyValue(name))
  const width = (value, size, weight = 400) => {
    textContext.font = weight + ' ' + size + 'px ' + css.fontFamily
    const m = textContext.measureText(String(value))
    return Math.ceil(Math.max(m.width, m.actualBoundingBoxLeft + m.actualBoundingBoxRight))
  }
  return { width, axis: px(small ? '--meta' : '--sub'), tag: px('--meta'), readout: px('--code') }
}

// Place labels in the plot, moving a crowded label up or down before shifting it sideways.
// Guide handles and the live drag readout also occupy space.
function labelSpace(left, top, right, bottom) {
  const occupied = []
  function reserve(x, y, w, h) {
    occupied.push({ x, y, w, h })
  }
  function place(px, py, w, h) {
    const lo = left + w / 2 + 2,
      hi = right - w / 2 - 2
    const ylo = top + h / 2 + 2,
      yhi = bottom - h / 2 - 2
    const clear = (x, y) =>
      occupied.every(
        (b) => Math.abs(x - b.x) >= (w + b.w) / 2 + 3 || Math.abs(y - b.y) >= (h + b.h) / 2 + 2,
      )
    const x0 = clamp(px, lo, hi),
      y0 = clamp(py, ylo, yhi)
    for (let col = 0; col <= Math.ceil((right - left) / (w / 2)); col++) {
      const x = clamp(x0 + (col % 2 ? 1 : -1) * Math.ceil(col / 2) * (w / 2 + 3), lo, hi)
      for (let row = 0; row <= Math.ceil((bottom - top) / (h + 3)); row++) {
        for (const sign of [-1, 1]) {
          const y = clamp(y0 + sign * row * (h + 3), ylo, yhi)
          if (clear(x, y)) {
            reserve(x, y, w, h)
            return { x, y }
          }
        }
      }
    }
    return null
  }
  return { reserve, place }
}

const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, n))
const hue = (i) =>
  `color-mix(in srgb, ${['#427fb0', '#db843b', '#846cbd', '#179786', '#d55f77', '#567dd2', '#869e42', '#af649d', '#367d89', '#bb7243'][i % 10]}, var(--ink) var(--trace-tint))`
function extent(a) {
  let min = Infinity,
    max = -Infinity
  for (const v of a) {
    if (v < min) min = v
    if (v > max) max = v
  }
  return [min, max]
}
function tickValues(lo, hi, count) {
  const step = (hi - lo) / Math.max(2, count)
  if (!(step > 0) || !Number.isFinite(step)) return []
  const base = 10 ** Math.floor(Math.log10(step))
  const nice = base * ([1, 2, 2.5, 5, 10].find((x) => x * base >= step) ?? 10)
  const first = Math.ceil(lo / nice - 1e-8)
  return Array.from(
    { length: Math.min(40, Math.max(0, Math.floor(hi / nice + 1e-8) - first + 1)) },
    (_, i) => +((first + i) * nice).toPrecision(10),
  )
}
function nearest(xs, n) {
  let l = 0,
    h = xs.length - 1
  const up = xs[0] < xs[h]
  while (l < h) {
    const m = (l + h) >> 1
    if (xs[m] < n === up) l = m + 1
    else h = m
  }
  return l && Math.abs(xs[l - 1] - n) < Math.abs(xs[l] - n) ? l - 1 : l
}
const num = (v, d = 3) => (Number.isFinite(v) ? String(+v.toFixed(d)) : '—')
const tickText = (v) =>
  v !== 0 && (Math.abs(v) < 1e-4 || Math.abs(v) >= 1e6) ? v.toExponential(2) : num(v, 6)
const channels = (r) => ({ x: r.raw.x.map((n) => n + r.shift), y: r.raw.y })
function graph(row, other, kind, options) {
  const { layers, peak, move, edit, changeRange, selectPeak, add, adding, manual, display, range, ev } =
    options
  const small = kind === 'tile'
  const a = channels(row),
    b = other && channels(other)
  const binding = row.raw.energy === 'BE'
  const fit = !other && !options.pending && row.analysis.fit
  const c = fit?.curves,
    rec = fit?.record
  const [baseLo, baseHi] = extent(a.x)
  let [lo, hi] = range && !small && !other ? range : [baseLo, baseHi]
  if (b) {
    const [l, h] = extent(b.x)
    lo = Math.min(lo, l)
    hi = Math.max(hi, h)
  }
  function normalize(y) {
    const [l, h] = extent(y)
    return y.map((n) => (n - l) / (h - l || 1))
  }
  if (b && display === 'normalize') {
    a.y = normalize(a.y)
    b.y = normalize(b.y)
  }
  if (b && display === 'stack') {
    const [l, h] = extent(a.y),
      [bl, bh] = extent(b.y)
    b.y = b.y.map((y) => y - bl + h + Math.max(h - l, bh - bl, 1) * 0.1)
  }
  function visible(xs, ys) {
    let min = Infinity,
      max = -Infinity
    for (let i = 0; i < xs.length; i++)
      if (xs[i] >= lo && xs[i] <= hi) {
        min = Math.min(min, ys[i])
        max = Math.max(max, ys[i])
      }
    return [min, max]
  }
  let [min, max] = visible(a.x, a.y)
  if (!finitePlot(min, max)) [min, max] = extent(a.y)
  for (const [x, y] of [b && [b.x, b.y], c && [c.x, c.background], c && [c.x, c.envelope]].filter(
    Boolean,
  )) {
    const [l, h] = visible(x, y)
    min = Math.min(min, l)
    max = Math.max(max, h)
  }
  const span = Math.max(1e-12, max - min || Math.abs(max) * 0.2 || 1)
  min = Math.max(min - span * 0.07, min >= 0 ? 0 : -Infinity)
  max += span * (small ? 0.1 : 0.19)
  if (min > 0 && min < span * 0.2) min = 0
  const lines = c ? Object.entries(c.components) : []
  const rows = rec?.peaks ?? rec?.parameters.peaks ?? []
  const ratio = rec?.status === 'draft' ? 0.8 : 1
  let drag = null
  function finitePlot(l, h) {
    return Number.isFinite(l) && Number.isFinite(h)
  }
  return function draw(el) {
    const W = el.clientWidth,
      H = el.clientHeight
    if (W < 100 || H < 80) return
    const fonts = plotFonts(small)
    const { axis: font, tag, width: measure } = fonts
    const lh = Math.ceil(font * 1.4)
    const res = !!c && !small && layers.residual
    const top = lh / 2 + 6,
      end = H - 2.6 * lh - 8
    // The lowest tick and the residual label are half a panel apart. Allow
    // for fallback CJK glyphs whose SVG line box is taller than 1.4 em.
    const separation = lh + Math.max(2, Math.ceil(font * 0.15))
    const lower = res ? end - Math.max(separation * 2, Math.min((end - top) * 0.22, 70)) : end
    const yt = tickValues(min, max, Math.min(6, (lower - top) / (lh * 1.5)))
    const left = Math.min(
      W * 0.42,
      lh + 11 + Math.max(...[...yt.map(tickText), res ? '残差' : '0'].map((v) => measure(v, font))),
    )
    const pad = measure(tickText(binding ? lo : hi), font) / 2
    const right = W - Math.min(W * 0.18, Math.max(12, pad + 5)),
      width = right - left
    const X = (x) => left + (width * (binding ? hi - x : x - lo)) / (hi - lo)
    const at = (x) =>
      binding ? hi - ((x - left) / width) * (hi - lo) : lo + ((x - left) / width) * (hi - lo)
    const Y = (y) => lower - ((y - min) * (lower - top)) / (max - min)
    const yValue = (y) => min + ((lower - y) * (max - min)) / (lower - top)
    const clip = 'trace-' + row.id + '-' + kind
    const text = (x, y, t, anchor = 'middle', color = 'var(--muted)', sz = font, more = '') =>
      `<text x="${x}" y="${y}" fill="${color}" font-size="${sz}" text-anchor="${anchor}" dominant-baseline="central" ${more}>${esc(t)}</text>`
    const rule = (x, y, x2, y2, stroke = 'var(--light)', more = '') =>
      `<path d="M${x} ${y}L${x2} ${y2}" stroke="${stroke}" fill="none" ${more}/>`
    // Retain extrema in each rendered pixel column. Raw arrays are never resampled or mutated.
    function path(xs, ys, project = Y) {
      let out = '',
        i = 0
      const point = (j) => {
        out += (out ? 'L' : 'M') + X(xs[j]).toFixed(2) + ' ' + project(ys[j]).toFixed(2)
      }
      while (i < xs.length) {
        const start = i,
          pixel = Math.floor(X(xs[i]))
        let high = i,
          low = i
        while (++i < xs.length && Math.floor(X(xs[i])) === pixel) {
          if (ys[i] < ys[low]) low = i
          if (ys[i] > ys[high]) high = i
        }
        if (pixel < left - 3 || pixel > right + 3) {
          if ((xs[start] < lo && xs[i - 1] < lo) || (xs[start] > hi && xs[i - 1] > hi)) {
            if (
              (i === xs.length || Math.floor(X(xs[i])) < left - 3 || Math.floor(X(xs[i])) > right + 3) &&
              (start === 0 ||
                Math.floor(X(xs[start - 1])) < left - 3 ||
                Math.floor(X(xs[start - 1])) > right + 3)
            )
              continue
          }
        }
        for (const j of new Set([start, Math.min(low, high), Math.max(low, high), i - 1])) point(j)
      }
      return out
    }
    const trace = (d, col, sw, attr = '') =>
      `<path d="${d}" stroke="${col}" stroke-width="${sw}" fill="none" stroke-linejoin="round" ${attr}/>`
    let svg = `<defs><clipPath id="${clip}"><rect x="${left}" y="${top}" width="${width}" height="${lower - top}"/></clipPath></defs>`
    for (const y of yt) svg += rule(left, Y(y), right, Y(y)) + text(left - 7, Y(y), tickText(y), 'end')
    let unit = other && display === 'normalize' ? '相对强度' : '强度 (' + row.raw.unit + ')'
    if (measure(unit, font) > lower - top - 4)
      unit = display === 'normalize' && other ? '归一化' : row.raw.unit
    svg += text(
      0,
      0,
      unit,
      'middle',
      'var(--muted)',
      font,
      `transform="translate(${lh / 2 + 1},${(top + lower) / 2}) rotate(-90)"`,
    )
    svg += rule(left, top, left, end, 'var(--line)') + rule(left, end, right, end, 'var(--line)')
    const ticks = tickValues(lo, hi, width / Math.max(45, 3.7 * font))
    let last = -Infinity
    for (const x of binding ? ticks.reverse() : ticks) {
      const half = measure(tickText(x), font) / 2
      if (X(x) - half < last + 6 || X(x) + half > W - 2) continue
      last = X(x) + half
      svg += rule(X(x), end, X(x), end + 4, 'var(--line)') + text(X(x), end + lh + 4, tickText(x))
    }
    svg += text((left + right) / 2, H - lh / 2 - 1, binding ? '结合能 (eV)' : '动能 (eV)')
    svg += `<g clip-path="url(#${clip})">`
    if (c && layers.components)
      lines.forEach(([id, ys], i) => {
        const outline = path(
          c.x,
          ys.map((v, j) => v + c.background[j]),
        )
        const bottom = path(c.x.slice().reverse(), c.background.slice().reverse()).replace(/^M/, 'L')
        if (outline && bottom)
          svg += `<path d="${outline + bottom}Z" fill="${hue(i)}" fill-opacity="${id === peak ? 0.38 : 0.21}"/>`
        svg += trace(outline, hue(i), id === peak ? 2 : 1.3)
      })
    if (c && layers.background)
      svg += trace(path(c.x, c.background), 'var(--background-line)', 1.4, 'stroke-dasharray="5 4"')
    if (layers.raw || !c)
      svg += trace(path(a.x, a.y), 'var(--accent)', small ? 1.5 : 1.75, 'class="measured"')
    if (b) svg += trace(path(b.x, b.y), 'var(--second)', 1.7, 'class="compared"')
    if (c && layers.envelope)
      svg += trace(
        path(c.x, c.envelope),
        'var(--ink)',
        1.8,
        'class="envelope" opacity="' +
          ratio +
          '"' +
          (rec.status === 'draft' ? ' stroke-dasharray="5 4"' : ''),
      )
    if (c && !small && layers.raw) {
      for (let i = 0; i < a.x.length; i += Math.max(1, Math.ceil(a.x.length / (width * 0.42)))) {
        if (a.x[i] >= lo && a.x[i] <= hi)
          svg += `<circle cx="${X(a.x[i])}" cy="${Y(a.y[i])}" r="1.5" fill="var(--surface)" stroke="var(--accent)"/>`
      }
    }
    if (ev != null && !small && !other && ev >= lo && ev <= hi && (!peak || !manual))
      svg += rule(X(ev), top, X(ev), lower, 'var(--brand)', 'stroke-dasharray="3 3"')
    svg += '</g>'
    if (res) {
      const mid = (end + lower) / 2,
        amp = Math.max(1e-15, ...extent(c.residual).map(Math.abs))
      svg +=
        `<rect x="${left}" y="${lower}" width="${width}" height="${end - lower - 1}" fill="var(--page)"/>` +
        rule(left, mid, right, mid, 'var(--muted)', 'stroke-dasharray="3 4"') +
        text(left - 7, mid, '残差', 'end') +
        trace(
          path(c.x, c.residual, (y) => mid - ((end - lower) * 0.38 * y) / amp),
          'var(--muted)',
          1.15,
          'class="residual"',
        )
    }
    const spots = labelSpace(left, 0, right, lower)
    let extra = ''
    const chosen = rows.find((k) => k.id === peak)
    const baseAt = (x) => c.background[nearest(c.x, x)]
    const active =
      c &&
      !small &&
      manual &&
      layers.components &&
      !adding &&
      chosen &&
      chosen.center >= lo &&
      chosen.center <= hi
    if (active) {
      const p = drag?.next ?? chosen
      const x = X(p.center),
        base = baseAt(p.center),
        y = Y(base + p.height),
        half = Y(base + p.height / 2)
      function guide(key, x1, y1, x2, y2, cx, cy, label) {
        const locked = isLocked(p, key)
        const col = locked ? 'var(--muted)' : 'var(--brand)'
        spots.reserve(cx, cy, 19, 19)
        svg += `<g data-guide="${key}" style="cursor:${locked ? 'not-allowed' : key === 'height' ? 'ns-resize' : 'ew-resize'}"><title>${label}${locked ? '（固定或联动）' : ''}</title>
          ${rule(x1, y1, x2, y2, col, 'stroke-dasharray="4 3" stroke-width="1.25"')}
          ${rule(x1, y1, x2, y2, 'transparent', 'stroke-width="10" pointer-events="stroke"')}
          <circle cx="${cx}" cy="${cy}" r="5" stroke="${col}" stroke-width="2" fill="var(--surface)"/>
          <circle cx="${cx}" cy="${cy}" r="9" fill="transparent"/></g>`
      }
      const dx = (p.fwhm * width) / (2 * (hi - lo))
      if (Number.isFinite(dx + half)) {
        svg += rule(clamp(x - dx, left, right), half, clamp(x + dx, left, right), half, 'var(--brand)')
        if (x - dx >= left) guide('left', x - dx, top, x - dx, lower, x - dx, half, '调整半高宽')
        if (x + dx <= right) guide('right', x + dx, top, x + dx, lower, x + dx, half, '调整半高宽')
      }
      guide(
        'center',
        x,
        top,
        x,
        lower,
        x,
        clamp((Number.isFinite(y) ? y : top) + 14, top + 6, lower - 6),
        '调整峰位',
      )
      if (Number.isFinite(y))
        guide(
          'height',
          left,
          y,
          right,
          y,
          clamp(x + (x < right - 90 ? 70 : -70), left + 8, right - 8),
          y,
          '调整峰高',
        )
      if (drag) {
        const k = drag.field,
          label =
            { height: '峰高 ', center: '峰位 ', fwhm: 'FWHM ' }[k] +
            num(p[k], 4) +
            (k === 'height' ? ' ' + row.raw.unit : ' eV')
        const sz = fonts.readout,
          w = measure(label, sz) + 16,
          h = Math.ceil(sz * 1.5) + 4
        const xx = clamp(x < (left + right) / 2 ? right - w - 5 : left + 4, 2, W - w - 2)
        spots.reserve(xx + w / 2, top + h / 2, w, h)
        extra = `<g class="drag-value" pointer-events="none"><rect x="${xx}" y="${top}" width="${w}" height="${h}" rx="5" fill="var(--brand)"/>${text(xx + w / 2, top + h / 2, label, 'middle', 'var(--contrast)', sz)}</g>`
      }
    }
    if (c && !small && layers.components)
      rows.forEach((p, i) => {
        const point = drag?.next.id === p.id ? drag.next : p
        const id = point.id
        if (!(point.center >= lo && point.center <= hi)) return
        const x = X(point.center),
          j = nearest(c.x, point.center),
          y = Y(c.envelope[j])
        const short = measure(id, tag, 600) > width * 0.46 ? '#' + (i + 1) : id
        const w = measure(short, tag, 600) + 14,
          h = Math.ceil(tag * 1.35) + 4
        const spot = spots.place(x, y - h / 2 - 8, w, h)
        if (!spot) return
        const selected = id === peak
        if (Math.abs(spot.x - x) > 3 || Math.abs(spot.y - y) > h + 6)
          svg += rule(x, y, spot.x, spot.y, hue(i))
        svg += `<g class="plabel" role="button" tabindex="0" data-peak="${esc(id)}" aria-label="定位 ${esc(id)}">
        <title>${esc(id)} · ${num(point.center, 5)} eV</title>
        <rect x="${spot.x - w / 2}" y="${spot.y - h / 2}" width="${w}" height="${h}" rx="4" fill="${selected ? 'var(--brand)' : 'var(--surface)'}" stroke="${hue(i)}"/>
        ${text(spot.x, spot.y, short, 'middle', selected ? 'var(--contrast)' : 'var(--ink)', tag, 'font-weight="600"')}</g>`
      })
    if (!other && row.analysis.survey && !options.pending) {
      for (const p of row.analysis.survey.record.peaks.slice(0, small ? 6 : 16)) {
        if (p.ev < lo || p.ev > hi) continue
        const x = X(p.ev),
          y = Y(a.y[nearest(a.x, p.ev)])
        const name = p.candidates[0]
        const label = name ? name.element + ' ' + name.line + ' ?' : num(p.ev, 2)
        const w = measure(label, tag, 600) + 6,
          h = tag * 1.4
        const spot = spots.place(x, y - h - 4, w, h)
        if (spot)
          svg +=
            rule(x, y, spot.x, spot.y + h / 2, 'var(--muted)') +
            text(spot.x, spot.y, label, 'middle', 'var(--ink)', tag, 'font-weight="600"')
      }
    }
    el.innerHTML = `<svg width="${W}" height="${H}" role="img" aria-label="${esc(row.raw.label)} · ${row.raw.energy} · ${row.raw.unit}">${svg}${extra}</svg>
      <div class="tip"></div><div class="hair"></div><div class="spot"></div>`
    const tip = el.querySelector('.tip'),
      hair = el.querySelector('.hair'),
      spot = el.querySelector('.spot')
    const coords = (e) => [
      e.clientX - el.getBoundingClientRect().left,
      e.clientY - el.getBoundingClientRect().top,
    ]
    el.onpointerleave = () => (tip.style.display = hair.style.display = spot.style.display = 'none')
    el.onpointerdown = (e) => {
      if (small || e.button !== 0 || !e.isPrimary || !active) return
      const key = e.target.closest('[data-guide]')?.dataset.guide
      if (!key || isLocked(chosen, key)) return
      e.preventDefault()
      el.setPointerCapture(e.pointerId)
      const field = ['left', 'right'].includes(key) ? 'fwhm' : key
      drag = { key, field, start: coords(e), next: { ...chosen }, changed: false }
    }
    el.onpointermove = (e) => {
      const [x, y] = coords(e)
      if (drag) {
        const dx = x - drag.start[0],
          dy = y - drag.start[1]
        if (!drag.changed && Math.abs(dx) + Math.abs(dy) < 2) return
        const dxEV = (dx * (hi - lo)) / width
        drag.changed = true
        if (drag.key === 'center')
          drag.next.center = clamp(
            chosen.center + (binding ? -dxEV : dxEV),
            Math.max(lo, rec.region[0]),
            Math.min(hi, rec.region[1]),
          )
        else if (drag.key === 'height')
          drag.next.height = Math.max(0, chosen.height - (dy * (max - min)) / (lower - top))
        else drag.next.fwhm = Math.max(1e-6, chosen.fwhm + (drag.key === 'left' ? -2 : 2) * dxEV)
        move(drag.field, drag.next[drag.field])
        draw(el)
        return
      }
      if (x < left || x > right || y < top || y > end || e.target.closest('[data-guide],.plabel'))
        return el.onpointerleave()
      const energy = at(x),
        idx = nearest(a.x, energy)
      const v = a.x[idx],
        z = a.y[idx]
      const read = (row, series) => {
        if (
          energy < Math.min(series.x[0], series.x.at(-1)) ||
          energy > Math.max(series.x[0], series.x.at(-1))
        )
          return row.id + ' —'
        const i = nearest(series.x, energy)
        return row.id + ' ' + num(series.x[i], 5) + ' eV · ' + num(row.raw.y[i], 5) + ' ' + row.raw.unit
      }
      tip.textContent = read(row, a) + (b ? '  /  ' + read(other, b) : '')
      tip.style.display = 'block'
      tip.style.left =
        clamp(
          x + tip.offsetWidth + 14 > W ? x - tip.offsetWidth - 10 : x + 10,
          3,
          W - tip.offsetWidth - 3,
        ) + 'px'
      tip.style.top = clamp(y - tip.offsetHeight - 6, 3, H - tip.offsetHeight - 3) + 'px'
      hair.style.cssText = `display:block;left:${x}px;top:${top}px;height:${end - top}px`
      spot.style.cssText = `display:${X(v) >= left && X(v) <= right ? 'block' : 'none'};left:${X(v)}px;top:${Y(z)}px`
    }
    el.onpointerup = el.onpointercancel = (e) => {
      if (!drag) return
      const last = drag
      drag = null
      if (el.hasPointerCapture(e.pointerId)) el.releasePointerCapture(e.pointerId)
      if (last.changed && e.type === 'pointerup') edit(last.next.id, last.field, last.next[last.field])
      else {
        move(last.field, chosen[last.field])
        draw(el)
      }
    }
    el.onclick = (e) => {
      if (small || other || drag || e.target.closest('[data-guide],.plabel') || e.target === el) return
      const [x, y] = coords(e)
      if (x < left || x > right || y < top || y > lower) return
      const energy = at(x)
      if (adding) {
        const base = c ? baseAt(energy) : min
        add(energy, Math.max(yValue(y) - base, span * 0.01), (hi - lo) / 12)
      } else if (rows.some((p) => Number.isFinite(p.center))) {
        const best = rows
          .filter((p) => Number.isFinite(p.center))
          .sort((a, b) => Math.abs(energy - a.center) - Math.abs(energy - b.center))[0]
        selectPeak(best.id)
      } else options.locate(energy)
    }
    el.ondblclick = () => {
      if (!small && !other && !adding) changeRange(null)
    }
  }
}
