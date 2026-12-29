import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createRequire } from 'node:module'
import { once } from 'node:events'
import { join, resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { readFileSync, mkdirSync, readdirSync, mkdtempSync, rmdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
const root = fileURLToPath(new URL('../', import.meta.url))
const path = join(root, 'dist/verification'),
  evidence = join(path, 'standalone')
mkdirSync(evidence, { recursive: true })
const scratch = mkdtempSync(join(path, 'native-'))
const pkg = process.env.GHOSTFAMILY_TEST_ROOT ? resolve(process.env.GHOSTFAMILY_TEST_ROOT) : null
const cli = spawn(pkg ? join(pkg, process.platform === 'win32' ? 'node.exe' : 'node') : process.execPath,
  ['local-gui.mjs', '--test-stdio', ...(pkg ? ['--bundled'] : [])], {
    cwd: pkg || root, windowsHide: true, stdio: ['pipe', 'pipe', 'inherit'],
    env: { ...process.env, TMPDIR: scratch, TEMP: scratch, TMP: scratch },
  })
const ended = once(cli, 'exit')
const output = createInterface({ input: cli.stdout })
const { chromium } = createRequire(import.meta.url)(process.env.SPS_PLAYWRIGHT || 'playwright')
const params = JSON.parse(readFileSync(join(path, 'synthetic/fit.json')))
const standalone = JSON.parse(readFileSync(join(path, 'cli-fit.json'))).results[0]
let browser, page
const errors = []
const snap = (name) => page.screenshot({ path: join(evidence, name + '.png'), animations: 'disabled' })
const untilDraw = () =>
  page.evaluate(
    () =>
      new Promise((r) =>
        requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(() => r()))),
      ),
  )
const btn = (name) => page.getByRole('button', { name, exact: true }).first()
const field = (name) => page.getByLabel(name, { exact: true })
async function toggleAndWait(name, expected) {
  // 启动计算与提交结果都会重绘。对已脱离文档的旧控件重试 check 会再次提交并取消前一个 worker。
  const control = field(name)
  assert.equal(await control.isChecked(), !expected)
  let jobs = 0
  const count = (req) => {
    if (req.method() === 'POST' && new URL(req.url()).pathname.endsWith('/job')) jobs++
  }
  page.on('request', count)
  try {
    await control.click()
    await done()
    assert.equal(await control.isChecked(), expected)
    assert.equal(jobs, 1, name + ' 只应触发一次计算')
    console.log(name, 'one request, checked =', expected)
  } finally {
    page.off('request', count)
  }
}
const action = (key) =>
  page
    .locator('[data-act="' + key + '"]')
    .first()
    .click()
const write = async (sel, val) => page.locator(sel).fill(String(val))
const done = async () => {
  await untilDraw()
  await page.waitForFunction(
    () =>
      !document.querySelector('dialog[open]') &&
      !document.querySelector('.foot').innerText.includes('正在计算'),
    null,
    { timeout: 14000 },
  )
  await untilDraw()
  if (await page.locator('.issue').count()) throw Error(await page.locator('.issue').innerText())
}
const input = async (name, append = false, sample = '') => {
  await action(append ? 'append' : 'import')
  await field('光谱文件').setInputFiles(join(path, 'synthetic', name))
  if (sample) await write('#sample-name', sample)
  await btn(append ? '追加并显示' : '导入并显示').click()
  await done()
  await page.locator('.measured').first().waitFor()
}
async function measure() {
  return page.evaluate(() => {
    const issues = []
    const box = (n) => n.getBoundingClientRect()
    const inside = (a, b) =>
      b.left >= a.left - 0.6 &&
      b.top >= a.top - 0.6 &&
      b.right <= a.right + 0.6 &&
      b.bottom <= a.bottom + 0.6
    const cross = (a, b) =>
      a.left < b.right - 0.5 &&
      a.right > b.left + 0.5 &&
      a.top < b.bottom - 0.5 &&
      a.bottom > b.top + 0.5
    for (const el of document.querySelectorAll(
      'body,#root,.commands,.backrow,.pad,.side,.panelhead,.bigplot,.tile,.legend,.foot,.dialog',
    )) {
      if (el.scrollWidth > el.clientWidth + 1)
        issues.push(['overflow', el.className, el.scrollWidth, el.clientWidth])
    }
    for (const plot of document.querySelectorAll('.plot')) {
      if (!plot.querySelector('svg')) issues.push(['missing SVG', plot.dataset.id])
      const list = []
      for (const text of plot.querySelectorAll('text')) {
        const tag = text.closest('.plabel,.drag-value')?.querySelector('rect')
        const r = box(tag || text)
        if (!inside(box(plot), r)) issues.push(['outside', text.textContent])
        if (tag && !inside(r, box(text))) issues.push(['badge', text.textContent])
        for (const [name, old] of list)
          if (cross(r, old)) issues.push(['overlap', name, text.textContent])
        list.push([text.textContent, r])
      }
    }
    return issues
  })
}
async function sizes(name) {
  const before = await page.locator('.version').innerText()
  const failed = []
  for (const w of [1366, 790, 380]) {
    await page.setViewportSize({ width: w, height: 768 })
    for (const theme of ['light', 'dark'])
      for (const n of [12, 16, 22]) {
        await page.evaluate(
          ({ theme, n }) => {
            const el = document.documentElement
            el.dataset.spsTheme = theme
            for (const [k, v] of Object.entries({
              font: n,
              ui: n - 1,
              sub: n - 2,
              meta: Math.max(n - 3, 10),
              code: n,
            }))
              el.style.setProperty('--sps-' + k + '-size', v + 'px')
            const colors =
              theme === 'light'
                ? ['#ffffff', '#142e29', '#607673', '#dbe7e7', '#096b60', '#f4f8f7', '#ffffff']
                : ['#142126', '#ebf8f8', '#b1cac8', '#3b5151', '#75daca', '#223132', '#10262a']
            ;['surface', 'text', 'muted', 'border', 'accent', 'wash', 'on-accent'].forEach((k, i) =>
              el.style.setProperty('--sps-color-' + k, colors[i]),
            )
            document.fonts.dispatchEvent(new Event('loadingdone'))
          },
          { theme, n },
        )
        await untilDraw()
        const issues = await measure()
        if (issues.length) failed.push([w, theme, n, issues.slice(0, 4)])
        assert.equal(await page.locator('.version').innerText(), before)
        if (w !== 790 && n === 22 && theme === 'dark') await snap(name + '-' + w + '-' + theme + n)
      }
  }
  console.log(name, '18 combinations', JSON.stringify(failed.slice(0, 6)))
  if (failed.length) errors.push(...failed)
  await page.setViewportSize({ width: 1366, height: 900 })
  await page.evaluate(() => {
    document.documentElement.removeAttribute('style')
    document.documentElement.removeAttribute('data-sps-theme')
    document.fonts.dispatchEvent(new Event('loadingdone'))
  })
  await untilDraw()
}
try {
  const [line] = await Promise.race([
    once(output, 'line'),
    ended.then(() => {
      throw Error('GUI exited')
    }),
  ])
  const url = line.match(/http:\/\/127\.0\.0\.1:\d+\/[\w-]+\//)?.[0]
  assert(url)
  browser = await chromium.launch({ headless: true, executablePath: process.env.TEST_CHROME, channel: process.env.GHOST_BROWSER })
  page = await browser.newPage({ viewport: { width: 1366, height: 900 } })
  page.setDefaultTimeout(20000)
  page.on('pageerror', (e) => {
    console.error('page error', e.message)
    errors.push(e.message)
  })
  page.on('request', (r) => {
    if (!r.url().startsWith(url)) errors.push('unexpected request')
  })
  await page.goto(url)
  assert.equal(await page.evaluate(() => typeof window.SPS), 'undefined')
  assert.equal(await page.locator('html').evaluate((el) => getComputedStyle(el).fontSize), '14px')
  await input('C1s.vms', false, '合成样品 A')
  for (const p of params.peaks) {
    await btn('填初值').click()
    for (const [key, val] of [
      ['center', p.center],
      ['height', p.height],
      ['width', p.fwhm],
    ])
      await write('#' + key, val)
    await btn('添加并预览').click()
    await done()
    assert.equal(await page.locator('.derived').first().innerText(), '—')
  }
  await btn('优化拟合').click()
  await done()
  assert.equal(await page.locator('.metric').innerText(), 'RMSE 0.1462179 counts')
  for (const peak of standalone.peaks)
    assert(Math.abs(Number(await field(peak.id + ' 峰位').inputValue()) - peak.center) < 1e-6)
  console.log('independent GUI manual entry -> real optimized fit = CLI')
  await snap('fit')
  await sizes('fitted')
  await page.locator('.plabel[data-peak=P2]').click()
  await page.locator('tr.sel[data-peak=P2]').waitFor()
  const move = async (k, dx, dy) => {
    const r = await page
      .locator('[data-guide="' + k + '"] circle')
      .first()
      .boundingBox()
    const x = r.x + r.width / 2,
      y = r.y + r.height / 2
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x + dx, y + dy, { steps: 5 })
    const live = await page.locator('.drag-value').count()
    if (live) assert.deepEqual(await measure(), [])
    await page.mouse.up()
    await done()
    return live
  }
  for (const [k, fieldName, dx, dy] of [
    ['center', '峰位', 21, 0],
    ['height', '峰高', 0, 12],
    ['left', '半高宽', -17, 0],
    ['right', '半高宽', 12, 0],
  ]) {
    const input = field('P2 ' + fieldName),
      old = await input.inputValue()
    assert.equal(await move(k, dx, dy), 1)
    assert.notEqual(await input.inputValue(), old)
    await btn('撤销').click()
    await done()
    assert.equal(await input.inputValue(), old)
  }
  await toggleAndWait('固定 P2', true)
  assert.equal(await move('center', 10, 0), 0)
  await btn('撤销').click()
  await done()
  assert.equal(await field('固定 P2').isChecked(), false)
  await btn('峰间约束').click()
  await page.locator('#relation').selectOption('fwhm')
  await btn('应用约束').click()
  await done()
  assert.equal(await field('P1 半高宽').inputValue(), await field('P2 半高宽').inputValue())
  await btn('撤销').click()
  await done()
  console.log('four drag controls, fixed center, FWHM link and undo OK')
  await input('second.vms', true, '合成样品 B')
  await btn('设置初始峰').click()
  await write('#json', JSON.stringify(params))
  await btn('应用并计算').click()
  await done()
  await btn('比较样品').click()
  await btn('查看对照').click()
  await done()
  await btn('核对并计算拟合差值').click()
  await btn('已核对，计算差值').click()
  await done()
  const delta = await page.locator('tbody tr:first-child td:nth-child(2)').innerText()
  assert(Math.abs(Number(delta) + 0.23) < 0.001)
  await btn('错位').click()
  await done()
  await snap('compare')
  await sizes('compare')
  console.log('comparison on two independent fits', delta, 'eV')
  await input('survey.npl', true, '合成样品 A')
  await btn('全谱寻峰').click()
  await done()
  assert.equal(await page.locator('.tablebox tbody tr').count(), 2)
  await btn('积分区间与 RSF').click()
  const q = {
    lines: [
      { element: 'C', line: '1s', region: [277, 292], q: true, rsf: 1 },
      { element: 'O', line: '1s', region: [525, 539], q: true, rsf: 2 },
    ],
    rsf_source: 'synthetic arithmetic test only',
  }
  await write('#json', JSON.stringify(q))
  await btn('计算并核对').click()
  await done()
  await btn('确认 Q 和因子来源').click()
  await btn('已核对，计算原子百分比').click()
  await done()
  assert.match(await page.locator('tbody tr:first-child td:last-child').innerText(), /%/)
  await toggleAndWait('计入 O 1s', false)
  assert.equal(await page.locator('tbody tr:first-child td:last-child').innerText(), '—')
  await snap('survey')
  await btn('六格总览').click()
  await done()
  assert.equal(await page.locator('.tile').count(), 6)
  assert.equal(await page.locator('.tile svg.measured,.tile .measured').count(), 2)
  await sizes('grid')
  await btn('管理谱区').click()
  await page.locator('[data-slot="1"]').selectOption('')
  await btn('应用布局').click()
  await done()
  assert.equal(await page.locator('.tile.empty').count(), 5)
  console.log('survey candidates, explicit Q+RSF, confirmation invalidation, six slots OK')
  const beforeCancel = await page.locator('.version').innerText()
  await btn('导入光谱').click()
  await field('光谱文件').setInputFiles(join(path, 'synthetic', 'C1s.vms'))
  const prompt = page.waitForEvent('dialog')
  const clicking = btn('导入并显示').click()
  const warning = await prompt
  assert.match(warning.message(), /未保存/)
  await warning.dismiss()
  await clicking
  await btn('取消').click()
  assert.equal(await page.locator('.version').innerText(), beforeCancel)
  console.log('independent GUI replacement cancelled without losing work')
  await btn('参考库').click()
  await btn('查询').click()
  await page.locator('dialog pre').waitFor()
  await btn('关闭').click()
  assert.deepEqual(errors, [])
} catch (e) {
  if (page) {
    console.error((await page.locator('body').innerText()).slice(-600))
    await snap('failure')
  }
  throw e
} finally {
  await browser?.close()
  cli.stdin.end()
  await ended
}
assert.deepEqual(readdirSync(scratch), [])
rmdirSync(scratch)
console.log('PASS, all standalone jobs released')
