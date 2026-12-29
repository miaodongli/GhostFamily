const $ = (sel) => document.querySelector(sel)
const $$ = (sel) => Array.from(document.querySelectorAll(sel))
const esc = (v) =>
  String(v ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
const disabled = (v) => (v ? 'disabled' : '')
const checked = (v) => (v ? 'checked' : '')
const option = (value, label, current) =>
  `<option value="${esc(value)}" ${value === current ? 'selected' : ''}>${esc(label)}</option>`
const button = (act, label, icon = '', cl = '', off = false) =>
  `<button type="button" data-act="${act}" class="${cl}" ${disabled(off)}>${icon ? I(icon) : ''}${esc(label)}</button>`
const spacer = '<span class="spacer"></span>'
const fitShapes = { gaussian: '高斯', lorentzian: '洛伦兹', gl_sum: 'GL 加和', gl_product: 'GL 乘积' }
const stateName = {
  raw: '原谱',
  fixed: '固定计算',
  converged: '待复核',
  draft: '草稿',
  not_converged: '未收敛',
  area_only: '仅面积',
  review_required: '待确认',
  confirmed: '已确认',
}
const layerNames = {
  raw: '原始谱',
  envelope: '拟合包络',
  components: '组分峰',
  background: '背景',
  residual: '残差',
}
const layers = { raw: true, envelope: true, components: true, background: true, residual: true }
const root = $('#root'),
  dialog = $('#dialog')
const plots = new WeakMap()
const observer = new ResizeObserver((entries) =>
  entries.forEach(({ target }) => {
    if (target.isConnected) plots.get(target)?.(target)
  }),
)
let renderFrame = 0,
  repaintFrame = 0
function redraw() {
  if (!repaintFrame)
    repaintFrame = requestAnimationFrame(() => {
      repaintFrame = 0
      $$('.plot').forEach((el) => plots.get(el)?.(el))
    })
}
function refresh() {
  if (!renderFrame)
    renderFrame = requestAnimationFrame(() => {
      renderFrame = 0
      render()
    })
}
const app = createWorkspace(bridge, refresh)
let adding = false,
  manual = true,
  full = false,
  tab = '',
  previousPage = '',
  focusPeak = false
let dialogSubmit = null,
  dialogToken = null,
  files = [],
  renderedSpectrum = null
const selected = () => app.byId()
const activeFit = (r) => r.analysis.fit?.record
const peaks = (r) => activeFit(r)?.peaks ?? activeFit(r)?.parameters.peaks ?? []
const chosen = (r) => peaks(r).find((p) => p.id === app.doc.view.peak) ?? peaks(r)[0]
const status = (r) => {
  const record = r.analysis[r.latest]?.record
  const busy = app.jobs.has(r.id)
  const label = busy
    ? '计算中'
    : r.reviewed && r.latest === 'fit'
      ? '已复核'
      : stateName[record?.status ?? 'raw']
  return `<span class="status ${busy ? 'id' : r.reviewed ? 'done' : record ? 'check' : ''}"><i class="dot"></i>${esc(label)}</span>`
}
const compact = (r) => esc(r.id + ' · ' + r.raw.label)
const options = (current, rows = app.doc.spectra) =>
  rows.map((r) => option(r.id, r.id + ' · ' + r.raw.label + ' / ' + r.sample, current)).join('')
const plotBox = (row, kind) =>
  `<div class="plot ${kind}Plot" data-id="${row.id}" data-kind="${kind}"></div>`
function legend(small = false) {
  return `<div class="legend">${Object.entries(layerNames)
    .filter(([key]) => !small || key !== 'residual')
    .map(
      ([key, n]) =>
        `<button data-act="layer" data-key="${key}" aria-pressed="${layers[key]}" class="${layers[key] ? '' : 'off'}"><i class="sw ${key === 'components' ? 'peaks' : key === 'background' ? 'dashed' : ''}" style="--c:var(--${{ raw: 'accent', envelope: 'ink', components: 'accent', background: 'background-line', residual: 'muted' }[key]})"></i>${n}</button>`,
    )
    .join('')}</div>`
}
function toolbar() {
  return `<header class="commands">${button('import', '导入光谱', 'plus', 'outline')}
    ${button('open', '打开工程', 'folder')}
    ${app.doc ? button('append', '追加', 'plus') + button('info', '谱信息', 'info') + button('undo', '撤销', 'undo', '', !app.canUndo(selected().id) || app.jobs.has(selected().id)) : ''}
    ${button('reference', '参考库', 'list')}${spacer}
    ${app.doc ? button('export', '导出', 'expand') + button('save', '保存工程', '', 'primary') : ''}
    </header>`
}
function welcome() {
  return `<section class="welcome">
    <div class="start-mark">${I('waves', 42)}</div>
    <h1>从 XPS 光谱开始</h1>
    <p>选择 Avantage VGD、配套完整的 VGP，或 VAMAS 的 VMS、NPL 文件。</p>
    <div class="tools">${button('import', '选择本机光谱', 'plus', 'primary')}${button('open', '打开已有工程', 'folder', 'outline')}</div>
    <p class="small">光谱和计算结果留在本机。保存工程后可重新打开。</p>
  </section>`
}
function overview(row) {
  const { layouts } = app.doc
  const slots = layouts.find((v) => v.sample === row.sample).slots
  return `<div class="pageHead"><h1>光谱总览</h1>
    <select id="sample" aria-label="切换样品">${layouts
      .map((l, i) =>
        option(
          i,
          l.sample,
          layouts.findIndex((k) => k.sample === row.sample),
        ),
      )
      .join('')}</select>
    ${spacer}<div class="tools">${button('manage', '管理谱区', 'tune', 'outline')}
    ${button('detail', '单谱分析', 'focus', 'primary')}${button('pair', '比较样品', 'compare', 'outline', app.doc.spectra.length < 2)}</div></div>
    <section class="tiles" aria-label="光谱总览">${slots
      .map((id, n) => {
        if (!id)
          return `<article class="tile empty" role="button" tabindex="0" data-act="manage">${I('plus', 22)}<b>${n ? '选择高分辨谱' : '全谱位置'}</b><span class="small">${n ? '位置 ' + (n + 1) : '添加全谱后可在这里查看'}</span></article>`
        const r = app.byId(id)
        return `<article class="tile" role="button" tabindex="0" data-act="select" data-id="${id}" aria-label="分析 ${compact(r)}">
      <div class="panelhead"><h2>${esc(r.raw.label)}</h2><small>${id}</small>${spacer}${status(r)}${I('expand')}</div>
      ${plotBox(r, 'tile')}</article>`
      })
      .join('')}</section>${legend(true)}`
}
function backrow(r, pair) {
  return `<div class="backrow">${button('overview', '六格总览', 'arrow', 'back')}
    <select id="spectrum" aria-label="当前光谱">${options(r.id)}</select>
    ${spacer}<div class="tools">
    ${
      pair
        ? button('detail', '单谱分析', 'focus', 'outline')
        : button(
            'shift',
            '荷电校正' + (r.shift ? ' ' + num(r.shift, 4) + ' eV' : ''),
            'cal',
            'outline',
          ) + button('pair', '比较样品', 'compare', 'outline', app.doc.spectra.length < 2)
    }</div></div>`
}
function isLocked(p, key) {
  if (key === 'left' || key === 'right') key = 'fwhm'
  return p.fixed?.includes(key) || !!p.links?.[key] || (key === 'height' && !!p.links?.area)
}
function field(r, p, key, title, side = false) {
  const v = p[key]
  const label = side ? title : p.id + ' ' + title
  return `<input type="number" step="any" data-field="${key}" data-id="${esc(p.id)}" aria-label="${esc(label)}" value="${v == null ? '' : num(v, 7)}" placeholder="联动" ${disabled(isLocked(p, key))}>`
}
const fmtPct = (v) => (v == null ? '—' : num(v * 100, 3) + '%')
function table(head, body, cls = '') {
  return `<div class="scroll"><table class="${cls}"><thead><tr>${head.map((h) => '<th>' + esc(h) + '</th>').join('')}</tr></thead><tbody>${body}</tbody></table></div>`
}
function expand() {
  return icons('expand', full ? 'minus' : 'enter', full ? '收起峰表' : '展开峰表', 'expandTable')
}
function peakTable(r) {
  const a = activeFit(r),
    items = peaks(r),
    busy = app.jobs.has(r.id)
  const result = !busy && app.successful(a)
  return `<div class="panel tablebox"><div class="panelhead peakhead">
    <h3>组分峰 · ${items.length}</h3>
    ${result ? `<span class="metric">RMSE ${num(a.rmse, 7)} ${r.raw.unit}</span>` : ''}
    ${spacer}<div class="tools">
    <button data-act="manual" class="manual ${manual && items.length ? 'selected' : ''}" aria-pressed="${manual}" ${disabled(!items.length)}>${I('tune', 15)}图上调峰</button>
    ${button('add', adding ? '取消加峰' : '加峰', 'plus', 'link')}
    ${button('initial', '填初值', '', 'link')}
    ${button('delete', '删峰', 'minus', '', !items.length)}
    ${expand()}</div></div>
    ${
      items.length
        ? table(
            [
              '峰',
              '分组',
              '峰位 (eV)',
              'FWHM (eV)',
              '峰高 (' + r.raw.unit + ')',
              '全峰面积',
              '面积占比',
              '固定峰位',
            ],
            items
              .map(
                (p, j) =>
                  `<tr data-peak="${esc(p.id)}" class="${chosen(r)?.id === p.id ? 'sel' : ''}"><td><button data-peak="${esc(p.id)}" class="peak-key"><i class="dot" style="background:${hue(j)}"></i>${esc(p.id)}</button></td>
      <td>${esc(p.group ?? '未分组')}</td><td>${field(r, p, 'center', '峰位')}</td><td>${field(r, p, 'fwhm', '半高宽')}</td><td>${field(r, p, 'height', '峰高')}</td>
      <td class="derived">${result ? num(p.area, 5) : '—'}</td><td class="derived">${result ? fmtPct(p.fraction) : '—'}</td>
      <td><input type="checkbox" aria-label="固定 ${esc(p.id)}" data-id="${esc(p.id)}" data-field="fixed" ${checked(p.fixed?.includes('center'))} ${disabled(!!p.links?.center)}></td></tr>`,
              )
              .join(''),
            'peak-table',
          )
        : '<div class="empty-results">' +
          (adding ? '在图中点选初始峰的中心与高度。' : '请给出初始组分，或点击「加峰」在图上指定。') +
          button('config', '输入分峰参数', 'tune', 'link') +
          '</div>'
    }</div>`
}
function fieldFor(r, p, key, title) {
  return `<label>${title}${field(r, p, key, title, true)}</label>`
}
function diagnostic(r) {
  const msg = [...app.sourceWarnings(r)]
  for (const a of Object.values(r.analysis))
    msg.push(...(a.record.warnings ?? []), ...(a.record.issues ?? []))
  return msg.length
    ? `<details class="note warn" open><summary>复核提示 · ${msg.length}</summary>${msg.map((x) => '<p>' + esc(x) + '</p>').join('')}</details>`
    : ''
}
function fitSide(r) {
  const a = activeFit(r),
    p = chosen(r),
    cfg = app.previous(r) ?? {}
  const region = cfg.region ?? app.bounds(r)
  const pending = app.jobs.has(r.id)
  return `<div class="block"><div class="lineitem"><h3>分峰拟合</h3>${button('config', '参数与约束', 'tune', 'link')}</div>
    <div class="fields"><label>背景<select id="background" ${disabled(!p)}>${option('linear', '线性', cfg.background ?? 'linear')}${option('shirley', 'Shirley', cfg.background)}</select></label>
    <label>峰型<select id="shape" ${disabled(!p)}>${Object.entries(fitShapes)
      .map(([v, t]) => option(v, t, p?.shape))
      .join('')}</select></label></div>
    <div class="lineitem">拟合区间 <span class="soft">${num(region[0], 5)} – ${num(region[1], 5)} eV</span></div></div>
    ${
      p
        ? `<div class="block">
      <div class="lineitem"><h4>${esc(p.id)} · 峰参数</h4><label class="small"><input type="checkbox" data-field="fixed" data-id="${esc(p.id)}" ${checked(p.fixed?.includes('center'))} ${disabled(!!p.links?.center)}>固定峰位</label></div>
      <div class="fields">
      ${fieldFor(r, p, 'center', '峰位 (eV)')}${fieldFor(r, p, 'fwhm', 'FWHM (eV)')}${fieldFor(r, p, 'height', '峰高 (' + r.raw.unit + ')')}
      <label>化学态分组<input data-field="group" data-id="${esc(p.id)}" value="${esc(p.group ?? '')}" placeholder="未分组"></label>
      ${p.shape?.startsWith('gl_') ? fieldFor(r, p, 'mix', '混合比例 (%)') : ''}</div>
      ${button('links', '峰间约束', 'lock', 'outline')}</div>`
        : `<div class="block">
       <p class="note">由研究者指定峰位、峰高、半高宽和峰型。添加初始峰不会自动指认化学态。</p>
       ${button('config', '设置初始峰', 'tune', 'outline')}${button('add', adding ? '取消手动加峰' : '在图上加峰', 'plus', 'outline')}</div>`
    }
    <div class="block">
      ${pending ? button('stop', '停止本谱计算', 'x', 'outline') : button('fit', '优化拟合', 'waves', 'primary', !p)}
      <div class="row even">${button('fixed', '固定计算', '', 'outline', !p)}${button('preview', '预览', '', 'outline', !p)}</div>
      <div class="row even">${button('copy', '套用方案', '', 'outline', !p || app.doc.spectra.length < 2)}${button('accept', r.reviewed ? '已复核' : '确认复核', 'check', 'outline', pending || r.reviewed || !app.successful(a))}</div>
      <p class="small">${adding ? '单击图中一个位置。纵坐标用于给出初始峰高。' : a?.status === 'not_converged' ? '未收敛，末轮参数仅供诊断。' : '拖中线调峰位，侧线调半高宽，横线调峰高。松手按新值固定计算。优化需另点「优化拟合」。'}</p>
      ${a ? '<p class="small">面积占比按全峰计算，不能作为原子百分比。RMSE 是拟合区残差的均方根。</p>' : ''}
      ${diagnostic(r)}
    </div>`
}

function surveyTable(r) {
  const survey = r.analysis.survey?.record,
    quant = r.analysis.quantify?.record
  const detail = r.latest === 'quantify' && quant
  const body = detail
    ? table(
        ['Q', '谱线', '积分区间 (eV)', '净面积', '有效 RSF', '原子占比'],
        quant.lines
          .map(
            (
              line,
              i,
            ) => `<tr class="${line.q ? '' : 'muted'}"><td><input data-q="${i}" type="checkbox" aria-label="计入 ${esc(line.element)} ${esc(line.line)}" ${checked(line.q)}></td>
    <td>${esc(line.element)} ${esc(line.line)}</td><td>${esc(line.region?.join(' – ') ?? '—')}</td><td>${num(line.area, 6)}</td>
    <td>${num(line.rsf, 5)}</td><td>${line.atomic_percent == null ? '—' : num(line.atomic_percent, 4) + '%'}</td></tr>`,
          )
          .join(''),
      )
    : survey
      ? table(
          ['候选峰 (eV)', '突出度', '参考谱线 · 需复核'],
          survey.peaks
            .map(
              (p) =>
                `<tr><td><button class="link" data-act="locate" data-ev="${p.ev}">${num(p.ev, 5)}</button></td><td>${num(p.prominence, 5)}</td><td>${esc(p.candidates.map((v) => v.element + ' ' + v.line).join('、') || '无匹配')}</td></tr>`,
            )
            .join(''),
        )
      : '<p class="empty-results">尚未执行全谱寻峰或元素定量。</p>'
  return `<div class="panel tablebox"><div class="panelhead"><h3>${detail ? '元素定量' : '候选谱线'}</h3>${spacer}${expand()}</div>${body}</div>`
}
function surveySide(r) {
  const quant = r.analysis.quantify?.record
  return `<div class="block"><h3>全谱分析</h3>
    ${button('survey', '全谱寻峰', 'waves', 'primary')}
    ${button('survey-options', '寻峰条件', 'tune', 'outline')}
    <p class="small">候选匹配只用于粗筛。检查能标与参考来源后再指定元素。</p></div>
    <div class="block"><h3>元素定量</h3>
    ${button('quant', '积分区间与 RSF', 'tune', 'outline')}
    ${quant?.status === 'review_required' ? button('confirm-q', '确认 Q 和因子来源', 'check', 'primary') : ''}
    ${quant ? `<p class="small">有效 RSF 来源　${esc(quant.rsf_source || '未提供')}</p>` : ''}
    <p class="note">勾选 Q 只改变定量范围。缺少有效因子或来源时仅计算面积。确认前不显示原子百分比。</p>
    ${diagnostic(r)}</div>`
}
function comparePanels(r, b) {
  const model = app.doc.comparison
  const valid =
    model?.ids[0] === r.id && model.ids[1] === b.id && !app.jobs.has(r.id) && !app.jobs.has(b.id)
  const v = app.doc.view
  let contents = ''
  if (valid) {
    contents = table(
      ['组分', 'Δ 峰位 (eV)', 'Δ FWHM (eV)', 'Δ 面积', 'Δ 占比 (百分点)'],
      Object.entries(model.data.delta)
        .map(
          ([k, x]) =>
            `<tr><td>${esc(k)}</td><td>${num(x.center, 6)}</td><td>${num(x.fwhm, 6)}</td><td>${num(x.area, 6)}</td><td>${num(x.fraction * 100, 5)}</td></tr>`,
        )
        .join(''),
    )
  } else {
    const qa = r.analysis.quantify?.record,
      qb = b.analysis.quantify?.record
    if (qa?.status === 'confirmed' && qb?.status === 'confirmed') {
      const a = qa.lines.filter((t) => t.q),
        z = qb.lines.filter((t) => t.q)
      const same =
        a.length === z.length &&
        a.every((t) => z.some((u) => t.element === u.element && t.line === u.line))
      contents = same
        ? table(
            ['元素', '原子占比 · ' + r.id, '原子占比 · ' + b.id],
            a
              .map(
                (t) =>
                  `<tr><td>${esc(t.element)}</td><td>${num(t.atomic_percent, 4)}%</td><td>${num(z.find((u) => u.element === t.element).atomic_percent, 4)}%</td></tr>`,
              )
              .join(''),
          )
        : '<p class="empty-results">定量范围不一致，请先复核各自的 Q 和因子来源。</p>'
    } else
      contents = table(
        ['光谱', '样品', '状态', 'RMSE', '偏移 (eV)'],
        [r, b]
          .map(
            (t) =>
              `<tr><td>${compact(t)}</td><td>${esc(t.sample)}</td><td>${status(t)}</td><td>${num(activeFit(t)?.rmse, 7)}</td><td>${num(t.shift, 5)}</td></tr>`,
          )
          .join(''),
      )
  }
  return [
    `<div class="panel tablebox"><div class="panelhead"><h3>${valid ? '拟合变化量 · ' + b.id + ' − ' + r.id : '数值对照'}</h3>${spacer}${expand()}</div>${contents}</div>`,
    `<div class="block"><h3>样品比较</h3>
    <label class="field">参照谱<select id="first">${options(
      r.id,
      app.doc.spectra.filter((t) => t.id !== b.id),
    )}</select></label>
    <label class="field">目标谱<select id="other">${options(
      b.id,
      app.doc.spectra.filter((t) => t.id !== r.id),
    )}</select></label>
    <div class="row even">${button('switch', '交换', 'swap', 'outline')}${button('goto', '查看目标谱', 'expand', 'outline')}</div></div>
    <div class="block"><h3>显示方式</h3><div class="tabs mini">${['overlay', 'stack', 'normalize'].map((d, i) => button(d, ['叠加', '错位', '归一化'][i], '', v.display === d ? 'on' : '')).join('')}</div>
    <p class="small">错位与归一化只用于查看。光标显示对应谱的原始读数。</p></div>
    <div class="block">
    ${button('copy', '套用方案到目标谱', 'tune', 'outline', !peaks(r).length)}
    ${button('confirm-compare', '核对并计算拟合差值', 'compare', 'primary', !app.successful(activeFit(r)) || !app.successful(activeFit(b)))}
    <p class="note">不同样品需要核对采集条件、组分对应及分组。正式拟合能区或单位不兼容时停止比较。</p></div>`,
  ]
}
function detail(r) {
  const v = app.doc.view
  const other = v.page === 'compare' ? app.byId(v.other) : null
  const survey =
    tab === 'survey' ||
    (!tab && ((r.kind === 'survey' && r.latest !== 'fit') || ['survey', 'quantify'].includes(r.latest)))
  const [below, side] = other
    ? comparePanels(r, other)
    : survey
      ? [surveyTable(r), surveySide(r)]
      : [peakTable(r), fitSide(r)]
  const key = other
    ? `<div class="legend">${[r, other].map((t, i) => `<span class="item"><i class="sw" style="--c:var(--${i ? 'second' : 'accent'})"></i>${compact(t)}</span>`).join('')}</div>`
    : activeFit(r) && !app.jobs.has(r.id)
      ? legend()
      : '<span class="small">' +
        r.raw.x.length +
        ' 点 · ' +
        r.raw.energy +
        ' · ' +
        r.raw.unit +
        '</span>'
  return (
    backrow(r, other) +
    `<section class="pad">
    <div class="work ${full ? 'full' : ''}"><section class="panel bigplot">
      <div class="panelhead"><h2>${esc(r.raw.label)}</h2>${other ? '' : status(r)}${spacer}${key}
      ${other ? '' : `<div class="tools">${icons('zoom', 'plus', '放大能区') + icons('out', 'minus', '缩小能区') + icons('reset', 'enter', '恢复全谱')}</div>`}</div>
      ${plotBox(r, other ? 'cmp' : 'detail')}</section>${below}</div>
    <aside class="side">
      ${other ? '' : `<div class="tabs mini modes">${button('region-tab', '窄谱分峰', '', !survey ? 'on' : '') + button('survey-tab', '全谱定量', '', survey ? 'on' : '')}</div>`}
      ${side}</aside></section>`
  )
}
function redrawPeak(key, value) {
  for (const n of $$('[data-field]'))
    if (n.dataset.id === chosen(selected())?.id && n.dataset.field === key) n.value = num(value, 7)
  $$('.derived').forEach((td) => (td.textContent = '—'))
}
function reveal() {
  const row = $('tr.sel'),
    box = $('.tablebox .scroll')
  if (!row || !box) return
  const dy = row.getBoundingClientRect().top - box.getBoundingClientRect().top
  const top = box.querySelector('thead').offsetHeight
  if (dy < top) box.scrollTop += dy - top
  else if (dy + row.offsetHeight > box.clientHeight)
    box.scrollTop += dy + row.offsetHeight - box.clientHeight
}
function render() {
  const d = app.doc,
    v = d?.view
  const page = d ? v.active + '/' + v.page : ''
  const stay = previousPage === page
  if (!stay) {
    adding = false
    full = false
    tab = ''
  }
  if (d && stay && selected() !== renderedSpectrum && selected().latest !== renderedSpectrum?.latest)
    tab = ''
  renderedSpectrum = d ? selected() : null
  previousPage = page
  const keep = ['.pad', '.side', '.tablebox .scroll', '.tiles']
  const scroll = stay ? keep.map((s) => [$(s)?.scrollTop || 0, $(s)?.scrollLeft || 0]) : []
  const state = app.snapshot()
  const title = app.problem || app.message || '本机计算 · 原谱不改写'
  observer.disconnect()
  root.innerHTML =
    toolbar() +
    `<main>${d ? (v.page === 'overview' ? overview(selected()) : detail(selected())) : welcome()}</main>
    <footer class="foot"><span class="notice ${app.problem ? 'issue' : ''}" role="${app.problem ? 'alert' : 'status'}" title="${esc(title)}">${esc(title)}</span>
    ${app.jobs.size ? `<span>正在计算 ${Array.from(app.jobs.keys()).join('、')}</span>` : ''}
    ${app.problem ? icons('dismiss', 'x', '关闭提示') : ''}
    <span class="version">${d ? (state.dirty ? '未保存' : '已保存') + ' · ' + state.version : 'GhostXPS ' + app.engineVersion}</span></footer>`
  if (!d) return
  for (const el of $$('.plot')) {
    const r = app.byId(el.dataset.id)
    const pair = el.dataset.kind === 'cmp' ? app.byId(v.other) : null
    plots.set(
      el,
      graph(r, pair, el.dataset.kind, {
        layers,
        peak: v.peak,
        manual,
        adding,
        display: v.display,
        range: v.range,
        ev: v.ev,
        pending: app.jobs.has(r.id),
        edit: changePeak,
        add: addPeak,
        move: redrawPeak,
        selectPeak: selectPeak,
        changeRange,
        locate: (ev) => app.act('view', { id: r.id, ev }),
      }),
    )
    observer.observe(el)
  }
  scroll.forEach(([top, left], i) => $(keep[i])?.scrollTo(left, top))
  if (focusPeak || v.peak) reveal()
  focusPeak = false
}

function selectedOp(op, p = {}) {
  return app.act(op, { id: selected().id, ...p })
}
function input(label, id, val = '', kind = 'number') {
  return `<label class="field">${label}<input id="${id}" type="${kind}" step="any" aria-label="${label}" value="${esc(val)}"></label>`
}
function modal(title, html, ok, submit, guard = true) {
  dialogToken = guard ? app.resultId : null
  dialogSubmit = submit
  dialog.innerHTML = `<div class="dialog"><div class="panelhead"><h2>${esc(title)}</h2>${spacer}${icons('close', 'x', '关闭')}</div>
  ${html}<p class="note warn" id="dialog-error" role="alert" hidden></p>
  ${ok ? `<div class="actions">${button('close', '取消')}<button type="button" data-apply class="primary">${esc(ok)}</button></div>` : ''}</div>`
  if (!dialog.open) dialog.showModal()
}
const value = (sel) => $(sel).value
function number(sel) {
  const v = $(sel).valueAsNumber
  if (!Number.isFinite(v)) throw Error('请补全有效数值。')
  return v
}
function editor(label, v) {
  return `<label class="field">${label}<textarea id="json" spellcheck="false" aria-label="${label}">${esc(JSON.stringify(v, null, 2))}</textarea></label>`
}
function jsonValue() {
  try {
    return JSON.parse(value('#json'))
  } catch {
    throw Error('JSON 格式有误，请检查引号、括号和逗号。')
  }
}
dialog.addEventListener('click', async (e) => {
  if (!e.target.closest('[data-apply]')) return
  e.preventDefault()
  if (!dialogSubmit) return
  const handler = dialogSubmit
  const submit = dialog.querySelector('[data-apply]'),
    error = $('#dialog-error')
  try {
    if (dialogToken && dialogToken !== app.resultId)
      throw Error('工程已更新。请重新打开参数页，核对最新结果。')
    submit.disabled = true
    error.hidden = true
    const result = await handler()
    if (handler !== dialogSubmit) return
    if (result === null) {
      dialogToken = app.resultId
      throw Error(app.problem || '操作未完成，原工程保留。')
    }
    if (result !== false) dialog.close()
  } catch (e) {
    error.textContent = e.message
    error.hidden = false
  } finally {
    submit.disabled = false
  }
})
dialog.addEventListener('close', () => {
  files = []
  dialogSubmit = null
  dialogToken = null
})
function importBox(append, initial = []) {
  files = initial
  const action = append ? 'append' : 'import'
  modal(
    append ? '追加光谱' : '导入光谱',
    `<p class="small">VAMAS（.vms、.npl）或 Avantage（.vgd）。导入 VGP 时请同时选中全部配套 VGD，文件名须唯一。</p>
    <input type="file" multiple accept=".vgd,.vgp,.vms,.npl" id="inputs" aria-label="光谱文件">
    <div class="small filelist">${files.map((f) => esc(f.name)).join('、')}</div>
    <button type="button" data-act="reset-files" class="link">清空文件选择</button>
    ${input('样品名（可选）', 'sample-name', '', 'text')}
    <p class="small">留空时按文件名分组。同一批属于一个样品时填写共同名称，重复扫描分别保留。</p>
    <label class="field">谱区类型<select id="category"><option value="">按文件中的谱区名</option><option value="region">高分辨窄谱</option><option value="survey">全谱</option></select></label>
    <p class="note">保留原能量轴与单位，不自动荷电校正。绝对能标请核对仪器标定和导出条件。</p>`,
    append ? '追加并显示' : '导入并显示',
    () => {
      if (!files.length) throw Error('请先选择光谱文件。')
      const sample = value('#sample-name').trim(),
        kind = value('#category')
      return app.act(action, { ...(sample ? { sample } : {}), ...(kind ? { kind } : {}) }, files)
    },
  )
}
function layoutDialog(r) {
  const l = app.doc.layouts.find((v) => v.sample === r.sample)
  const rows = app.doc.spectra.filter((t) => t.sample === l.sample)
  modal(
    '管理谱区',
    `<p class="small">${esc(r.sample)} · 共 ${rows.length} 张谱。换出六格后仍可从单谱下拉框打开。</p>
    ${l.slots
      .map(
        (id, i) =>
          `<label class="slot">${i === 0 ? '全谱' : '位置 ' + (i + 1)}<select data-slot="${i}" data-old="${id || ''}"><option value="">留空</option>${options(
            id,
            rows.filter((t) => t.kind === (i ? 'region' : 'survey')),
          )}</select></label>`,
      )
      .join('')}`,
    '应用布局',
    () => app.act('layout', { slots: $$('[data-slot]').map((n) => n.value || null) }),
  )
}
function selectPeak(id) {
  focusPeak = true
  return selectedOp('view', { peak: id })
}
function changeRange(range) {
  return selectedOp('view', { range })
}
function zoom(factor) {
  const r = selected()
  const [l, h] = app.bounds(r),
    [lo, hi] = app.doc.view.range ?? [l, h]
  const span = Math.min(h - l, Math.max((h - l) / 200, (hi - lo) * factor))
  const anchor = app.doc.view.ev ?? (lo + hi) / 2
  const start = clamp(anchor - span / 2, l, h - span)
  return changeRange(span >= h - l ? null : [start, Math.min(h, start + span)])
}
function working(r) {
  // Start edits at the displayed fitted parameters. Preserve constraints and skip derived fields.
  const saved = app.previous(r)
  const config = structuredClone(saved ?? { region: app.bounds(r), background: 'linear', peaks: [] })
  if (!app.jobs.has(r.id) && activeFit(r)?.peaks) {
    config.peaks = config.peaks.map((p) => {
      const real = activeFit(r).peaks.find((q) => q.id === p.id)
      for (const key of ['center', 'height', 'fwhm', 'mix']) {
        if (p.links?.[key] || (key === 'height' && p.links?.area)) delete p[key]
        else if (real && real[key] != null) p[key] = real[key]
      }
      return p
    })
  }
  return config
}
function evaluateConfig(r, config, mode) {
  if (!config.peaks?.length) {
    app.warn('请先指定至少一个组分。')
    return
  }
  adding = false
  full = false
  tab = 'region'
  return app.act('fit', { id: r.id, config: { ...config, mode } })
}
async function changePeak(id, key, val) {
  const r = selected(),
    config = working(r)
  const p = config.peaks.find((v) => v.id === id)
  if (!p) return
  if (key === 'fixed')
    p.fixed = val
      ? [...new Set([...(p.fixed || []), 'center'])]
      : (p.fixed || []).filter((s) => s !== 'center')
  else if (key === 'group') {
    if (val.trim()) p.group = val.trim()
    else delete p.group
  } else if (key === 'shape') {
    p.shape = val
    if (val.startsWith('gl_')) p.mix ??= 30
    else {
      delete p.mix
      if (p.fixed) p.fixed = p.fixed.filter((k) => k !== 'mix')
      if (p.bounds) delete p.bounds.mix
      if (p.links) delete p.links.mix
    }
  } else {
    if (!Number.isFinite(val)) return app.warn('请输入有效数值。')
    p[key] = val
  }
  const answer = await evaluateConfig(r, config, 'fixed')
  if (answer && app.doc.view.active === r.id) await selectPeak(id)
}
async function addPeak(center, height, fwhm) {
  const r = selected(),
    config = working(r)
  let n = 1
  while (config.peaks.some((p) => p.id === 'P' + n)) n++
  const id = 'P' + n
  config.peaks.push({
    id,
    center: +center.toFixed(7),
    height: +height.toPrecision(9),
    fwhm: +fwhm.toPrecision(9),
    shape: 'gaussian',
  })
  const answer = await evaluateConfig(r, config, 'preview')
  if (answer && app.doc.view.active === r.id) await selectPeak(id)
}
function addDialog(r) {
  const cfg = working(r)
  let n = 1
  while (cfg.peaks.some((p) => p.id === 'P' + n)) n++
  const [lo, hi] = cfg.region
  modal(
    '添加初始组分',
    `<p class="small">${compact(r)} · ${num(lo, 5)} – ${num(hi, 5)} eV</p>
    <div class="fields">${input('峰编号', 'pid', 'P' + n, 'text')}
    <label>峰型<select id="new-shape">${Object.entries(fitShapes)
      .map(([k, label]) => option(k, label))
      .join('')}</select></label>
    ${input('初始峰位 (eV)', 'center')}${input('初始峰高 (' + r.raw.unit + ')', 'height')}
    ${input('初始半高宽 (eV)', 'width')}${input('混合比例 (%)', 'mix', 30)}</div>
    <p class="small">混合比例仅用于 GL 峰型。添加后先预览，确认全部初值后再优化。</p>`,
    '添加并预览',
    () => {
      const shape = value('#new-shape')
      cfg.peaks.push({
        id: value('#pid').trim(),
        shape,
        center: number('#center'),
        height: number('#height'),
        fwhm: number('#width'),
        ...(shape.startsWith('gl_') ? { mix: number('#mix') } : {}),
      })
      return evaluateConfig(r, cfg, 'preview')
    },
  )
}
function configDialog(r) {
  const cfg = working(r)
  cfg.mode = 'optimize'
  modal(
    '分峰参数',
    `<p class="small">${compact(r)} · ${r.raw.energy}，峰高单位 ${r.raw.unit}。输入初值，或在图上用「加峰」。</p>
    <div class="note">region 为校正后能区。每个峰填写 id、shape、center、height、fwhm。可用 gaussian、lorentzian、gl_sum、gl_product，后两种另填 mix。mode 选 optimize、fixed 或 preview。</div>
    ${editor('拟合参数 JSON', cfg)}
    <p class="small">支持 fixed、bounds、links 和 group。固定值与联动量不能冲突。优化收敛后仍须检查残差与组分归属。</p>`,
    '应用并计算',
    () => {
      const config = jsonValue()
      if (!Array.isArray(config?.peaks) || !config.peaks.length)
        throw Error('请先输入初始组分，或关闭后在图上加峰。')
      return app.act('fit', { id: r.id, config })
    },
  )
}
function linkDialog(r) {
  const p = chosen(r)
  if (!p) return
  const other = peaks(r).filter((t) => t.id !== p.id)
  const cfg = working(r),
    target = cfg.peaks.find((t) => t.id === p.id)
  modal(
    '峰间约束 · ' + p.id,
    `<p class="small">关联字段由引擎在每轮优化时计算。面积比例按全峰面积约束，解除后需复核初值。</p>
    <div class="fields"><label>参照峰<select id="ref-peak">${other.map((t) => option(t.id, t.id)).join('')}</select></label>
    <label>约束类型<select id="relation"><option value="center">峰位差 (eV)</option><option value="fwhm">共享峰宽</option><option value="area">面积比例</option><option value="clear">解除全部联动</option></select></label></div>
    ${input('偏移或比例', 'relative', other.length ? num(p.center - other[0].center, 7) : 0)}
    <pre>${esc(JSON.stringify(p.links ?? {}, null, 2))}</pre>`,
    '应用约束',
    () => {
      const kind = value('#relation'),
        to = value('#ref-peak')
      if (kind === 'clear') {
        delete target.links
        for (const k of ['center', 'height', 'fwhm', 'mix']) if (Number.isFinite(p[k])) target[k] = p[k]
      } else {
        if (!to) throw Error('至少需要两个组分。')
        target.links ??= {}
        const field = kind === 'area' ? 'height' : kind
        if (target.fixed?.includes(field)) throw Error('请先解除对应参数的固定。')
        target.links[kind] = {
          to,
          ...(kind === 'area'
            ? { ratio: number('#relative') }
            : kind === 'center'
              ? { offset: number('#relative') }
              : {}),
        }
        delete target[field]
      }
      return evaluateConfig(r, cfg, 'fixed')
    },
  )
}
function shiftDialog(r) {
  modal(
    '荷电校正',
    `<p class="note">输入相对于原始能量轴的总偏移。设为 0 恢复原轴。已有拟合、积分区间和初值随轴移动，旧定量确认失效。</p>
    ${input('总偏移 (eV)', 'offset', r.shift)}
    <div class="picklist">${app.doc.spectra
      .filter((t) => t.sample === r.sample)
      .map(
        (t) =>
          `<label><input data-adjust="${t.id}" type="checkbox" ${checked(t === r)}>${compact(t)}</label>`,
      )
      .join('')}</div>`,
    '确认校正',
    () => {
      return app.act('calibrate', {
        ids: $$('[data-adjust]:checked').map((n) => n.dataset.adjust),
        offset: number('#offset'),
      })
    },
  )
}

function analyzeDialog(r, op) {
  const quant = op === 'quantify'
  const initial = structuredClone(
    r.analysis[op]?.record.parameters ??
      (quant
        ? {
            background: 'linear',
            rsf_source: '',
            lines: [{ element: '', line: '', q: true, region: app.bounds(r), rsf: null }],
          }
        : { distance: 3, smooth: 0.65, tolerance: 2 }),
  )
  delete initial.confirm
  modal(
    quant ? '元素定量' : '全谱寻峰条件',
    `<p class="note">${
      quant
        ? '按研究者指定的谱线和能区积分。填写 element、line、region、q、rsf 和 rsf_source。有效因子未知时保留 null。定量前请核对采集和校正条件。'
        : '间距、平滑、容差单位均为 eV。非等距轴需指定 smooth 为 0。可增填 prominence（原强度单位）。'
    }</p>
    ${editor('操作参数 JSON', initial)}`,
    '计算并核对',
    () => {
      const config = jsonValue()
      if (!config || config.id || config.ids || config.confirm) throw Error('仅填写本谱的计算条件。')
      return app.act(op, { ...config, id: r.id })
    },
  )
}
function compareDialog(r, copy = false) {
  const other = app.doc.spectra.filter((t) => t.id !== r.id)
  modal(
    copy ? '复用初始方案' : '比较样品',
    `<p>${compact(r)} · ${esc(r.sample)}</p>
    <label class="field">目标谱<select id="target">${options(app.doc.view.other, other)}</select></label>
    <p class="note">${copy ? '目标谱的分峰参数将替换为来源初值。原谱和校正保留，目标谱需要独立拟合，可撤销。' : '先查看谱图，核对采集条件与组分对应后才能计算拟合差值。'}</p>`,
    copy ? '复制并预览' : '查看对照',
    () =>
      copy
        ? app.act('copy', { from: r.id, id: value('#target') })
        : app.act('compare', { ids: [r.id, value('#target')] }),
  )
}
function referenceDialog() {
  function open(p = { element: 'C', line: '1s', detail: true }, data) {
    modal(
      '离线 XPS 参考库',
      `<p class="small">条目范围有限，仅供候选核对。反查时指定 energy（BE 或 KE）、ev 和 tolerance。</p>
      ${editor('查询条件 JSON', p)}
      ${
        data
          ? `<p class="small">当前页 ${data.rows.length} 条 · 共 ${data.total} 条</p>
      <pre>${esc(JSON.stringify(data, null, 2))}</pre>`
          : ''
      }`,
      '查询',
      async () => {
        const query = jsonValue()
        const reply = await app.act('reference', query)
        if (!reply) return null
        open(query, app.reference)
        return false
      },
      false,
    )
  }
  open()
}
function detailDialog(r) {
  const detail = {
    ...app.summary(r),
    file: r.name,
    source: r.raw.meta,
    engine: app.engineVersion,
    results: Object.fromEntries(Object.entries(r.analysis).map(([op, a]) => [op, a.record])),
  }
  modal(
    '谱信息与诊断',
    `<p class="note">绝对能标须独立核对。现有结果未证明与 Avantage 的背景、分峰或定量等效。面积比例不能直接作为化学价态含量。</p>
    ${diagnostic(r)}<pre>${esc(JSON.stringify(detail, null, 2))}</pre>`,
  )
}
function operate(action, element) {
  const r = app.doc && selected(),
    v = app.doc?.view
  switch (action) {
    case 'reset-files':
      files = []
      $('#inputs').value = ''
      $('.filelist').textContent = ''
      return
    case 'import':
      return importBox(false)
    case 'open':
      return $('#open-file').click()
    case 'append':
      return importBox(true)
    case 'reference':
      return referenceDialog()
    case 'close':
      return dialog.close()
    case 'dismiss':
      return app.warn('')
    case 'info':
      return detailDialog(r)
    case 'save':
      return app.act('save')
    case 'export':
      return modal(
        '导出当前光谱',
        `<p>${compact(r)} · 导出文件不会保存工程。</p>
      <label class="field">格式<select id="format"><option value="json">JSON · 派生结果</option><option value="png">PNG · 谱图</option></select></label>
      <label class="field">结果<select id="section">${['inspect', ...Object.keys(r.analysis)].map((k) => option(k, { inspect: '原谱', fit: '分峰拟合', survey: '全谱候选', quantify: '元素定量' }[k], r.latest)).join('')}</select></label>`,
        '选择保存位置',
        () => selectedOp('export', { format: value('#format'), section: value('#section') }),
      )
    case 'overview':
      return selectedOp('view', { page: 'overview' })
    case 'detail':
      return selectedOp('view')
    case 'select':
      return app.act('view', { id: element.dataset.id })
    case 'manage':
      return layoutDialog(r)
    case 'pair':
      return compareDialog(r)
    case 'copy':
      return compareDialog(r, true)
    case 'goto':
      return app.act('view', { id: v.other })
    case 'switch':
      return app.act('compare', { ids: [v.other, r.id] })
    case 'overlay':
    case 'stack':
    case 'normalize':
      return selectedOp('view', { page: 'compare', display: action, other: v.other })
    case 'confirm-compare':
      return modal(
        '核对可比性',
        `<p>${compact(r)} → ${compact(app.byId(v.other))}</p><p>请核对能区、能量类型、单位、采集条件、背景设置和组分映射。缺失的仪器条件需要人工核对。差值方向为目标减参照。</p>`,
        '已核对，计算差值',
        () => app.act('compare', { ids: [r.id, v.other], confirmed: true }),
      )
    case 'manual':
      manual = !manual
      if (manual) {
        layers.components = true
        adding = false
        full = false
      }
      break
    case 'expand':
      full = !full
      break
    case 'add':
      adding = !adding
      full = false
      break
    case 'delete': {
      const cfg = working(r),
        p = chosen(r)
      cfg.peaks = cfg.peaks.filter((t) => t.id !== p.id)
      if (!cfg.peaks.length)
        return modal(
          '移除最后一个组分',
          '<p>清空本谱分峰方案和结果，保留原谱与校正。可撤销。</p>',
          '清空分峰',
          () => selectedOp('clear_fit'),
        )
      return evaluateConfig(r, cfg, 'preview')
    }
    case 'fit':
    case 'fixed':
    case 'preview':
      return evaluateConfig(r, working(r), action === 'fit' ? 'optimize' : action)
    case 'stop':
      return selectedOp('stop')
    case 'undo':
      return selectedOp('undo')
    case 'accept':
      return selectedOp('accept', { resultId: app.resultId })
    case 'survey':
      return selectedOp('survey', r.analysis.survey?.record.parameters ?? {})
    case 'survey-options':
      return analyzeDialog(r, 'survey')
    case 'quant':
      return analyzeDialog(r, 'quantify')
    case 'confirm-q': {
      const a = r.analysis.quantify.record
      return modal(
        '确认定量条件',
        `<p>${esc(a.rsf_source)}</p><pre>${esc(JSON.stringify(a.lines, null, 2))}</pre>
        <p class="note">请核对各谱线、积分区间、有效灵敏度因子及其适用条件。</p>`,
        '已核对，计算原子百分比',
        () => selectedOp('quantify', { confirm: a.confirmation }),
      )
    }
    case 'initial':
      return addDialog(r)
    case 'config':
      return configDialog(r)
    case 'links':
      return linkDialog(r)
    case 'shift':
      return shiftDialog(r)
    case 'region-tab':
      tab = 'region'
      break
    case 'survey-tab':
      tab = 'survey'
      adding = false
      break
    case 'locate':
      return selectedOp('view', { ev: +element.dataset.ev })
    case 'zoom':
      return zoom(0.65)
    case 'out':
      return zoom(1.5)
    case 'reset':
      return changeRange(null)
    case 'layer': {
      const key = element.dataset.key
      if (!r.analysis.fit && key === 'raw') return app.warn('请保留原谱。')
      layers[key] = !layers[key]
      if (!layers.raw && !layers.components && !layers.envelope && !layers.background) layers.raw = true
      break
    }
    default:
      return
  }
  refresh()
}
document.addEventListener('click', (e) => {
  const button = e.target.closest('[data-act]')
  if (button) return operate(button.dataset.act, button)
  const peak = e.target.closest('[data-peak]')
  if (peak && !e.target.closest('input,select')) selectPeak(peak.dataset.peak)
})
document.addEventListener('keydown', (e) => {
  if (dialog.open || !app.doc) return
  if (e.key === 'Escape') {
    if (adding) {
      adding = false
      refresh()
    } else if (full) {
      full = false
      refresh()
    } else operate('overview')
    return
  }
  if (e.target.closest('input,select,textarea')) return
  if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('[role=button]')) {
    e.preventDefault()
    if (e.target.dataset.peak) selectPeak(e.target.dataset.peak)
    else operate(e.target.dataset.act, e.target)
  }
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    const pages = ['overview', 'detail', ...(app.doc.spectra.length > 1 ? ['compare'] : [])]
    const page =
      pages[
        (pages.indexOf(app.doc.view.page) + (e.key === 'ArrowRight' ? 1 : pages.length - 1)) %
          pages.length
      ]
    if (page === 'compare') operate('pair')
    else selectedOp('view', { page })
  }
})
document.addEventListener('change', (e) => {
  const el = e.target
  if (el.id === 'open-file') {
    if (el.files.length) app.act('open', {}, [el.files[0]])
    el.value = ''
    return
  }
  if (el.id === 'inputs') {
    const list = Array.from(el.files)
    if (list.length) {
      files = [...files, ...list]
      $('.filelist').textContent = files.map((f) => f.name).join('、')
    }
    return
  }
  if (el.hasAttribute('data-slot')) {
    const other = $$('[data-slot]').find((n) => n !== el && el.value && n.value === el.value)
    if (other) {
      other.value = el.dataset.old
      other.dataset.old = other.value
    }
    el.dataset.old = el.value
    return
  }
  if (!app.doc || dialog.open) return
  const r = selected()
  if (el.id === 'spectrum') return app.act('view', { id: el.value })
  if (el.id === 'first' || el.id === 'other')
    return app.act('compare', { ids: [value('#first'), value('#other')] })
  if (el.id === 'sample') {
    const label = app.doc.layouts[+el.value].sample
    return app.act('view', { id: app.doc.spectra.find((t) => t.sample === label).id, page: 'overview' })
  }
  if (el.id === 'background') return evaluateConfig(r, { ...working(r), background: el.value }, 'fixed')
  if (el.id === 'shape') return changePeak(chosen(r).id, 'shape', el.value)
  if (el.dataset.field)
    return changePeak(
      el.dataset.id,
      el.dataset.field,
      el.type === 'checkbox' ? el.checked : el.type === 'number' ? el.valueAsNumber : el.value,
    )
  if (el.dataset.q !== undefined) {
    const cfg = structuredClone(r.analysis.quantify.record.parameters)
    delete cfg.confirm
    cfg.lines[+el.dataset.q].q = el.checked
    return selectedOp('quantify', cfg)
  }
})
root.addEventListener('dragover', (e) => e.preventDefault())
root.addEventListener('drop', (e) => {
  e.preventDefault()
  const list = Array.from(e.dataTransfer.files)
  if (!list.length || dialog.open) return
  if (list.length === 1 && list[0].name.endsWith('.gxps.json')) app.act('open', {}, list)
  else importBox(!!app.doc, list)
})
document.fonts.addEventListener('loadingdone', redraw)
window.addEventListener('pagehide', app.close)
bridge.attach({
  snapshot: app.snapshot,
  execute: app.execute,
  saved: app.saved,
  appearanceChanged: redraw,
})
render()
