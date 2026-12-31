// Opaque iframe + MessageChannel. One synthetic import uses the packaged native
// worker. The read operation uses the same unsaved document. No running host.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { chromium } from 'playwright-core'

const { html, fixture, cmd, job, env } = JSON.parse(readFileSync(0, 'utf8'))
const browser = await chromium.launch({
  headless: true,
  ...(process.env.TEST_CHROME ? { executablePath: process.env.TEST_CHROME } : { channel: 'chrome' }),
})
try {
  const page = await browser.newPage()
  const errors = []
  let calls = 0
  page.on('pageerror', err => errors.push(err.message))
  await page.route('**/*', route => {
    if (route.request().url() === 'http://127.0.0.1/' && route.request().isNavigationRequest())
      return route.fulfill({ contentType: 'text/html', body: '<iframe sandbox="allow-scripts" width="1160" height="720"></iframe>' })
    errors.push('Unexpected external request')
    return route.abort()
  })
  await page.goto('http://127.0.0.1/')
  await page.exposeFunction('runImport', ({ files, params, document, instance }) => {
    assert.equal(++calls, 1)
    assert.deepEqual(files, [{ name: fixture.name, text: fixture.text }])
    const request = { operation: 'import', files: [fixture.name], params, document, instance, job: 'gui' }
    writeFileSync(join(job, 'request.json'), JSON.stringify(request), { flag: 'wx' })
    writeFileSync(join(job, 'input-0'), files[0].text, { flag: 'wx' })
    execFileSync(cmd[0], cmd.slice(1), { cwd: job, env, windowsHide: true, timeout: 60000, stdio: ['ignore', 'pipe', 'pipe'] })
    return JSON.parse(readFileSync(join(job, 'response.json'), 'utf8'))
  })
  const result = await page.evaluate(async ({ html, fixture }) => {
    const frame = document.querySelector('iframe')
    const { port1, port2 } = new MessageChannel()
    const instance = 'synthetic', doc = 'test-doc'
    const send = m => port1.postMessage({ ...m, instance, document: doc })
    return new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(Error('SPS message timeout')), 75000)
      let start, state, after
      port1.onmessage = async ({ data: m }) => {
        try {
          if (m.instance !== instance) throw Error('Unexpected instance')
          if (m.type === 'ready') {
            start = m.state
            send({ type: 'execute', operation: 'import', params: fixture.params, actor: 'human',
              call: 'load', files: [new File([fixture.text], fixture.name)] })
          } else if (m.type === 'worker') {
            if (m.call !== 'load' || m.document !== doc) throw Error('Unexpected worker')
            const files = await Promise.all(m.files.map(async f => ({ name: f.name, text: await f.text() })))
            const result = await window.runImport({ params: m.params, files, document: doc, instance })
            send({ type: 'response', id: m.id, result })
          } else if (m.type === 'state') {
            state = m.state
          } else if (m.type === 'reply') {
            if (m.document !== doc || !m.result.ok) throw Error(m.result.code)
            if (m.call === 'load') {
              after = state
              send({ type: 'execute', call: 'read', operation: fixture.read, actor: 'agent',
                files: [], params: fixture.query })
            } else if (m.call === 'read') {
              clearTimeout(timeout)
              port1.close()
              resolve({ start, after, state, read: Boolean(m.result.data) })
            }
          }
        } catch (error) { reject(error) }
      }
      frame.onload = () => frame.contentWindow.postMessage({ type: 'sps/1', instance }, '*', [port2])
      frame.srcdoc = html
    })
  }, { html, fixture })
  assert.equal(calls, 1)
  assert.equal(result.start.dirty, false)
  assert.equal(result.after.dirty, true)
  assert.ok(result.after.version > result.start.version)
  assert.equal(result.state.version, result.after.version)
  assert.equal(result.state.dirty, true)
  assert.equal(result.read, true)
  assert.deepEqual(errors, [])
  console.log('SPS v1 GUI: ready, import, native run, state, read and reply OK')
} finally {
  await browser.close()
}
