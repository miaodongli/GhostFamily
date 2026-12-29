import { test, before, after } from 'node:test'
import assert from 'node:assert/strict'
import { launch, setup, project } from './synthetic.mjs'

let browser
before(async () => { browser = await launch() })
after(async () => { await browser?.close() })
async function fixture(t, data) {
  const s = await setup(browser, { data })
  t.after(s.finish)
  return s
}
async function peakDialog({ btn, field }) {
  await btn('处理与拟合').click()
  await field('分析操作').selectOption('peaks')
}
function jobs(messages) {
  return messages.filter(m => m.type === 'worker').map(m => [m.params.raw.id, m.params.config.peaks.min_spacing])
}

test('高级 JSON 收起后改普通峰距，提交值与可见值一致', async t => {
  const ui = await fixture(t, project([10]))
  await peakDialog(ui)
  const summary = ui.f.locator('summary').filter({hasText: '高级参数'})
  await summary.click()
  await ui.field('高级参数').fill('{"minSpacing":7}')
  await summary.click()
  await ui.field('参数峰距').fill('20')
  await ui.btn('应用并计算').click()
  const m = await ui.settle()
  assert.deepEqual(jobs(m), [['A', 20]])
})

test('A=10 B=20 时直接重新寻峰，各自保留峰距', async t => {
  const ui = await fixture(t)
  const input = ui.field('最小峰距')
  const shown = await input.inputValue() || await input.getAttribute('placeholder')
  await ui.btn('重新寻峰').click()
  const m = await ui.settle()
  const work = jobs(m)
  assert.deepEqual({ shown, work }, { shown: '多个值', work: [] })
})

test('勾选改变与手动 select 均发一条等价 changed，重复选择静默，无计算', async t => {
  const ui = await fixture(t)
  const changes = m => m.filter(x => x.type === 'changed').map(({summary, affects}) => ({summary, affects}))
  await ui.field('计算样品 A').uncheck()
  const m = await ui.settle()
  assert.equal(changes(m).length, 1, JSON.stringify(m.map(x => x.type)))
  assert.deepEqual(jobs(m), [])
  await ui.run('select', { ids: ['A', 'B'] }, 'agent')
  await ui.clear()
  await ui.run('select', { ids: ['B'] }, 'human')
  assert.deepEqual(changes(await ui.settle()), changes(m))
  await ui.clear()
  await ui.run('select', { ids: ['B'] }, 'human')
  assert.deepEqual(changes(await ui.settle()), [])
  await ui.btn('全选').click()
  await ui.settle()
  await ui.clear()
  await ui.btn('全选').click()
  assert.deepEqual(await ui.settle(), [])
})

test('显式批改至 20，只算 A，B 的参数、版本与结果保持不动', async t => {
  const ui = await fixture(t)
  const before = await ui.run('read', { section: 'parameters' })
  await ui.clear()
  await ui.field('最小峰距').fill('20')
  assert.match(await ui.f.locator('.targets').innerText(), /统一.*A、B|A、B.*统一/)
  await ui.btn('重新寻峰').click()
  const m = await ui.settle()
  assert.deepEqual(jobs(m), [['A', 20]])
  const after = await ui.run('read', { section: 'parameters' })
  assert.deepEqual(after.data.versions, [
    { id: 'A', revision: 2, minSpacing: 20 }, before.data.versions[1],
  ])
  assert.deepEqual(before.data.rows[1], after.data.rows[1])
})

test('对话框显示多个值，JSON 只改 B，普通框同步并保留其它高级条件', async t => {
  const ui = await fixture(t)
  await peakDialog(ui)
  const input = ui.field('参数峰距')
  assert.equal(await input.getAttribute('placeholder'), '多个值')
  await ui.f.locator('summary').filter({hasText: '高级参数'}).click()
  const json = ui.field('高级参数')
  await json.fill('{"ids":["B"],"minSpacing":7,"prominence":0.8}')
  assert.equal(await input.inputValue(), '7')
  await input.fill('0')
  assert.deepEqual(JSON.parse(await json.inputValue()), { ids: ['B'], minSpacing: 0, prominence: 0.8 })
  await ui.btn('应用并计算').click()
  const m = await ui.settle()
  assert.deepEqual(jobs(m), [['B', 0]])
  assert.equal(m.find(m => m.type === 'worker').params.config.peaks.prominence, 0.8)
})

test('改选不带入批量草稿，重新全选保留各自峰距，空闲无事件风暴', async t => {
  const ui = await fixture(t)
  const spacing = ui.field('最小峰距')
  await spacing.fill('70')
  assert.equal(await spacing.inputValue(), '70')
  // 首次绘出单选工具栏时就应显示 B 的条件，不能等下一次刷新才丢弃批量草稿。
  await spacing.evaluate(input => {
    const bar = input.closest('.targets')
    const a = bar.querySelector('[aria-label="计算样品 A"]')
    window.selectionValues = []
    window.selectionObserver = new MutationObserver(() => {
      if (!a.checked && !bar.querySelector('.spacing-hint')) window.selectionValues.push(input.value)
    })
    window.selectionObserver.observe(bar, { childList: true, subtree: true, attributes: true })
  })
  await ui.field('计算样品 A').uncheck()
  assert.equal(await spacing.inputValue(), '20')
  const values = await spacing.evaluate(() => {
    window.selectionObserver.disconnect()
    return window.selectionValues
  })
  assert(values.length && values.every(value => value === '20'), JSON.stringify(values))
  await ui.btn('全选').click()
  await ui.settle()
  assert.equal(await spacing.inputValue(), '')
  assert.equal(await spacing.getAttribute('placeholder'), '多个值')
  await ui.clear()
  await peakDialog(ui)
  await ui.btn('应用并计算').click()
  const m = await ui.settle()
  assert.deepEqual(jobs(m), [])
  assert(!m.some(x => x.type === 'changed'))
  const res = await ui.run('read', { section: 'parameters' })
  assert.deepEqual(res.data.versions.map(x => x.minSpacing), [10, 20])
  await ui.clear()
  await ui.page.waitForTimeout(250)
  assert.deepEqual(await ui.settle(), [])
})

test('折叠不合法的 JSON 时阻止提交，切回普通模式和合法高级模式均可使用', async t => {
  const ui = await fixture(t)
  await peakDialog(ui)
  const summary = ui.f.locator('summary').filter({hasText:'高级参数'})
  await summary.click()
  await ui.field('高级参数').fill('{"minSpacing":')
  await summary.click()
  assert(await ui.btn('应用并计算').isDisabled())
  assert(await ui.field('参数峰距').isDisabled())
  assert.deepEqual(await ui.settle(),[])
  await ui.btn('清空 JSON，使用普通参数').click()
  assert(await ui.field('参数峰距').isEnabled())
  await summary.click()
  await ui.field('高级参数').fill('{"minSpacing":7}')
  await summary.click()
  assert.equal(await ui.field('参数峰距').inputValue(),'7')
  assert.match(await ui.f.locator('dialog').innerText(),/统一应用到 A、B/)
  await ui.btn('应用并计算').click()
  const m=await ui.settle()
  assert.deepEqual(jobs(m),[['A',7],['B',7]])
  assert.deepEqual(m.find(x=>x.type==='manual').params,{ids:['A','B'],minSpacing:7})
})
