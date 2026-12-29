// 独立 GUI 和合成测试共用。SPS 仍由宿主管理运行边界。
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { access, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { dirname, basename, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(fileURLToPath(import.meta.url))
const windows = process.platform === 'win32'

export function interpreter(dir, development = false) {
  return windows
    ? join(dir, ...(development ? ['Scripts'] : []), 'python.exe')
    : join(dir, 'bin', development ? 'python' : 'python3.11')
}

export async function runtimeFor(packageDir) {
  const packaged = packageDir && resolve(packageDir)
  const python = packaged
    ? interpreter(join(packaged, 'python'))
    : process.env.GHOSTXPS_PYTHON || interpreter(join(root,
      existsSync(join(root, '../.venv-uv')) ? '../.venv-uv' : '../.venv'), true)
  const runner = join(packaged || root, 'runner.py')
  await Promise.all([access(python), access(runner)])
  return { python, runner }
}

function environment(dir) {
  const common = {
    HOME: dir, TMPDIR: dir, TMP: dir, TEMP: dir, MPLCONFIGDIR: join(dir, 'mpl'),
    OPENBLAS_NUM_THREADS: '1', OMP_NUM_THREADS: '1', MPLBACKEND: 'Agg',
  }
  if (windows) {
    const SystemRoot = process.env.SystemRoot
    return { ...common, SystemRoot, USERPROFILE: dir, PATH: join(SystemRoot, 'System32') }
  }
  return { ...common, LANG: 'C.UTF-8', PATH: '/usr/bin:/bin' }
}

export async function runWorker({ python, runner }, base, request, files, signal, timeout = 300000) {
  const stop = AbortSignal.timeout(timeout)
  const cancelled = signal ? AbortSignal.any([stop, signal]) : stop
  cancelled.throwIfAborted()
  const dir = await mkdtemp(join(base, 'job-'))
  try {
    await writeFile(join(dir, 'request.json'), JSON.stringify(request))
    for (const [i, file] of files.entries()) {
      cancelled.throwIfAborted()
      await writeFile(join(dir, 'input-' + i), new Uint8Array(await file.arrayBuffer()))
    }
    cancelled.throwIfAborted()
    const child = spawn(python, ['-I', '-B', runner], {
      cwd: dir, windowsHide: true, stdio: 'ignore', env: environment(dir),
    })
    const abort = () => child.kill('SIGKILL')
    cancelled.addEventListener('abort', abort, { once: true })
    try {
      // 等待进程实际退出并关闭句柄，尤其在 Windows 上不能立即回收目录。
      const [status] = await once(child, 'close')
      cancelled.throwIfAborted()
      if (status !== 0) throw Error('worker exited with status ' + status)
      return await readFile(join(dir, 'response.json'))
    } finally {
      cancelled.removeEventListener('abort', abort)
    }
  } finally {
    if (dirname(resolve(dir)) !== resolve(base) || !basename(dir).startsWith('job-'))
      throw Error('Unexpected temporary directory')
    await rm(dir, { recursive: true, force: true, maxRetries: 5 })
  }
}
