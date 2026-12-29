import { readFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { Script } from 'node:vm'
process.chdir(fileURLToPath(new URL('.', import.meta.url)))
const read = (p) => readFileSync(p, 'utf8')
const sdk = read('v1.js')
const { version } = JSON.parse(read('sps.json'))
if (version !== JSON.parse(read('package.json')).version) throw Error('Plugin version mismatch')
const engine = read('../src/ghostxps/__init__.py').match(/^__version__ = "([\d.]+)"/m)?.[1]
if (!engine || !read('src/project.mjs').includes("const engine = '" + engine + "'"))
  throw Error('Validate this engine version before updating the project adapter')
if (!sdk.includes('appearanceChanged') || !sdk.includes('appearance/1'))
  throw Error('Missing appearance SDK')
const code = ['project', 'icons', 'plot', 'ui']
  .map((n) => read('src/' + n + '.mjs').replace(/^export function /gm, 'function '))
  .join('\n')
for (const [target, head, bridge] of [
  ['index', sdk, 'window.SPS'],
  ['local', read('src/local.mjs'), 'localBridge()'],
]) {
  const script = head + '\n;(()=>{\n"use strict";\nconst bridge=' + bridge + ';\n' + code + '\n})();'
  new Script(script)
  const html = `<!doctype html><html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GhostXPS ${version}</title><style>${read('src/style.css')}</style></head>
<body><div id="root"></div><input type="file" id="open-file" hidden aria-label="打开工程文件" accept=".json"><dialog id="dialog"></dialog>
<script>${script.replace(/<\/script/gi, '<\\/script')}</script></body></html>`
  mkdirSync('dist', { recursive: true })
  writeFileSync('dist/' + target + '.html', html)
  console.log('GhostXPS', version, target, 'HTML bytes', Buffer.byteLength(html))
}
