import assert from 'node:assert/strict'
import { test } from 'node:test'
import { defaultView } from '../src/spectra.ts'
import { locatePeak, normalizePeak, resolvePeak, validateDetection } from '../src/detection.ts'

const spectra = ['A', 'B'].map((id) => ({
  id,
  unit: 'absorbance',
  x: [400, 500, 600, 700, 800],
  y: [0, 2, 0, 1, 0],
}))
const a = {
  id: 'A',
  index: 1,
  x: 500,
  height: 2,
  prominence: 1,
  widthCm1: 100,
  snr: null,
  detectionArea: 5,
  areaRegion: [450, 550],
}
const b = { ...a, id: 'B' }
const far = { ...b, index: 3, x: 700, prominence: 2, areaRegion: [650, 750] }
const result = { version: '0.2.0', minSpacing: 0, time: 1, warnings: [], peaks: [a, b, far] }

test('同波数可分别选择，定位隐藏曲线时平移当前视窗，缩放后不留下失效选择', () => {
  const view = { ...defaultView(), range: [400, 500], hidden: ['B'] }
  const next = locatePeak({ spectra }, view, far)
  assert.deepEqual(next.range, [650, 750])
  assert.deepEqual(next.hidden, [])
  assert.equal(next.selectedPeak, 'B:3')
  assert.equal(next.pinned, 700)
  assert.equal(next.peakTable, true)
  assert.equal(locatePeak({ spectra }, view, b).selectedPeak, 'B:1')
  assert.equal(locatePeak({ spectra }, view, a).selectedPeak, 'A:1')
  assert.deepEqual(view.hidden, ['B'])
  validateDetection(result, spectra, next)
  assert.equal(normalizePeak({ ...next, range: view.range }, result).selectedPeak, undefined)
  assert.equal(normalizePeak(next, { ...result, peaks: [a, b] }).selectedPeak, undefined)
})

test('Agent 排名仅使用目标谱的突出度，等距或越界时不猜', () => {
  assert.equal(resolvePeak(result, { id: 'B', rank: 1 }), far)
  assert.equal(resolvePeak(result, { id: 'B', rank: 2 }), b)
  assert.equal(resolvePeak(result, { id: 'B', near: 510 }), b)
  assert.equal(resolvePeak(result, { id: 'B', near: 600 }), undefined)
  assert.equal(resolvePeak(result, { id: 'B', rank: 3 }), undefined)
  assert.equal(resolvePeak(result, { id: 'B', near: 510, rank: 1 }), undefined)
  assert.deepEqual(result.peaks, [a, b, far])
})

test('校验原始采样索引、谱代号、峰宽和选中状态，允许整批零峰', () => {
  validateDetection({ ...result, peaks: [] }, spectra)
  for (const extra of [
    b,
    { ...b, x: 501 },
    { ...far, id: 'C' },
    { ...a, index: 2 },
    { ...a, snr: -1 },
    { ...b, widthCm1: 1 },
  ])
    assert.throws(() => validateDetection({ ...result, peaks: [...result.peaks, extra] }, spectra))
  for (const patch of [{ selectedPeak: 'B:4' }, { hidden: ['B'] }, { pinned: 600 }])
    assert.throws(() =>
      validateDetection(result, spectra, {
        ...defaultView(),
        selectedPeak: 'B:1',
        pinned: 500,
        ...patch,
      }),
    )
})

test('人工备注只写入峰表新版本，公式前缀安全导出，原始指标不变', async () => {
  const { annotatePeak, peakCSV } = await import('../src/detection.ts')
  const next = annotatePeak(result, b, '=review("test")')
  assert.deepEqual(next.peaks, result.peaks)
  assert.equal(result.notes, undefined)
  assert.deepEqual(next.notes, { 'B:1': '=review("test")' })
  validateDetection(next, spectra)
  assert.match(peakCSV(next, spectra), /人工备注/)
  assert.match(peakCSV(next, spectra), /"'=review\(""test""\)"/)
  assert.throws(() => validateDetection({ ...next, notes: { 'B:2': 'dangling' } }, spectra))
  assert.equal(annotatePeak(next, b, '').notes, undefined)
})
