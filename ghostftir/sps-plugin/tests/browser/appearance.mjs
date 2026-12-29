import { test, before, after } from 'node:test'
import assert from 'node:assert/strict'
import { join } from 'node:path'
import { launch, setup, root, project } from './synthetic.mjs'

let browser
before(async () => { browser = await launch() })
after(async () => { await browser?.close() })
const palettes = {
  light: { surface: '#fcfdfd', text: '#182b27', muted: '#526965', border: '#ccd8d4',
    accent: '#095c55', wash: '#eff5f2', onAccent: '#ffffff' },
  dark: { surface: '#162224', text: '#edf5f5', muted: '#b1c7c8', border: '#3a5052',
    accent: '#73decd', wash: '#203032', onAccent: '#0c2924' },
}
function look(fontSize, theme) {
  return { version: 1, theme, fontSize, uiSize: fontSize - 1, subSize: fontSize - 2,
    metaSize: Math.max(10, fontSize - 3), codeSize: fontSize, colors: palettes[theme] }
}
async function snapshot(ui) {
  return ui.page.evaluate(async () => {
    const saved = await execute('save')
    const csv = await execute('export', { format: 'csv', table: 'annotated' })
    if (!saved.ok || !csv.ok) throw Error('Unexpected save/export error')
    return { saved: await saved.output.text(), exported: await csv.output.text(),
      state: messages.filter(m => m.type === 'state').at(-1).state }
  })
}
async function change(ui, a) {
  await ui.clear()
  await ui.page.evaluate(appearance => post({ type: 'appearance', appearance }), a)
  await ui.f.locator('html').evaluate(async (_, a) => {
    for (let i = 0; i < 100; i++) {
      if (SPS.appearance?.theme === a.theme && SPS.appearance?.fontSize === a.fontSize) break
      await new Promise(r => requestAnimationFrame(r))
    }
    await document.fonts.ready
    await Promise.allSettled(document.getAnimations().filter(x => x instanceof CSSTransition).map(x => x.finished))
  }, a)
  assert.deepEqual(await ui.settle(), [], 'appearance alone must not emit state, changed, manual or worker')
}
async function measure(ui, a) {
  const result = await ui.f.locator('html').evaluate((root, a) => {
    const one = s => root.querySelector(s), css = s => getComputedStyle(one(s))
    const svg = one('.plot svg'), plot = svg.getBoundingClientRect()
    const problems = []
    const near = (a, b) => Math.abs(a - b) < .5
    const box = n => n.getBoundingClientRect()
    const contains = (outer, inner) => inner.left >= outer.left - .5 &&
      inner.right <= outer.right + .5 && inner.top >= outer.top - .5 && inner.bottom <= outer.bottom + .5
    const overlap = (a, b) => a.left < b.right - .5 && a.right > b.left + .5 &&
      a.top < b.bottom - .5 && a.bottom > b.top + .5
    const labels = Array.from(svg.querySelectorAll('text'))
    for (let i = 0; i < labels.length; i++) {
      const node = labels[i], r = box(node)
      if (!contains(plot, r)) problems.push(['outside svg', node.textContent, r.toJSON()])
      for (const other of labels.slice(0,i)) {
        if (overlap(r, box(other))) problems.push(['overlap',node.textContent, other.textContent])
      }
    }
    for (const selector of ['.peak-tag', '.cursor-value']) {
      const node = one(selector)
      const r = box(node.previousElementSibling)
      if (!contains(r, box(node))) problems.push(['text outside badge', selector, box(node).toJSON(),r.toJSON()])
      if (!contains(plot,r)) problems.push(['badge outside svg',selector])
      for (const other of labels) if (other !== node && overlap(r, box(other)))
        problems.push(['badge overlap', selector, other.textContent])
      if (node.classList.contains('peak-tag')) {
        // Shapes in <defs> have no layout box. This SVG uses 1:1 CSS pixel coordinates.
        const c = svg.querySelector('clipPath rect')
        const clip = new DOMRect(plot.x + c.x.baseVal.value, plot.y + c.y.baseVal.value,
          c.width.baseVal.value, c.height.baseVal.value)
        if (!contains(clip, r)) problems.push(['tag clipped', clip.toJSON(),r.toJSON()])
      }
    }
    for (const s of ['.app','.targets','.analysis-area','.readout','.plotbar','.doc-head','.peak-head']) {
      const el = one(s)
      if (el && el.scrollWidth > el.clientWidth + 1) problems.push(['overflow',s,el.clientWidth,el.scrollWidth])
    }
    if (a) {
      for (const [s,role] of [['.targets input[type=number]','uiSize'],['.doc-head button','uiSize'],
        ['.plot .peak-tag','codeSize'],['.cursor-value','codeSize'],['.peak-list table','metaSize'],
        ['.peak-list td:nth-child(2)','codeSize'],['.readHead','subSize'],['.axisTitle','uiSize']]) {
        if (!near(parseFloat(css(s).fontSize), a[role])) problems.push(['wrong size',s,css(s).fontSize,a[role]])
      }
      const rgb = hex => 'rgb(' + hex.match(/../g).map(x=>parseInt(x,16)).join(', ') + ')'
      for (const [el,prop,key] of [[root,'backgroundColor','surface'],[one('.app'),'color','text'],
        [one('.primary'),'backgroundColor','accent'],[one('.cursor-value'),'fill','onAccent'],
        [one('.peak-list th'),'backgroundColor','wash'],[one('.axisTitle'),'fill','muted'],
        [one('.vgrid'),'stroke','border']]) {
        const actual = getComputedStyle(el)[prop]
        if (actual !== rgb(a.colors[key].slice(1))) problems.push(['wrong color',key,actual])
      }
    }
    return { problems, size: getComputedStyle(root).fontSize, immutable: Object.isFrozen(SPS.appearance) &&
      Object.isFrozen(SPS.appearance?.colors), theme: root.dataset.spsTheme, tag: one('.peak-tag').textContent,
      tagWidth: +box(one('.peak-tag')).width.toFixed(1), badge: +box(one('.peak-tag').previousElementSibling).width.toFixed(1) }
  }, a)
  assert.equal(result.tag, 'B · 1738.42')
  if (a) {
    assert.equal(result.theme, a.theme)
    assert.equal(result.size, a.fontSize + 'px')
    assert(result.immutable)
  }
  assert.deepEqual(result.problems, [], JSON.stringify({a,result}))
  return result
}

async function selectB(ui) {
  await ui.f.locator('.peak-marker[data-spectrum="B"]').click()
  await ui.btn('放大').click()
  await ui.f.locator('.peak-tag').waitFor()
  await ui.settle()
}
test('旧宿主无 appearance 时使用本地默认值，读数标签和坐标可用', async t => {
  const ui = await setup(browser)
  t.after(ui.finish)
  assert.deepEqual(ui.ready.capabilities, ['appearance/1'])
  assert.equal(await ui.f.locator('html').evaluate(() => SPS.appearance), null)
  await selectB(ui)
  assert.equal((await measure(ui)).size, '14px')
})

test('首次握手和动态字号、主题、宽窄窗口均不改变工程与导出', async t => {
  const init = look(16, 'light')
  const ui = await setup(browser, { appearance: init })
  t.after(ui.finish)
  assert.deepEqual(ui.ready.capabilities, ['appearance/1'])
  await selectB(ui)
  await measure(ui, init)
  const ref = await snapshot(ui)
  assert.equal(ref.state.dirty, false)
  for (const width of [1366, 480, 360]) {
    await ui.page.setViewportSize({ width, height: 768 })
    for (const theme of ['light','dark']) for (const size of [12,16,22]) {
      const a = look(size, theme)
      await change(ui, a)
      const metrics = await measure(ui, a)
      assert.deepEqual(await snapshot(ui), ref)
      console.log(width, theme, size, metrics.tag, metrics.tagWidth, '/', metrics.badge, 'px')
      if (process.env.GHOST_SHOTS && size === 22 && width !== 360)
        await ui.page.screenshot({path: join(root, process.env.GHOST_SHOTS, 'chart-' + width + '-' + theme + '.png')})
    }
  }
  await ui.btn('处理与拟合').click()
  await ui.field('分析操作').selectOption('peaks')
  await ui.field('参数峰距').fill('35')
  await ui.f.locator('summary').filter({hasText:'高级参数'}).click()
  for (const a of [look(12,'light'),look(22,'dark')]) {
    await change(ui, a)
    assert.equal(await ui.field('参数峰距').inputValue(), '35')
    const sizes = await ui.f.locator('dialog').evaluate(d => {
      const size = s => parseFloat(getComputedStyle(d.querySelector(s)).fontSize)
      return [size('input'), size('textarea'), size('p'), d.scrollWidth - d.clientWidth]
    })
    assert.deepEqual(sizes, [a.uiSize, a.codeSize, a.subSize, 0])
  }
  await ui.btn('关闭').click()
  assert.deepEqual(await snapshot(ui),ref)
})

test('错实例与无效主题均忽略，已有未保存备注保持不变', async t => {
  const initial = look(16,'light')
  const ui = await setup(browser, { appearance: initial, data: project([10,20,30]) })
  t.after(ui.finish)
  await selectB(ui)
  await ui.run('note', {peak:{id:'B',rank:1},text:'synthetic note'})
  const ref = await snapshot(ui)
  assert.equal(ref.state.dirty,true)
  await ui.clear()
  await ui.page.evaluate(a => {
    post({type:'appearance',appearance:a,instance:'wrong'})
    post({type:'appearance',appearance:{...a,theme:'unknown'}})
    post({type:'appearance',appearance:{...a,colors:{...a.colors,text:'not-a-color'}}})
  },look(22,'dark'))
  assert.deepEqual(await ui.settle(), [])
  assert.deepEqual(await ui.f.locator('html').evaluate(() => SPS.appearance), initial)
  await change(ui,look(22,'dark'))
  assert.deepEqual(await snapshot(ui), ref)
})

test('选中 B 并把峰位移到横轴两端，最大字号下底框完整且不盖住刻度', async t => {
  const a=look(22,'dark')
  const ui=await setup(browser,{appearance:a,width:360})
  t.after(ui.finish)
  await selectB(ui)
  for(const [from,to] of [[1738.42,3000],[1000,1738.42]]) {
    await ui.run('view',{zoom:'interval',from,to})
    await ui.settle()
    await measure(ui,a)
    const x=await ui.f.locator('.peak-marker[data-spectrum="B"]').evaluate(el=>el.transform.baseVal.getItem(0).matrix.e)
    const limits=await ui.f.locator('clipPath rect').evaluate(el=>[el.x.baseVal.value,el.x.baseVal.value+el.width.baseVal.value])
    assert(Math.min(...limits.map(v=>Math.abs(v-x)))<1)
  }
})

test('与旧包逐字节对照工程和带备注 CSV，比较其他三种导出的工作请求', {
  skip:!process.env.GHOSTFTIR_BASELINE,
}, async t => {
  const data=project()
  data.document.notes={'B:1':'合成备注'}
  const old=await setup(browser,{data,source:process.env.GHOSTFTIR_BASELINE})
  t.after(old.finish)
  const ui=await setup(browser,{data,appearance:look(22,'dark')})
  t.after(ui.finish)
  const outputs=async plugin=>{
    const saved=await snapshot(plugin)
    await plugin.clear()
    for(const format of ['png','csv','xlsx']) await plugin.run('export',{format})
    const requests=(await plugin.settle()).filter(m=>m.type==='worker').map(m=>m.params)
    assert.equal(requests.length,3)
    return { document:saved.saved, csv:saved.exported, dirty:saved.state.dirty, requests }
  }
  const baseline=await outputs(old)
  assert.deepEqual(await outputs(ui),baseline)
  await change(ui,look(12,'light'))
  assert.deepEqual(await outputs(ui),baseline)
})
