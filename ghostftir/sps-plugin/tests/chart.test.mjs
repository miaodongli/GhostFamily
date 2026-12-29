import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  spectrumColor,
  defaultView,
  spectrumId,
  validateSpectra,
  readPoint,
  trace,
  validFileName,
} from '../src/spectra.ts'

const spectrum = (id) => ({
  id,
  unit: 'absorbance',
  x: [400, 1730, 4000],
  y: [0.111111, 0.625958, 0.333333],
})
test('本机视图独立，错位只改变绘图坐标，光标读取每条谱自己的采样点', () => {
  const state = defaultView()
  state.hidden.push('B')
  assert.deepEqual(defaultView(), { stack: true, hidden: [], range: null, pinned: null })
  const a = spectrum('A')
  const b = { ...spectrum('B'), x: [500, 1729, 3900] }
  const line = trace(
    a,
    400,
    4000,
    300,
    (x) => x,
    (y) => y,
  )
  const shifted = trace(
    a,
    400,
    4000,
    300,
    (x) => x,
    (y) => y + 10,
  )
  assert.notEqual(shifted, line)
  assert.deepEqual(readPoint(a, 1730), { x: 1730, y: 0.625958 })
  assert.deepEqual(readPoint(b, 1730), { x: 1729, y: 0.625958 })
  assert.equal(readPoint(b, 400), null)
})

test('样品顺序、格式识别与编号不依赖宿主', () => {
  assert.equal(spectrumId(26), 'AA')
  assert.notEqual(spectrumColor(0), spectrumColor(1))
  for (const name of ['a.1', 'b.SPA', 'c.CSV', 'd.jdx', 'e.xlsx']) assert(validFileName(name))
  assert(!validFileName('f.png'))
})
test('缺条、顺序不符、单位冲突或网格错误时拒绝显示', () => {
  const a = spectrum('A'),
    b = spectrum('B')
  validateSpectra([a, b], 2, 'absorbance')
  for (const rows of [
    [a],
    [b, a],
    [a, { ...b, unit: 'percent' }],
    [a, { ...b, x: [1, 1, 3] }],
    [a, { ...b, y: [1, 2] }],
  ]) {
    assert.throws(() => validateSpectra(rows, 2, 'absorbance'), /完整曲线/)
  }
})
