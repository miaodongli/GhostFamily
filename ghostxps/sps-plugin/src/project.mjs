// This module is the single owner of the open project. No model, network or disk API.
export function createWorkspace(bridge, refresh) {
  const engine = '0.1.0'
  let doc = null,
    name = '未命名 XPS 工程',
    dirty = false,
    version = 0
  let resultId = crypto.randomUUID(),
    message = '',
    problem = '',
    epoch = 0
  const jobs = new Map(),
    history = new Map()
  let comparing, reference
  const copy = structuredClone
  const finite = Number.isFinite
  const object = (a) => a && typeof a === 'object' && !Array.isArray(a)
  const ok = (summary) => ({ ok: true, code: 'ok', summary, version, resultId })
  function fail(text, code = 'invalid_parameters') {
    throw Object.assign(Error(text), { code })
  }
  function need(condition, text, code) {
    if (!condition) fail(text, code)
  }
  function current(condition) {
    need(condition, '工程或输入已更新，请重新读取当前结果。', 'stale')
  }
  function fields(p, allowed) {
    need(object(p), '操作参数应为对象。')
    const keys = allowed.split(' ')
    for (const key of Object.keys(p)) need(keys.includes(key), '未知参数 ' + key.slice(0, 60))
  }
  function byId(id, d = doc) {
    const r = d?.spectra.find((r) => r.id === (id ?? d.view.active))
    need(r, '请先导入并选择有效谱 ID。')
    return r
  }
  function targets(p) {
    need(!(p.id != null && p.ids != null), 'id 和 ids 不可同时指定。')
    const ids = p.ids ?? [p.id ?? doc.view.active]
    need(
      Array.isArray(ids) &&
        ids.length &&
        new Set(ids).size === ids.length &&
        ids.every((id) => typeof id === 'string'),
      '谱 ID 数组不能为空或重复。',
    )
    return ids.map((id) => byId(id))
  }
  const bounds = (r) => [
    Math.min(r.raw.x[0], r.raw.x.at(-1)) + r.shift,
    Math.max(r.raw.x[0], r.raw.x.at(-1)) + r.shift,
  ]
  const rangeOK = (a) => Array.isArray(a) && a.length === 2 && a.every(finite) && a[0] !== a[1]
  const textOK = (a) => typeof a === 'string' && !!a.trim() && a.length <= 200
  const successful = (rec) => ['fixed', 'converged'].includes(rec?.status)
  function snapshot() {
    const active = doc && byId()
    const info = active
      ? `${doc.spectra.length} 张谱 · ${active.id} ${active.raw.label.slice(0, 48)} · ${active.latest || '原谱'} · ${active.analysis[active.latest]?.record.status || '未计算'}`
      : '尚未导入 XPS 光谱'
    return {
      name,
      dirty,
      version,
      current:
        info +
        (jobs.size ? ' · 运行中 ' + [...jobs.keys()].join('、').slice(0, 60) : '') +
        ' · ' +
        resultId,
    }
  }
  function update(detail, actor, markDirty = true) {
    version++
    resultId = crypto.randomUUID()
    if (markDirty) dirty = true
    if (actor === 'human') bridge.changed(detail.slice(0, 300), true)
    else bridge.state()
    refresh()
  }
  function select(id, page = 'detail') {
    const v = doc.view
    if (v.active !== id) {
      v.peak = null
      v.range = null
      v.ev = null
    }
    v.active = id
    v.page = page
    if (v.other === id) v.other = null
  }
  function validateRaw(raw) {
    need(
      object(raw) &&
        /^[\da-f]{20}$/.test(raw.id) &&
        textOK(raw.label) &&
        ['BE', 'KE'].includes(raw.energy) &&
        ['counts', 'cps', 'a.u.'].includes(raw.unit) &&
        object(raw.meta) &&
        /^[\da-f]{64}$/.test(raw.meta.file_sha256) &&
        Array.isArray(raw.x) &&
        raw.x.length >= 2 &&
        Array.isArray(raw.y) &&
        raw.x.length === raw.y.length &&
        raw.y.every(finite),
      '谱文件的来源、坐标或单位无效。',
    )
    const sign = Math.sign(raw.x[1] - raw.x[0])
    need(
      sign && raw.x.every((x, i) => finite(x) && (!i || (x - raw.x[i - 1]) * sign > 0)),
      '能量轴必须严格单调。',
    )
  }
  function validateResult(r, op, answer) {
    const { record: a, curves: c } = answer
    need(
      object(a) &&
        a.engine === engine &&
        a.operation === op &&
        a.spectrum_id === r.raw.id &&
        a.offset_ev === r.shift &&
        a.unit === r.raw.unit &&
        a.energy === r.raw.energy &&
        a.points === r.raw.x.length &&
        object(a.parameters) &&
        /^[\da-f]{24}$/.test(a.result_id),
      '计算结果和原谱不一致。',
    )
    if (op === 'fit') {
      need(
        ['draft', 'fixed', 'converged', 'not_converged'].includes(a.status) &&
          rangeOK(a.region) &&
          object(c) &&
          Array.isArray(c.x) &&
          c.x.length >= 3 &&
          object(c.components) &&
          Array.isArray(a.parameters.peaks),
        '拟合曲线不完整。',
      )
      const peaks = a.status === 'draft' ? a.parameters.peaks : a.peaks
      const coords = r.raw.x.map((x) => x + r.shift).filter((x) => x >= a.region[0] && x <= a.region[1])
      need(
        Array.isArray(peaks) &&
          peaks.length &&
          coords.length === c.x.length &&
          coords.every((x, i) => x === c.x[i]) &&
          [c.background, c.envelope, c.residual, ...peaks.map((p) => c.components[p.id])].every(
            (v) => Array.isArray(v) && v.length === c.x.length && v.every(finite),
          ),
        '拟合点和能区不匹配。',
      )
      need(
        peaks.every((p) => textOK(p.id)) &&
          (a.status === 'draft' ||
            (finite(a.rmse) &&
              peaks.every(
                (p) =>
                  [p.center, p.height, p.fwhm, p.area].every(finite) &&
                  p.fwhm > 0 &&
                  (p.fraction === null || finite(p.fraction)),
              ))),
        '拟合参数无效。',
      )
    } else if (op === 'survey')
      need(
        Array.isArray(a.peaks) && a.peaks.every((x) => finite(x.ev) && Array.isArray(x.candidates)),
        '全谱候选无效。',
      )
    else
      need(
        op === 'quantify' &&
          Array.isArray(a.lines) &&
          a.lines.every((x) => typeof x.q === 'boolean') &&
          ['area_only', 'confirmed', 'review_required'].includes(a.status),
        '定量记录无效。',
      )
  }
  function validate(d) {
    need(
      object(d) &&
        Array.isArray(d.spectra) &&
        d.spectra.length &&
        Array.isArray(d.layouts) &&
        object(d.view),
      '工程内容不完整。',
    )
    const ids = new Set()
    for (const r of d.spectra) {
      need(
        /^X[1-9]\d*$/.test(r.id) &&
          !ids.has(r.id) &&
          textOK(r.sample) &&
          typeof r.name === 'string' &&
          ['survey', 'region'].includes(r.kind) &&
          finite(r.shift) &&
          Number.isSafeInteger(r.revision) &&
          r.revision >= 0 &&
          object(r.analysis) &&
          (!r.latest || Object.hasOwn(r.analysis, r.latest)),
        '工程中有无效谱区或版本。',
      )
      ids.add(r.id)
      validateRaw(r.raw)
      for (const [op, answer] of Object.entries(r.analysis)) validateResult(r, op, answer)
      if (r.reviewed) need(successful(r.analysis.fit?.record), '只有正式拟合才能标为已复核。')
    }
    const samples = new Set(d.spectra.map((r) => r.sample))
    need(d.layouts.length === samples.size, '样品布局缺失。')
    for (const layout of d.layouts) {
      need(samples.delete(layout.sample), '重复或无效的样品布局。')
      validateSlots(d, layout.sample, layout.slots)
    }
    const v = d.view
    need(
      ids.has(v.active) &&
        (!v.other || ids.has(v.other)) &&
        (!v.range || rangeOK(v.range)) &&
        (v.ev == null || finite(v.ev)) &&
        ['overview', 'detail', 'compare'].includes(v.page) &&
        ['overlay', 'stack', 'normalize'].includes(v.display) &&
        (v.page !== 'compare' || (v.other && v.active !== v.other)),
      '视图引用失效。',
    )
    if (d.comparison) {
      const c = d.comparison
      need(
        c.ids?.length === 2 &&
          c.ids.every((id, i) => byId(id, d).revision === c.versions[i]) &&
          object(c.data?.delta),
        '比较结果与谱版本不符。',
      )
    }
  }
  function validateSlots(d, sample, slots) {
    need(
      Array.isArray(slots) &&
        slots.length === 6 &&
        new Set(slots.filter(Boolean)).size === slots.filter(Boolean).length &&
        slots.every(
          (id, i) =>
            id === null ||
            (byId(id, d).sample === sample && byId(id, d).kind === (i === 0 ? 'survey' : 'region')),
        ),
      '请按全谱与窄谱分配六格，每份谱只显示一次。',
    )
  }
  async function digest(d) {
    const bytes = new TextEncoder().encode(JSON.stringify(d))
    const hash = await crypto.subtle.digest('SHA-256', bytes)
    return Array.from(new Uint8Array(hash), (v) => v.toString(16).padStart(2, '0')).join('')
  }
  async function worker(c, p, files = [], signal) {
    c.signal.throwIfAborted()
    const out = await c.run({ payload: JSON.stringify(p) }, files, signal)
    c.signal.throwIfAborted()
    signal?.throwIfAborted()
    if (out?.failure) fail(out.failure.message, out.failure.code)
    need(
      out?.engine === engine && typeof out.payload === 'string',
      '引擎版本不符或计算响应不完整。',
      'engine',
    )
    return JSON.parse(out.payload)
  }
  function abortAll() {
    epoch++
    for (const job of jobs.values()) job.ctrl.abort()
    jobs.clear()
    comparing?.abort()
    comparing = undefined
    history.clear()
  }
  async function load(op, p, c) {
    const start = resultId
    const files = c.files ?? []
    need(
      files.length && files.reduce((s, f) => s + f.size, 0) <= 100000000,
      '请选择文件，单次至多 100 MB。',
    )
    let next,
      title = '未命名 XPS 工程'
    if (op === 'open') {
      fields(p, '')
      need(files.length === 1, '请单独选择一份 .gxps.json 工程。')
      const file = JSON.parse(await files[0].text())
      need(
        file?.format === 'ghostxps' &&
          file.schema === 1 &&
          file.engine === engine &&
          file.checksum === (await digest(file.document)),
        '工程格式、版本或完整性校验失败。',
      )
      next = file.document
      title = files[0].name
    } else {
      fields(p, 'sample kind select')
      need(!('sample' in p) || textOK(p.sample), '请指定有效样品名。')
      need(!('kind' in p) || ['survey', 'region'].includes(p.kind), '谱类型应为 survey 或 region。')
      if (p.select !== undefined)
        need(
          Array.isArray(p.select) &&
            p.select.length &&
            new Set(p.select).size === p.select.length &&
            p.select.every((n) => Number.isInteger(n) && n > 0),
          '谱序号从 1 开始，不可重复。',
        )
      need(
        files.every((f) => /\.(vgd|vgp|vms|npl)$/i.test(f.name)),
        '只接受 VGD、VGP 和 VAMAS (.vms/.npl)。',
      )
      const { rows } = await worker(c, { cmd: 'import' }, files)
      current(start === resultId)
      if (op === 'append') {
        need(doc, '请先创建工程。')
        next = { ...doc, spectra: [...doc.spectra], layouts: copy(doc.layouts), view: { ...doc.view } }
        title = name
      } else next = { spectra: [], layouts: [], comparison: null }
      if (p.select)
        for (const i of new Set(rows.map((v) => v.file))) {
          need(
            p.select.every((n) => rows.some((v) => v.file === i && v.raw.meta.ordinal === n)),
            '指定的扫描序号不存在。',
          )
        }
      const first = next.spectra.length
      for (const { file, raw } of rows) {
        if (p.select && !p.select.includes(raw.meta.ordinal)) continue
        const input = files[file].name
        const sample = p.sample?.trim() || input.slice(0, 180)
        const kind = p.kind ?? (/survey|wide scan|全谱/i.test(raw.label) ? 'survey' : 'region')
        const id = 'X' + (next.spectra.length + 1)
        const row = {
          id,
          sample,
          name: input,
          kind,
          raw,
          shift: 0,
          revision: 0,
          analysis: {},
          latest: null,
          reviewed: false,
        }
        next.spectra.push(row)
        let layout = next.layouts.find((v) => v.sample === sample)
        if (!layout) {
          layout = { sample, slots: Array(6).fill(null) }
          next.layouts.push(layout)
        }
        const index = layout.slots.findIndex((val, i) => !val && (kind === 'survey' ? i === 0 : i > 0))
        if (index !== -1) layout.slots[index] = id
      }
      need(next.spectra.length > first, '没有选中的谱区。')
      next.view = {
        active: next.spectra[first].id,
        other: null,
        page: next.spectra.length - first > 1 ? 'overview' : 'detail',
        peak: null,
        ev: null,
        range: null,
        display: 'overlay',
      }
    }
    validate(next)
    c.signal.throwIfAborted()
    current(start === resultId)
    if (op !== 'append') abortAll()
    doc = next
    name = title
    dirty = op !== 'open'
    const row = byId()
    const info = `${op === 'open' ? '已重开' : '已导入'} · 共 ${doc.spectra.length} 张谱 · 当前 ${row.id} ${row.raw.label} · ${row.raw.energy} (eV) · ${row.raw.unit}`
    update(info, c.actor, false)
    return ok(info)
  }
  function display(p) {
    fields(p, 'id page other display ev range peak')
    const row = byId(p.id)
    const page = p.page ?? 'detail'
    need(['overview', 'detail', 'compare'].includes(page), '请选择六格、单谱或比较视图。')
    const v = { ...doc.view, page, active: row.id }
    if (v.active !== doc.view.active)
      Object.assign(v, { range: null, peak: null, ev: null, other: null })
    if ('display' in p) {
      need(['overlay', 'stack', 'normalize'].includes(p.display), '无效显示方式。')
      v.display = p.display
    }
    if (page === 'compare') {
      const other = byId(p.other ?? v.other ?? doc.spectra.find((r) => r.id !== row.id)?.id)
      need(
        other.id !== row.id && other.raw.energy === row.raw.energy && other.raw.unit === row.raw.unit,
        '请选择同一能量类型、同一强度单位的两张谱。',
      )
      v.other = other.id
    }
    const [lo, hi] = bounds(row)
    if ('range' in p) {
      need(
        p.range === null ||
          (rangeOK(p.range) && Math.min(...p.range) >= lo && Math.max(...p.range) <= hi),
        '请核对查看能区。',
      )
      v.range = p.range === null ? null : [...p.range].sort((a, b) => a - b)
    }
    if ('ev' in p) {
      need(p.ev === null || (finite(p.ev) && p.ev >= lo && p.ev <= hi), '定位坐标超出能量轴。')
      v.ev = p.ev
      v.peak = null
    }
    if ('peak' in p) {
      const a = row.analysis.fit?.record
      const peak = (a?.peaks ?? a?.parameters.peaks)?.find((k) => k.id === p.peak)
      need(peak, '请指定已有的峰 ID。')
      v.peak = peak.id
      v.ev = peak.center ?? null
    }
    if (v.range && v.ev != null && (v.ev < v.range[0] || v.ev > v.range[1])) {
      if ('peak' in p || 'ev' in p) v.range = null
      else {
        v.ev = null
        v.peak = null
      }
    }
    doc.view = v
    refresh()
    return ok('当前 ' + row.id + ' · ' + row.raw.label + (v.peak ? ' · ' + v.peak : ''))
  }

  function remember(row) {
    const list = history.get(row.id) ?? []
    list.push(row)
    if (list.length > 20) list.shift()
    history.set(row.id, list)
  }
  function previous(row) {
    return jobs.get(row.id)?.config ?? row.analysis.fit?.record.parameters
  }
  function fitOptions(row, p) {
    const base = previous(row)
    const cfg = { region: bounds(row), background: 'linear', ...base, ...p, mode: p.mode ?? 'optimize' }
    need(
      rangeOK(cfg.region) && Array.isArray(cfg.peaks) && cfg.peaks.length > 0,
      '请指定能区与研究者给出的初始峰。',
    )
    need(
      cfg.peaks.length <= 100 &&
        cfg.peaks.every((k) => object(k) && textOK(k.id) && !/[\u0000-\u001f]/.test(k.id)),
      '给每个峰填写非空且唯一的 id，至多 100 个峰。',
    )
    need(['fixed', 'optimize', 'preview'].includes(cfg.mode), '请选择 preview、fixed 或 optimize。')
    return cfg
  }
  function translate(op, cfg, delta) {
    const out = copy(cfg)
    const move = (a) => a.map((x) => x + delta)
    if (op === 'fit') {
      out.region = move(out.region)
      for (const p of out.peaks) {
        if (finite(p.center)) p.center += delta
        if (p.bounds?.center) p.bounds.center = move(p.bounds.center)
        const link = p.links?.center
        if (link) link.offset = (link.offset ?? 0) + delta * (1 - (link.ratio ?? 1))
      }
    } else if (op === 'quantify') {
      delete out.confirm
      for (const line of out.lines) if (rangeOK(line.region)) line.region = move(line.region)
    }
    return out
  }
  function plan(row, op, p) {
    const base = jobs.get(row.id)
    if (op === 'calibrate') {
      const [a, b] = bounds({ ...row, shift: 0 })
      const ref = 'observed' in p || 'target' in p
      need(
        !ref ||
          (!('offset' in p) &&
            finite(p.observed) &&
            finite(p.target) &&
            p.observed >= a &&
            p.observed <= b),
        '请给出原谱范围内的参照峰和目标值，或单独指定总偏移。',
      )
      const shift = ref ? p.target - p.observed : p.offset
      need(finite(shift), '请输入有效的总偏移 eV。')
      const configs = Object.fromEntries(
        Object.entries(row.analysis).map(([key, r]) => [key, r.record.parameters]),
      )
      if (base) Object.assign(configs, base.configs)
      return {
        row,
        shift,
        latest: base?.latest ?? row.latest,
        configs: Object.fromEntries(
          Object.entries(configs).map(([k, v]) => [
            k,
            translate(k, v, shift - (base?.shift ?? row.shift)),
          ]),
        ),
      }
    }
    const cfg = op === 'fit' ? fitOptions(row, p) : copy(p)
    if (op === 'quantify' && 'confirm' in cfg) {
      const old = row.analysis.quantify?.record
      need(
        Object.keys(cfg).length === 1 &&
          old?.status === 'review_required' &&
          old.confirmation === cfg.confirm,
        '定量方案已变化，或缺少适用因子。先复查本次面积和 Q。',
        'stale_confirmation',
      )
      Object.assign(cfg, old.parameters)
    }
    return { row, shift: row.shift, latest: op, configs: { [op]: cfg } }
  }
  function item(row, op) {
    return { raw: row.raw, shift: row.shift, result: row.analysis[op] }
  }
  async function compare(ids, c, confirmed = true) {
    need(ids?.length === 2 && ids[0] !== ids[1], '比较需要两张不同的谱。')
    const rows = ids.map((id) => byId(id))
    need(
      rows[0].raw.energy === rows[1].raw.energy && rows[0].raw.unit === rows[1].raw.unit,
      '请选择相同能量和强度单位。',
    )
    if (!confirmed) return
    comparing?.abort()
    const ctrl = new AbortController()
    comparing = ctrl
    try {
      for (;;) {
        const pending = ids.map((id) => jobs.get(id)?.pending).filter(Boolean)
        if (pending.length) await Promise.all(pending)
        c.signal.throwIfAborted()
        current(comparing === ctrl)
        const inputs = ids.map((id) => byId(id))
        need(
          inputs.every((r) => successful(r.analysis.fit?.record)),
          '须先分别完成正式拟合。',
        )
        const data = await worker(
          c,
          { cmd: 'compare', items: inputs.map((r) => item(r, 'fit')), confirmed: true },
          [],
          ctrl.signal,
        )
        current(comparing === ctrl)
        if (inputs.some((r) => byId(r.id) !== r || jobs.has(r.id))) continue
        doc.comparison = { ids: [...ids], versions: inputs.map((r) => r.revision), data }
        update('已按最新版本比较 ' + ids[1] + ' − ' + ids[0], c.actor)
        return
      }
    } finally {
      if (comparing === ctrl) comparing = undefined
    }
  }
  function commit(old, row) {
    const index = doc.spectra.indexOf(old)
    current(index >= 0)
    doc.spectra[index] = row
    if (doc.comparison?.ids.includes(row.id)) doc.comparison = null
    const v = doc.view
    if (v.active === row.id) {
      if (row.shift !== old.shift) {
        v.range = null
        v.ev = null
      }
      const a = row.analysis.fit?.record
      const peaks = a?.peaks ?? a?.parameters.peaks
      const target = peaks?.find((p) => p.id === v.peak) ?? peaks?.[0]
      v.peak = target?.id ?? null
      if (v.peak) v.ev = target.center ?? null
    }
  }
  function startJob(spec, c) {
    const { row, configs, shift, latest } = spec
    const prior = jobs.get(row.id)
    const ctrl = new AbortController()
    const token = epoch
    const job = { ...spec, ctrl, config: configs.fit }
    jobs.set(row.id, job)
    prior?.ctrl.abort()
    job.pending = (async () => {
      try {
        const next = {
          ...row,
          shift,
          analysis: { ...row.analysis },
          latest,
          reviewed: false,
          revision: row.revision + 1,
        }
        for (const [op, config] of Object.entries(configs)) {
          const out = await worker(
            c,
            { cmd: op, item: { raw: row.raw, shift }, config },
            [],
            ctrl.signal,
          )
          validateResult(next, op, out)
          next.analysis[op] = out
        }
        c.signal.throwIfAborted()
        current(token === epoch && jobs.get(row.id) === job && byId(row.id) === row)
        remember(row)
        commit(row, next)
        update(row.id + ' 结果已更新', 'system')
        return next
      } catch (e) {
        if (!c.signal.aborted && ctrl.signal.aborted) fail('旧计算已被更晚的修改或取消取代。', 'stale')
        throw e
      } finally {
        if (jobs.get(row.id) === job) jobs.delete(row.id)
        bridge.state()
        refresh()
      }
    })()
    return job.pending
  }
  async function calculate(op, p, c) {
    const { id, ids, ...input } = p
    const list = targets({ id, ids })
    let cfg = input
    if (op === 'fit' && 'config' in cfg) {
      fields(cfg, 'config')
      cfg = cfg.config
    }
    fields(
      cfg,
      {
        fit: 'region peaks background window tol max_iter mode max_nfev',
        calibrate: 'offset target observed',
        survey: 'prominence distance smooth tolerance',
        quantify: 'lines rsf_source background window max_iter tol confirm',
      }[op],
    )
    if (!['fit', 'calibrate'].includes(op)) need(list.length === 1, '请选择一份全谱。')
    const plans = list.map((row) => plan(row, op, cfg))
    const comparison = doc.comparison
    const involved = comparison && list.some((r) => comparison.ids.includes(r.id))
    const focus = list[0].id
    if (doc.view.active !== focus || doc.view.page !== 'compare') select(focus)
    const desc = list.map((r) => r.id).join('、')
    const detail =
      op === 'fit'
        ? '分峰 ' + plans[0].configs.fit.mode + ' · ' + plans[0].configs.fit.peaks.length + ' 个初始组分'
        : op === 'calibrate'
          ? '总偏移 ' + plans[0].shift + ' eV'
          : op === 'survey'
            ? '全谱寻峰'
            : '更新定量范围'
    const pending = plans.map((spec) => startJob(spec, c))
    update(desc + ' · ' + detail + '，旧结果暂不可用。', c.actor, false)
    const done = await Promise.allSettled(pending)
    c.signal.throwIfAborted()
    const failure = done.find((v) => v.status === 'rejected')
    if (failure) throw failure.reason
    const rows = done.map((r) => r.value)
    current(rows.every((r) => byId(r.id) === r))
    const parts = rows.map((row) => {
      const r = row.analysis[row.latest]?.record
      if (op === 'calibrate') return row.id + ' 偏移 ' + row.shift + ' eV'
      if (op === 'fit')
        return (
          row.id +
          ' ' +
          { converged: '收敛，待复核', fixed: '固定计算', draft: '初值预览', not_converged: '未收敛' }[
            r.status
          ] +
          ' (' +
          r.status +
          ') · ' +
          (r.peaks?.length ?? r.parameters.peaks.length) +
          ' 个组分 · ' +
          (r.warnings?.length ?? 0) +
          ' 条提示'
        )
      if (op === 'survey') return row.id + ' · ' + r.peaks.length + ' 个候选峰，待复核'
      return row.id + ' · ' + r.status + ' · ' + (r.issues?.length ?? 0) + ' 项待处理'
    })
    let text = parts.join('，').slice(0, 420)
    if (involved && !doc.comparison && !comparing) {
      try {
        await compare(comparison.ids, c)
        text += ' · 比较已更新'
      } catch (e) {
        c.signal.throwIfAborted()
        if (e.code === 'stale') throw e
        text += ' · 旧比较已失效，请重新核对可比性'
      }
    }
    if (c.actor === 'human') bridge.changed(text + ' · 最新结果 ' + resultId, true)
    if (rows.some((r) => r.analysis[r.latest]?.record.status === 'not_converged'))
      fail('优化未收敛，末轮参数仅可用于诊断。请读取 fit 检查停止原因。', 'not_converged')
    return ok(text)
  }
  function page(rows, p, extra = {}) {
    const { offset = 0, limit = 30 } = p
    need(
      Number.isInteger(offset) &&
        offset >= 0 &&
        offset <= rows.length &&
        Number.isInteger(limit) &&
        limit >= 1 &&
        limit <= 100,
      '分页参数无效，limit 可取 1 到 100。',
    )
    if (offset) current(p.resultId === resultId)
    const data = { engineVersion: engine, ...extra, total: rows.length, offset, rows: [] }
    for (const row of rows.slice(offset, offset + limit)) {
      data.rows.push(row)
      if (JSON.stringify(data).length > 59000) {
        data.rows.pop()
        break
      }
    }
    need(
      (offset === rows.length || data.rows.length) && JSON.stringify(data).length < 60000,
      '单条明细过大，请缩小分析范围。',
    )
    const end = offset + data.rows.length
    data.nextOffset = end === rows.length ? null : end
    return { ...ok('已读 ' + data.rows.length + ' 行 · 共 ' + data.total + ' 行'), data }
  }
  function summary(r) {
    return {
      id: r.id,
      sample: r.sample,
      label: r.raw.label,
      kind: r.kind,
      ordinal: r.raw.meta.ordinal,
      energy: r.raw.energy,
      range: bounds(r),
      unit: r.raw.unit,
      points: r.raw.x.length,
      offset: r.shift,
      revision: r.revision,
      status: jobs.has(r.id) ? 'running' : (r.analysis[r.latest]?.record.status ?? 'raw'),
      reviewed: r.reviewed,
      warnings: sourceWarnings(r),
    }
  }
  function sourceWarnings(r) {
    const m = r.raw.meta
    return [
      m.warning,
      m.calibration_note ? '能标注释不等于已校正，请复核参照。' : null,
      m.axis_conversion ? '文件含能量轴换算，绝对能标需另行核对。' : null,
      m.vgp_skipped?.length ? 'VGP 跳过 ' + m.vgp_skipped.length + ' 项不支持的采集。' : null,
    ].filter(Boolean)
  }
  function readPage(p) {
    fields(p, 'section id offset limit resultId')
    const { section = 'summary' } = p
    if (section === 'summary')
      return page((p.id ? [byId(p.id)] : doc.spectra).map(summary), p, { selected: doc.view.active })
    if (section === 'compare') {
      const cmp = doc.comparison
      need(
        cmp && cmp.ids.every((id, i) => !jobs.has(id) && byId(id).revision === cmp.versions[i]),
        '没有可用的最新定量对照，请核对两谱、组分和条件。',
        'stale',
      )
      const { delta, ...extra } = cmp.data
      return page(
        Object.entries(delta).map(([id, row]) => ({ id, ...row })),
        p,
        { ...extra, ids: cmp.ids },
      )
    }
    const row = byId(p.id)
    need(!jobs.has(row.id), '此谱正在计算。', 'busy')
    if (section === 'parameters') {
      return page(
        Object.entries(row.analysis).map(([operation, a]) => ({
          operation,
          parameters: a.record.parameters,
        })),
        p,
        summary(row),
      )
    }
    need(['peaks', 'fit', 'survey', 'quantify'].includes(section), '请选择已声明的读取类型。')
    const rec = row.analysis[section === 'peaks' ? 'fit' : section]?.record
    need(rec, '当前谱没有这项结果。', 'no_result')
    const { peaks, lines, parameters, meta, ...detail } = rec
    const records = peaks ?? lines ?? parameters.peaks ?? []
    return page(records, p, {
      ...detail,
      id: row.id,
      revision: row.revision,
      reviewed: row.reviewed,
      ...(rec.operation === 'fit'
        ? { errorMetric: 'residual RMSE (' + row.raw.unit + '), not peak-position uncertainty' }
        : {}),
    })
  }

  async function execute(op, params = {}, c) {
    c.signal.throwIfAborted()
    need(object(params), '参数必须为对象。')
    const { resultId: expected, ...p } = params
    if (expected !== undefined) current(expected === resultId)
    problem = ''
    if (['import', 'append', 'open'].includes(op)) return load(op, p, c)
    need(!c.files?.length, '该操作不接受文件。')
    if (op === 'reference') {
      const { offset, limit, ...config } = p
      fields(config, 'element line material state energy region ev tolerance id detail')
      const token = resultId
      const data = await worker(c, { cmd: 'reference', config })
      current(token === resultId)
      const { rows = [], ...extra } = data
      const result = page(rows, params, extra)
      reference = result.data
      return result
    }
    need(doc, '请先通过 import 导入 XPS 光谱，或用 open 重开工程。', 'no_project')
    if (op === 'read' || op === 'inspect')
      return readPage(op === 'inspect' ? { ...params, section: 'summary' } : params)
    if (op === 'view') return display(p)
    if (op === 'layout') {
      fields(p, 'sample slots')
      const layout = doc.layouts.find((v) => v.sample === (p.sample ?? byId().sample))
      need(layout, '没有该样品。')
      validateSlots(doc, layout.sample, p.slots)
      if (JSON.stringify(layout.slots) !== JSON.stringify(p.slots)) {
        layout.slots = copy(p.slots)
        update('已调整六格位置', 'system')
      }
      return ok('已应用六格位置')
    }
    if (['fit', 'calibrate', 'survey', 'quantify'].includes(op)) return calculate(op, p, c)
    if (op === 'stop') {
      fields(p, 'id')
      const row = byId(p.id)
      const job = jobs.get(row.id)
      need(job, '此谱没有运行中的计算。')
      job.ctrl.abort()
      await Promise.allSettled([job.pending])
      update(row.id + ' 已停止，保留此前已完成的结果。', c.actor, false)
      return ok('已停止 ' + row.id)
    }
    if (op === 'copy') {
      fields(p, 'from id')
      const from = byId(p.from),
        to = byId(p.id)
      need(
        p.from &&
          p.id &&
          from !== to &&
          !jobs.has(from.id) &&
          from.raw.energy === to.raw.energy &&
          from.raw.unit === to.raw.unit &&
          from.analysis.fit,
        '须选择有分峰方案的来源谱及同单位的另一张谱。',
      )
      const source = from.analysis.fit.record
      return calculate('fit', { id: to.id, config: { ...copy(source.parameters), mode: 'preview' } }, c)
    }
    if (op === 'compare') {
      fields(p, 'ids confirmed')
      need(
        Array.isArray(p.ids) &&
          p.ids.length === 2 &&
          p.ids.every((id) => typeof id === 'string') &&
          (p.confirmed === undefined || typeof p.confirmed === 'boolean'),
        '请给出一对谱 ID。',
      )
      await compare(p.ids, c, p.confirmed === true)
      display({ id: p.ids[0], other: p.ids[1], page: 'compare', range: null })
      return ok(p.confirmed ? '已完成对照 · 第二谱减第一谱' : '已叠图，未确认可比性，不报告拟合差值。')
    }
    if (op === 'clear_fit') {
      fields(p, 'id')
      const row = byId(p.id)
      need(!jobs.has(row.id) && row.analysis.fit, '请等待本谱分峰计算完成。')
      const analysis = { ...row.analysis }
      delete analysis.fit
      remember(row)
      commit(row, {
        ...row,
        analysis,
        latest: Object.keys(analysis).at(-1) ?? null,
        revision: row.revision + 1,
        reviewed: false,
      })
      update(row.id + ' 已清空组分，原谱保留。', c.actor)
      return ok('分峰已清空，可撤销')
    }
    if (op === 'accept' || op === 'undo') {
      fields(p, 'id')
      const row = byId(p.id)
      need(!jobs.has(row.id), '请先等待本谱计算结束。', 'busy')
      const next = op === 'accept' ? { ...row, reviewed: true } : history.get(row.id)?.pop()
      need(next, '当前谱没有可撤销的修改。')
      if (op === 'accept') {
        current(expected === resultId)
        need(successful(row.analysis.fit?.record), '请先完成正式拟合。')
        remember(row)
      }
      commit(row, { ...next, revision: row.revision + 1 })
      const text = row.id + (op === 'accept' ? ' 已标记人工复核' : ' 已撤销上一步')
      update(text, c.actor)
      return ok(text)
    }
    if (op === 'save' || op === 'export') {
      const token = resultId
      need(!jobs.size && !comparing, '请先等待计算结束。', 'busy')
      if (op === 'save') {
        fields(p, '')
        const file = { format: 'ghostxps', schema: 1, engine, document: doc }
        const raw = JSON.stringify(file.document)
        const checksum = await digest(file.document)
        c.signal.throwIfAborted()
        current(token === resultId && raw === JSON.stringify(doc))
        const output = new Blob([JSON.stringify({ ...file, checksum })], { type: 'application/json' })
        need(output.size <= 100000000, '工程大于 100 MB，超出本版本单次重开上限。')
        return {
          ...ok('工程已准备好'),
          name: name.endsWith('.gxps.json') ? name : name + '.gxps.json',
          output,
        }
      }
      fields(p, 'id section format')
      const row = byId(p.id)
      const section = p.section ?? row.latest ?? 'inspect'
      need(
        section === 'inspect' ||
          (['fit', 'survey', 'quantify'].includes(section) && row.analysis[section]),
        '所选结果不存在。',
      )
      const format = p.format ?? 'json'
      need(['json', 'png'].includes(format), '导出格式应为 json 或 png。')
      const { content } = await worker(c, { cmd: 'export', format, item: item(row, section) })
      current(token === resultId)
      const output = new Blob([Uint8Array.from(atob(content), (v) => v.charCodeAt(0))], {
        type: format === 'json' ? 'application/json' : 'image/png',
      })
      return {
        ...ok('已准备 ' + format.toUpperCase()),
        name: 'GhostXPS-' + row.id + '-' + section + '.' + format,
        output,
      }
    }
    fail('没有这个操作。')
  }
  function saved(path, v) {
    if (v === version) {
      dirty = false
      name = path.split(/[\\/]/).at(-1)
      message = '已保存 ' + name
    }
    refresh()
  }
  function warn(text) {
    problem = String(text)
    refresh()
  }
  async function run(op, params, c) {
    try {
      const result = await execute(op, params, c)
      if (!['read', 'inspect', 'view'].includes(op)) message = result.summary
      return result
    } catch (e) {
      if (!c.signal.aborted && e.code !== 'stale') problem = e.message
      throw e
    } finally {
      if (!['read', 'inspect', 'reference'].includes(op) || problem) refresh()
    }
  }
  async function act(op, params = {}, files = []) {
    try {
      return await bridge.action(op, params, files)
    } catch (e) {
      if (e.code !== 'stale' && e.code !== 'cancelled') warn(e.message)
      return null
    }
  }
  return {
    get doc() {
      return doc
    },
    get engineVersion() { return engine },
    get version() {
      return version
    },
    get resultId() {
      return resultId
    },
    get message() {
      return message
    },
    get problem() {
      return problem
    },
    get reference() {
      return reference
    },
    get comparing() {
      return !!comparing
    },
    jobs,
    byId,
    bounds,
    previous,
    summary,
    sourceWarnings,
    successful,
    canUndo: (id) => !!history.get(id)?.length,
    warn,
    act,
    execute: run,
    snapshot,
    saved,
    close: abortAll,
  }
}
