// Loopback-only, foreground GUI for a trusted local checkout. No folder access API.
// 开发环境使用各平台原生 Node，离线包使用同目录的运行时。
import { createServer } from 'node:http'
import { runWorker, runtimeFor } from './worker-host.mjs'
import { tmpdir } from 'node:os'
import { once } from 'node:events'
import { Readable } from 'node:stream'
import { randomUUID } from 'node:crypto'
import { readFile, mkdtemp, rmdir } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(fileURLToPath(import.meta.url))
const packaged = process.argv.includes('--bundled')
const runtime = await runtimeFor(packaged ? root : process.env.GHOSTXPS_PACKAGE)
const page = await readFile(join(root, packaged ? 'local.html' : 'dist/local.html'))
const base = await mkdtemp(join(tmpdir(), 'ghostxps-gui-'))
const key = '/' + randomUUID() + '/'
const jobs = new Map()
const manifest = JSON.parse(await readFile(join(root, 'sps.json')))
const ops = new Set(manifest.operations.map((o) => o.id))
let origin,
  exiting = false
const headers = {
  'Cache-Control': 'no-store',
  'Referrer-Policy': 'no-referrer',
  'Content-Security-Policy':
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
  'X-Content-Type-Options': 'nosniff',
}
async function compute(req, res) {
  if (!(
    Number(req.headers['content-length']) > 0 &&
    Number(req.headers['content-length']) < 128 * 1024 * 1024
  ))
    throw Error()
  const form = await new Request(origin + req.url, {
    method: 'POST',
    headers: req.headers,
    body: Readable.toWeb(req),
    duplex: 'half',
  }).formData()
  const request = JSON.parse(form.get('request'))
  const files = form.getAll('input')
  const id = request.id
  if (
    exiting ||
    res.destroyed ||
    !ops.has(request.operation) ||
    files.length > 512 ||
    !Array.isArray(request.files) ||
    request.files.length !== files.length ||
    !/^[0-9a-f-]{36}$/.test(id) ||
    jobs.has(id)
  )
    throw Error()
  const ctrl = new AbortController()
  jobs.set(id, ctrl)
  res.on('close', () => ctrl.abort())
  try {
    const reply = await runWorker(runtime, base, request, files, ctrl.signal)
    res.writeHead(200, { ...headers, 'Content-Type': 'application/json' }).end(reply)
  } finally {
    jobs.delete(id)
    await release()
  }
}

let released = false
async function release() {
  if (!released && exiting && jobs.size === 0) {
    released = true
    await rmdir(base)
  }
}
const server = createServer(async (req, res) => {
  try {
    if (exiting || req.headers.host !== origin.slice(7) || !req.url.startsWith(key)) throw Error()
    const path = req.url.slice(key.length)
    if (req.method === 'GET' && !path) {
      res.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8' }).end(page)
      return
    }
    if (req.method !== 'POST' || req.headers.origin !== origin) throw Error()
    if (path.startsWith('cancel/')) {
      jobs.get(path.slice(7))?.abort()
      res.writeHead(204, headers).end()
      return
    }
    if (path !== 'job') throw Error()
    await compute(req, res)
  } catch {
    if (!res.headersSent) res.writeHead(400, headers)
    res.end()
  }
})
server.listen(0, '127.0.0.1')
await once(server, 'listening')
origin = 'http://127.0.0.1:' + server.address().port
console.log('GhostXPS ' + manifest.version + '  ' + origin + key)
function close() {
  exiting = true
  for (const ctrl of jobs.values()) ctrl.abort()
  server.close()
  server.closeAllConnections()
  void release()
}
process.on('SIGINT', close)
process.on('SIGTERM', close)
if (process.argv.includes('--test-stdio')) {
  process.stdin.resume()
  process.stdin.on('end', close)
}
