import test from 'node:test'
import assert from 'node:assert/strict'
import { defaultView } from '../src/spectra.ts'
import * as P from '../src/project.ts'
const engine = '0.2.0'
const scientific = () => {
  const samples = ['A', 'B'].map((id, i) => {
    const raw = {
      x: [400, 500, 600],
      y: [0, 1, 0],
      unit: 'absorbance',
      id,
      meta: { source_sha256: String(i).repeat(64) },
      history: [],
    }
    const peak = {
      index: 1,
      position: 500,
      selected: true,
      height: 1,
      prominence: 1,
      width_cm1: 100,
      snr: 2,
      detection_area: 20,
      area_region: [450, 550],
    }
    return {
      raw,
      name: id + '.test',
      analysis: {
        curve: raw,
        peaks: [peak],
        config: { peaks: { min_spacing: 10 + 10 * i } },
        revision: 1,
        engine: i ? '0.2.0' : '0.1.0',
        time: 1000 * (i + 1),
        bands: [],
        baselines: [],
        warnings: i ? ['review'] : [],
      },
    }
  })
  return {
    format: 'ghostftir',
    schema: 1,
    document: {
      engine,
      samples,
      notes: { 'B:1': 'check' },
      view: defaultView(),
      selected: ['A', 'B'],
    },
  }
}
const noWorker = async () => assert.fail('This local operation must not start a worker')
const context = (run = noWorker, actor = 'agent') => ({
  actor,
  run,
  files: [],
  signal: new AbortController().signal,
})
const open = (data) =>
  P.execute(
    'open',
    {},
    { ...context(), files: [new File([JSON.stringify(data)], 'project.gftir.json')] },
  )
const changes = []
globalThis.SPS = {
  state() {},
  changed(d) {
    changes.push(d)
  },
}

test('导出的每个样品使用自己的时间、峰距、引擎版本和备注', async () => {
  await open(scientific())
  const saved = await P.execute('export', { format: 'csv', table: 'annotated' }, context())
  const rows = (await saved.output.text()).trim().split('\r\n')
  assert.match(rows[1], /,10,"GhostFTIR 0\.1\.0",1970-01-01T00:00:01.000Z,""$/)
  assert.match(rows[2], /,20,"GhostFTIR 0\.2\.0",1970-01-01T00:00:02.000Z,"check"$/)
  const page = await P.execute('read', { section: 'peaks', ids: ['A'] }, context())
  assert.deepEqual(page.data.analysis.warnings, [])
  assert.deepEqual(page.data.versions, [{ id: 'A', revision: 1, minSpacing: 10 }])
  await assert.rejects(P.execute('read', { section: 'peaks', offset: 1 }, context()), {
    code: 'stale',
  })
  await P.execute('view', { zoom: 'in' }, context())
  assert.equal(
    (await P.execute('read', { section: 'peaks', resultId: page.resultId }, context())).resultId,
    page.resultId,
  )
  await P.execute('note', { peak: { id: 'B', rank: 1 }, text: 'new note' }, context())
  await assert.rejects(
    P.execute('read', { section: 'peaks', resultId: page.resultId }, context()),
    { code: 'stale' },
  )
})
test('加载损坏工程不替换已打开的工程。重开后旧结果标识不能沿用', async () => {
  const before = await open(scientific())
  const doc = P.doc
  for (const change of [
    (d) => {
      d.engine = null
    },
    (d) => {
      d.notes = { 'D:7': 'bad' }
    },
    (d) => {
      d.samples[0].raw.x = [2, 2, 7]
    },
    (d) => {
      d.samples[0].analysis.fit = { components: ['bad'] }
    },
    (d) => {
      d.comparison = { ids: ['A', 'B'], versions: [1, 3] }
    },
    (d) => {
      d.samples[1].analysis.peaks[0].width_cm1 = -2
    },
    (d) => {
      d.samples[1].analysis.warnings = [null]
    },
  ]) {
    const file = scientific()
    change(file.document)
    await assert.rejects(open(file))
    assert.equal(P.doc, doc)
  }
  const file = await P.execute('save', {}, context())
  const again = await open(JSON.parse(await file.output.text()))
  assert.deepEqual(P.doc, doc)
  assert.notEqual(again.resultId, before.resultId)
})
test('进行中的比较在旧计算晚到时采用最新结果，保留其他样品', async () => {
  await open(scientific())
  let release
  const slow = new Promise((resolve) => {
    release = resolve
  })
  const work = []
  const worker = async (p) => {
    if (p.raw) {
      assert.equal(p.raw.id, 'B')
      return { engine, sample: { ...P.doc.samples[1].analysis, config: p.config } }
    }
    const revisions = p.samples.map((s) => s.analysis.revision)
    work.push(revisions)
    if (work.length === 1) await slow
    return { comparisons: [], differences: [] }
  }
  const compare = P.execute('compare', { reference: 'A' }, context(worker))
  await new Promise((resolve) => setImmediate(resolve))
  await P.execute('peaks', { ids: ['B'], minSpacing: 80 }, context(worker, 'human'))
  release()
  await compare
  assert.deepEqual(work, [
    [1, 1],
    [1, 2],
  ])
  assert.deepEqual(P.doc.comparison.versions, [1, 2])
  assert.equal(P.spacing('A'), 10)
  assert.equal(P.spacing('B'), 80)
  assert(changes.some((t) => t.includes('B 最小峰距 80')))
})

test('混合峰距复用各自结果，批改只算改动项，未改项的比较保持有效', async () => {
  const file = scientific()
  const third = structuredClone(file.document.samples[1])
  third.name = 'C.test'
  third.raw.id = third.analysis.curve.id = 'C'
  file.document.samples.push(third)
  file.document.comparison = {
    ids: ['B','C'], options: {reference:'B',tolerance:5}, comparisons: [], differences: [], versions: [1,1],
  }
  const start = await open(file)
  const prior = structuredClone(P.doc)
  const n = changes.length
  const before = await P.execute('read', { section: 'peaks' }, context())
  assert.equal(before.data.analysis.minSpacing, null)
  const same = await P.execute('peaks', {}, context(noWorker, 'human'))
  assert.equal(same.resultId, start.resultId)
  assert.equal(same.version, start.version)
  assert.equal(changes.length, n)
  assert.deepEqual(P.doc.samples, prior.samples)
  const calls = []
  const worker = async ({raw, config}) => {
    assert.ok(raw, 'must not rerun an unrelated comparison')
    calls.push(raw.id)
    return {engine, sample: {...prior.samples[0].analysis, config}}
  }
  await P.execute('peaks', { minSpacing:20 }, context(worker,'human'))
  assert.deepEqual(calls,['A'])
  assert.deepEqual(P.doc.samples.slice(1),prior.samples.slice(1))
  assert.deepEqual(P.doc.comparison,prior.comparison)
  assert.equal((await P.execute('read', {section:'summary'}, context())).data.analysis.minSpacing,20)
})

test('新样品尚无结果时只为它使用默认值，保留其他样品的高级条件', async () => {
  const file = scientific()
  delete file.document.samples[1].analysis
  file.document.samples[0].analysis.config.peaks.prominence = 0.18
  await open(file)
  const calls = []
  const worker = async ({raw, config}) => {
    calls.push([raw.id,config])
    return {engine, sample: {...scientific().document.samples[1].analysis,config}}
  }
  await P.execute('peaks', {}, context(worker,'human'))
  assert.deepEqual(calls,[['B',{peaks:{min_spacing:0}}]])
  assert.equal(P.doc.samples[0].analysis.config.peaks.prominence,0.18)
  assert.equal(P.doc.samples[0].analysis.revision,1)
})

test('同一个选择不使读数过期，Agent 选样不冒充人工', async () => {
  const start = await open(scientific())
  const n = changes.length
  const same = await P.execute('select', {ids:['A','B']}, context(noWorker,'human'))
  assert.equal(same.resultId,start.resultId)
  await P.execute('select', {ids:['B']}, context())
  assert.equal(changes.length,n)
  P.setSelection(['A','B'])
  await P.execute('select', {},context(noWorker,'human'))
  assert.deepEqual(changes.slice(n),['样品选择已变为 A、B'])
})
