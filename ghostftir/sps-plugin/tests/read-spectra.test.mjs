import assert from 'node:assert/strict'
import test from 'node:test'
import { readSpectra } from '../src/readSpectra.ts'

const spectra = [
  { id: 'A', unit: 'absorbance', x: [400, 501, 650], y: [-1.5, 0.1, 1] },
  { id: 'B', unit: 'percent', x: [400, 503, 700], y: [100, 35.2456789, 77] },
]
const peak = {
  id: 'B',
  index: 1,
  x: 503,
  height: 0.31,
  prominence: 0.26,
  widthCm1: 20,
  snr: null,
  detectionArea: 1.5,
  areaRegion: [493, 513],
}
const doc = {
  result: { spectra, names: ['hidden.jdx', 'secret.jdx'] },
  sources: [{ file: { name: 'private' } }, { generated: true }],
  view: { hidden: ['B'], range: [600, 660], selectedPeak: 'B:1', pinned: 503 },
  peaks: { text: 'private' },
  detection: {
    peaks: [peak],
    warnings: ['baseline_overshoot_bridged'],
    version: '0.2.0',
    minSpacing: 0,
    notes: { 'B:1': 'private' },
  },
}
function get(args) {
  const reply = readSpectra(doc, args)
  assert.ok(reply.data)
  assert.doesNotMatch(JSON.stringify(reply), /private|secret|\.jdx/)
  return reply.data
}
test('按谱、倒序波段读取每个真实采样点，视图错位、隐藏与缩放不改变结果', () => {
  const data = get({ section: 'points', ids: ['B'], from: 650, to: 402 })
  assert.deepEqual(data.rows, [['B', 'percent', 1, 503, 35.2456789]])
  assert.equal(data.nextOffset, null)
  const summary = get({ section: 'summary' })
  assert.equal(summary.rows.length, 2)
  assert.equal(summary.rows[0].at(-1), 0)
  assert.equal(summary.rows[1].at(-1), 1)
  assert.equal(get({ section: 'points', from: 100, to: 150 }).total, 0)
})
test('寻峰结果有原谱读数、校正峰高、峰宽、面积、质控和选中位置', () => {
  const data = get({ section: 'peaks' })
  assert.deepEqual(data.rows, [
    ['B', 'percent', 1, 503, 35.2456789, 0.31, 0.26, 20, null, 1.5, 493, 513],
  ])
  assert.deepEqual(data.analysis.warnings, doc.detection.warnings)
  assert.equal(data.selectedPeak, 'B:1')
  assert.equal(get({ section: 'peaks', ids: ['A'] }).total, 0)
  assert.equal(readSpectra({ ...doc, detection: undefined }, { section: 'peaks' }).code, 'no_peaks')
  assert.equal(readSpectra({ ...doc, result: null }, { section: 'points' }).code, 'no_plot')
  assert.equal(readSpectra(doc, { section: 'points', ids: ['C'] }).code, 'unknown_spectrum')
})
test('跨谱分页无重叠、无遗漏，不抽样，最后一页明确结束', () => {
  const rows = []
  let offset = 0
  do {
    const page = get({ section: 'points', offset, limit: 2 })
    assert.equal(page.total, 6)
    assert.equal(page.offset, offset)
    rows.push(...page.rows)
    offset = page.nextOffset
  } while (offset !== null && rows.length <= 6)
  assert.deepEqual(
    rows,
    spectra.flatMap((s) => s.x.map((x, i) => [s.id, s.unit, i, x, s.y[i]])),
  )
})
