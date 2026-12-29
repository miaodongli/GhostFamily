import test from 'node:test'
import assert from 'node:assert/strict'
import { runWorker, runtimeFor } from '../worker-host.mjs'
import { readFile, readdir, mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { setTimeout as wait } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { join, resolve } from 'node:path'
import { createWorkspace } from '../src/project.mjs'
const root = fileURLToPath(new URL('../', import.meta.url))
const evidence = join(root, 'dist/verification')
const work = join(evidence, 'jobs')
await mkdir(work, { recursive: true })
const pkg = process.env.GHOSTXPS_PACKAGE ? resolve(process.env.GHOSTXPS_PACKAGE) : null
const runtime = await runtimeFor(pkg)
const read = (filename) => readFile(join(evidence, filename))
const fixture = async (name) => new File([await read('synthetic/' + name)], name)
const cfg = JSON.parse(await read('synthetic/fit.json'))
const cli = JSON.parse(await read('cli-fit.json')).results[0]
async function worker(operation, params, files = [], signal) {
  const request = { operation, params, files: files.map((f) => f.name) }
  return JSON.parse(await runWorker(runtime, work, request, files, signal))
}
function setup() {
  const changes = [],
    calls = []
  const app = createWorkspace(
    {
      state() {},
      changed(text) {
        changes.push(text)
      },
    },
    () => {},
  )
  const run = (op, p = {}, files = [], actor = 'agent', signal = new AbortController().signal) =>
    app.execute(op, p, {
      files,
      actor,
      signal,
      run: (params, files, local) => {
        const data = JSON.parse(params.payload)
        calls.push([op, data.cmd, data.item?.raw?.id])
        return worker(op, params, files, local ? AbortSignal.any([local, signal]) : signal)
      },
    })
  return { app, changes, calls, run }
}
test('合成 VAMAS 双峰与独立 CLI 一致，工程和导出生命周期独立', async () => {
  const { app, run, changes, calls } = setup()
  await run('import', {}, [await fixture('C1s.vms')], 'human')
  const meta = await run('inspect')
  assert.equal(meta.data.rows[0].id, 'X1')
  assert.equal(meta.data.rows[0].points, 481)
  assert.equal(changes.length, 1)
  const fit = await run('fit', cfg)
  assert(!fit.data)
  const r = await run('read', { section: 'fit', limit: 1 })
  assert.equal(r.data.rows[0].center, cli.peaks[0].center)
  assert.equal(r.data.rmse, cli.rmse)
  assert.deepEqual(app.byId().analysis.fit.record.peaks, cli.peaks)
  assert.deepEqual(app.byId().analysis.fit.record.warnings, cli.warnings)
  assert.equal(r.data.status, 'converged')
  assert(!JSON.stringify(r.data).includes('"residual":['))
  await run('view', { peak: 'P2', range: [283, 289] })
  assert.equal(app.resultId, r.resultId)
  assert.equal(calls.length, 2)
  const two = await run('read', { section: 'fit', offset: 1, resultId: r.resultId })
  assert.equal(two.data.rows[0].center, cli.peaks[1].center)
  const saved = await run('save')
  assert(app.snapshot().dirty)
  const json = JSON.parse(await (await run('export')).output.text())
  assert.equal(json.rmse, cli.rmse)
  assert(!json.y)
  const png = await run('export', { format: 'png' })
  assert.equal(
    Buffer.from(await png.output.arrayBuffer())
      .subarray(1, 4)
      .toString(),
    'PNG',
  )
  assert(app.snapshot().dirty)
  const original = structuredClone(app.doc)
  await run('fit', { mode: 'fixed' }, [], 'human')
  app.saved('old.gxps.json', saved.version)
  assert(app.snapshot().dirty)
  await assert.rejects(run('read', { section: 'fit', offset: 1, resultId: r.resultId }), {
    code: 'stale',
  })
  await run('undo')
  assert.equal(app.byId().analysis.fit.record.rmse, cli.rmse)
  await run('open', {}, [new File([saved.output], 'restored.gxps.json')])
  assert.deepEqual(app.doc, original)
  assert(!app.snapshot().dirty)
  assert.notEqual(app.resultId, r.resultId)
  const broken = JSON.parse(await saved.output.text())
  broken.document.spectra[0].raw.y[0] += 1
  await assert.rejects(run('open', {}, [new File([JSON.stringify(broken)], 'broken.gxps.json')]))
  assert.deepEqual(app.doc, original)
  console.log(
    'CLI and plugin',
    cli.peaks.map((p) => p.center),
    cli.rmse,
  )
})
test('重复扫描、错误格式、无效拟合、未收敛和旧回执', async () => {
  const { app, run } = setup()
  await run('import', {}, [await fixture('twice.vms')])
  assert.equal(app.doc.spectra.length, 2)
  assert.notEqual(app.byId('X1').raw.id, app.byId('X2').raw.id)
  await assert.rejects(run('import', {}, [new File(['x,y\n1,2'], 'bad.vms')]))
  assert.equal(app.doc.spectra.length, 2)
  await assert.rejects(run('fit', { ...cfg, region: [0, 1] }), { code: 'region_range' })
  assert.equal(app.byId().revision, 0)
  await assert.rejects(run('fit', { ...cfg, max_nfev: 1 }), { code: 'not_converged' })
  assert.equal((await run('read', { section: 'fit' })).data.status, 'not_converged')
  await assert.rejects(run('accept', { resultId: app.resultId }))
})
test('比较和重算只更新相关谱，能量轴校正保留原始坐标', async () => {
  const { app, run, calls } = setup()
  await run('import', {}, [await fixture('C1s.vms'), await fixture('second.vms')])
  await run('fit', { ids: ['X1', 'X2'], config: cfg })
  await run('compare', { ids: ['X1', 'X2'], confirmed: true })
  const data = (await run('read', { section: 'compare' })).data
  assert(Math.abs(data.rows[0].center - 0.23) < 0.0001)
  const one = app.byId('X1')
  const prior = app.byId('X2').raw.x[0]
  calls.length = 0
  await run('calibrate', { id: 'X2', offset: 0.5 }, [], 'human')
  assert.equal(app.byId('X1'), one)
  assert.equal(app.byId('X2').raw.x[0], prior)
  assert.equal(app.byId('X2').shift, 0.5)
  assert(!calls.some((c) => c[2] === one.raw.id))
  await assert.rejects(run('read', { section: 'compare' }))
})
test('全谱只返回候选，缺因子仅面积，Q 改动后原确认失效', async () => {
  const { run } = setup()
  await run('import', {}, [await fixture('survey.npl')])
  await run('survey')
  const candidates = (await run('read', { section: 'survey' })).data
  assert.equal(candidates.status, 'review_required')
  assert.equal(candidates.rows.length, 2)
  const lines = [
    { element: 'C', line: '1s', q: true, region: [277, 292] },
    { element: 'O', line: '1s', q: true, region: [525, 539] },
  ]
  await run('quantify', { lines })
  assert.equal((await run('read', { section: 'quantify' })).data.status, 'area_only')
  const options = {
    lines: lines.map((r, i) => ({ ...r, rsf: i + 1 })),
    rsf_source: 'synthetic arithmetic only',
  }
  await run('quantify', options)
  const { confirmation } = (await run('read', { section: 'quantify' })).data
  await run('quantify', { confirm: confirmation })
  const result = (await run('read', { section: 'quantify' })).data
  assert.equal(result.status, 'confirmed')
  assert(Math.abs(result.rows.reduce((s, r) => s + r.atomic_percent, 0) - 100) < 1e-8)
  options.lines[1].q = false
  await run('quantify', options)
  await assert.rejects(run('quantify', { confirm: confirmation }), { code: 'stale_confirmation' })
  const ref = await run('reference', { element: 'C', line: '1s' })
  assert(ref.data.rows.length)
})

test('迟到的旧拟合无法覆盖人工新参数，翻页、取消及跨工程隔离', async () => {
  const { run, app, calls, changes } = setup()
  await run('import', {}, [await fixture('C1s.vms'), await fixture('second.vms')])
  await run('fit', { ids: ['X1', 'X2'], config: cfg })
  const before = (await run('read', { section: 'fit', id: 'X2', limit: 1 })).resultId
  const original = app.byId('X1')
  const one = structuredClone(app.byId('X2').analysis.fit)
  let release
  const delay = new Promise((done) => {
    release = done
  })
  const delayed = () =>
    app.execute(
      'fit',
      { id: 'X2', ...cfg },
      {
        actor: 'agent',
        files: [],
        signal: new AbortController().signal,
        // Deliberately ignore cancellation here to emulate a late worker reply.
        run: async () => {
          await delay
          return { engine: '0.1.0', payload: JSON.stringify(one) }
        },
      },
    )
  const old = delayed()
  await assert.rejects(run('read', { section: 'fit', id: 'X2' }), { code: 'busy' })
  const draft = structuredClone(cfg)
  draft.mode = 'fixed'
  draft.peaks[1].center = 287.31
  calls.length = 0
  await run('fit', { id: 'X2', ...draft }, [], 'human')
  release()
  await assert.rejects(old, { code: 'stale' })
  assert.equal(app.byId('X1'), original)
  assert.equal(calls.length, 1)
  assert.equal(app.byId('X2').analysis.fit.record.peaks[1].center, 287.31)
  assert.equal(app.jobs.size, 0)
  assert.equal(changes.length, 2)
  await assert.rejects(run('read', { section: 'fit', id: 'X2', offset: 1, resultId: before }), {
    code: 'stale',
  })
  const keep = app.byId('X2')
  const current = await run('read', { section: 'fit', id: 'X2' })
  await assert.rejects(run('read', { offset: 1, section: 'fit', id: 'X2' }), { code: 'stale' })
  assert.equal(current.data.rows[1].center, 287.31)
  const abort = new AbortController()
  const pending = run('fit', { id: 'X2', ...cfg }, [], 'agent', abort.signal)
  await new Promise((resolve) => setTimeout(resolve, 75))
  abort.abort()
  await assert.rejects(pending, { name: 'AbortError' })
  assert.equal(app.byId('X2'), keep)
  assert.equal(app.jobs.size, 0)
  await run('clear_fit', { id: 'X2' })
  assert(!app.byId('X2').analysis.fit)
  await run('undo', { id: 'X2' })
  assert.deepEqual(app.byId('X2').analysis.fit, keep.analysis.fit)
  await run('copy', { from: 'X1', id: 'X2' })
  assert.equal(app.byId('X2').analysis.fit.record.status, 'draft')
  assert.equal(app.byId('X2').analysis.fit.record.rmse, undefined)
  const existing = await run('save')
  let late
  const wait = new Promise((d) => (late = d))
  const replaced = app.execute(
    'fit',
    { id: 'X2', ...cfg },
    {
      actor: 'agent',
      files: [],
      signal: new AbortController().signal,
      run: async () => {
        await wait
        return { engine: '0.1.0', payload: JSON.stringify(one) }
      },
    },
  )
  await run('open', {}, [new File([existing.output], 'kept.gxps.json')])
  late()
  await assert.rejects(replaced, { code: 'stale' })
  assert.equal(app.byId('X2').analysis.fit.record.status, 'draft')
  assert(!app.snapshot().dirty)
})
test('引擎与界面均拒绝错误参数和误用的参考查询，不改工程', async () => {
  const { app, run } = setup()
  await run('import', { select: [2] }, [await fixture('twice.vms')])
  assert.equal(app.byId().raw.meta.ordinal, 2)
  const keep = app.byId()
  await assert.rejects(run('append', {}, [new File(['bad'], 'ordinary.csv')]))
  await assert.rejects(run('append', { select: [3] }, [await fixture('twice.vms')]))
  await assert.rejects(run('fit', { ...cfg, bad: 'unknown' }))
  await assert.rejects(run('fit', { config: cfg, mode: 'fixed' }))
  await assert.rejects(run('fit', { ...cfg, peaks: [] }))
  await assert.rejects(run('calibrate', { offset: 1, target: 1, observed: 285 }))
  await assert.rejects(run('reference', { ev: 285, tolerance: 1 }))
  assert.equal(app.byId(), keep)
  assert.equal(app.jobs.size, 0)
})

test('运行中的 worker 超时或被取消后先退出再回收工作目录', async () => {
  const base = await mkdtemp(join(work, '进程 验收-'))
  const jobs = join(base, 'tasks')
  const runner = join(base, 'slow.py')
  const signal = join(base, 'started')
  try {
    await mkdir(jobs)
    await writeFile(runner, [
      'from pathlib import Path',
      'import os, time',
      "Path(__file__).with_name('started').write_text(str(os.getpid()))",
      'time.sleep(60)',
    ].join('\n'))
    for (const kind of ['AbortError', 'TimeoutError']) {
      const abort = new AbortController()
      const timeout = kind === 'TimeoutError' ? 3000 : 15000
      const child = runWorker({ ...runtime, runner }, jobs, {}, [], abort.signal, timeout)
      const result = assert.rejects(child, { name: kind })
      if (kind === 'AbortError') {
        for (let i = 0; i < 200 && !(await readdir(base)).includes('started'); i++)
          await wait(25)
        abort.abort()
      }
      await result
      const pid = Number(await readFile(signal, 'utf8'))
      assert(Number.isInteger(pid) && pid > 0 && pid !== process.pid)
      assert.throws(() => process.kill(pid, 0), { code: 'ESRCH' })
      assert.deepEqual(await readdir(jobs), [])
      await rm(signal)
    }
  } finally {
    await rm(base, { recursive: true, force: true })
  }
})
