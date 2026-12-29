// 只读选中插件的版本。Windows、Linux 和 macOS 均显式传参，避免选到别的 Python。
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../../', import.meta.url))
const [name, host] = process.argv.slice(2)
if (!/^ghost[a-z0-9_]+$/.test(name) || !host) throw Error('请指定插件名和目标运行器')
const version = readFileSync(join(root, name, '.python-version'), 'utf8').trim()
if (!/^\d+\.\d+\.\d+$/.test(version)) throw Error('请精确锁定解释器的三个版本号')
execFileSync('uv', [
  'run', '--no-project', '--managed-python', '--python', version,
  'tools/verification/native.py', name, host,
], { cwd: root, stdio: 'inherit', windowsHide: true })
