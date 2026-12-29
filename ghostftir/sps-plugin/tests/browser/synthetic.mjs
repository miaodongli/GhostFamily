import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const require = createRequire(import.meta.url)
const { chromium } = require(process.env.SPS_PLAYWRIGHT || 'playwright')
export const root = fileURLToPath(new URL('../../', import.meta.url))
export const launch = () => chromium.launch({ headless: true, executablePath: process.env.TEST_CHROME, channel: process.env.GHOST_BROWSER })

// Entirely synthetic. No SPS installation, filesystem importer, model or scientific worker.
export function project(values = [10, 20]) {
  const samples = values.map((min_spacing, i) => {
    const id = String.fromCharCode(65 + i)
    const position = i ? 1738.42 : 1655.37
    const raw = {
      id, unit: 'absorbance', x: [400, position, 4000], y: [0, 1, 0],
      meta: { source_sha256: String(i).repeat(64) }, history: [],
    }
    const peak = {
      index: 1, position, selected: true, height: 1, prominence: 1, width_cm1: 100,
      snr: 2, detection_area: 20, area_region: [position - 50, position + 50],
    }
    return {
      raw, name: id + '.synthetic',
      analysis: {
        curve: raw, peaks: [peak], config: { peaks: { min_spacing } }, revision: 1,
        engine: '0.2.0', time: (i + 1) * 1000, bands: [], baselines: [], warnings: [],
      },
    }
  })
  return {
    format: 'ghostftir', schema: 1, document: {
      engine: '0.2.0', samples, selected: samples.map(s => s.raw.id), notes: {},
      view: { stack: true, hidden: [], range: null, pinned: null },
    },
  }
}

export async function setup(browser, { data = project(), appearance, width = 1366, height = 768,
  source = process.env.GHOSTFAMILY_TEST_ROOT ? resolve(process.env.GHOSTFAMILY_TEST_ROOT, 'index.html')
    : process.env.GHOSTFTIR_PAGE || 'dist/index.html' } = {}) {
  const page = await browser.newPage({ viewport: { width, height } })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  page.setDefaultTimeout(4500)
  const html = readFileSync(resolve(root, source), 'utf8')
  await page.route('**/*', route => route.request().url() === 'http://127.0.0.1/'
    ? route.fulfill({ contentType: 'text/html', body: '<style>body{margin:0}iframe{border:0;display:block;width:100vw;height:100vh}</style><iframe sandbox="allow-scripts"></iframe>' })
    : route.abort())
  await page.goto('http://127.0.0.1/')
  // Exercise the shipped GUI + SDK in an opaque frame. Only the other end of the port is simulated.
  await page.evaluate(({ html, data, appearance }) => {
    const frame = document.querySelector('iframe')
    const { port1, port2 } = new MessageChannel()
    const instance = 'synthetic'
    let seq = 0
    const pending = new Map()
    window.messages = []
    window.isSettled = () => pending.size === 0
    window.post = m => port1.postMessage({ instance, ...m })
    window.execute = (operation, params = {}, actor = 'agent', files = []) => new Promise(resolve => {
      const call = 'op' + ++seq
      pending.set(call, resolve)
      post({ type: 'execute', document: 'demo', operation, params, call, actor, files })
    })
    port1.onmessage = async ({ data: m }) => {
      if (m.instance !== instance) throw Error('Mismatched instance')
      window.messages.push(m)
      const respond = result => post({ type: 'response', id: m.id, result })
      if (m.type === 'manual') respond(await execute(m.operation, m.params, 'human', m.files))
      if (m.type === 'reply') {
        pending.get(m.call)(m.result)
        pending.delete(m.call)
      }
      if (m.type === 'worker') {
        // Compare the requests byte-for-byte. verify_archive.py tests real exports separately.
        if (m.params.format) return respond({ content: btoa('synthetic') })
        const { raw, config } = m.params
        if (raw) {
          const src = data.document.samples.find(s => s.raw.id === raw.id)
          respond({ engine: '0.2.0', sample: { ...src.analysis, config } })
        } else respond({ comparisons: [], differences: [] })
      }
    }
    frame.onload = () => frame.contentWindow.postMessage({ type: 'sps/1', instance, appearance }, '*', [port2])
    frame.srcdoc = html
  }, { html, data, appearance })
  await page.waitForFunction(() => messages.some(m => m.type === 'ready'))
  const ready = await page.evaluate(() => messages.find(m => m.type === 'ready'))
  const opened = await page.evaluate(async data => execute('open', {}, 'agent',
    [new File([JSON.stringify(data)], 'demo.gftir.json')]), data)
  assert.equal(opened.ok, true, JSON.stringify(opened))
  const f = page.frameLocator('iframe')
  const btn = name => f.getByRole('button', { name, exact: true })
  const field = name => f.getByLabel(name, { exact: true })
  const run = async (op, params, actor) => {
    const result = await page.evaluate(([op, params, actor]) => execute(op, params, actor), [op, params, actor])
    assert.equal(result.ok, true, result.summary)
    return result
  }
  // Wait for the UI's asynchronous port round trip, then for the next render.
  const settle = async () => {
    await page.evaluate(() => new Promise(r => requestAnimationFrame(() => r())))
    await page.waitForFunction(() => isSettled() && messages.filter(m => m.type === 'manual').length <=
      messages.filter(m => m.type === 'reply').length)
    await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))))
    return page.evaluate(() => messages.map(({ type, operation, params, affects, summary, state, result }) =>
      ({ type, operation, params, affects, summary, state, ok: result?.ok, error: !result?.ok && result?.summary })))
  }
  const clear = () => page.evaluate(() => { messages.length = 0 })
  await field('最小峰距').waitFor()
  await clear()
  const finish = async () => {
    await page.close()
    assert.deepEqual(errors, [])
  }
  return { page, f, field, btn, ready, run, settle, clear, finish }
}
