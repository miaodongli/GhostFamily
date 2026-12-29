// Local browser adapter only. The SPS archive does not include this file.
function localBridge() {
  let api
  const calls = new Set()
  async function request(call, op, params, files, signal) {
    const id = crypto.randomUUID()
    const body = new FormData()
    body.append(
      'request',
      JSON.stringify({ id, operation: op, params, files: files.map((f) => f.name) }),
    )
    files.forEach((file) => body.append('input', file))
    const abort = () => fetch('./cancel/' + id, { method: 'POST', keepalive: true }).catch(() => {})
    const stop = signal ? AbortSignal.any([call, signal]) : call
    stop.throwIfAborted()
    stop.addEventListener('abort', abort, { once: true })
    try {
      const response = await fetch('./job', { method: 'POST', body, signal: stop })
      if (!response.ok) throw Error('本地计算未完成，请检查运行环境或文件大小。')
      return await response.json()
    } finally {
      stop.removeEventListener('abort', abort)
    }
  }
  window.addEventListener('beforeunload', (e) => {
    if (api?.snapshot().dirty || calls.size) {
      e.preventDefault()
      e.returnValue = ''
    }
  })
  window.addEventListener('pagehide', () => calls.forEach((c) => c.abort()))
  return {
    attach(impl) {
      api = impl
    },
    state() {},
    changed() {},
    async action(op, params, files = []) {
      if (op === 'open' || op === 'import') {
        if (calls.size) throw Error('请等待当前操作结束，或停止计算后再切换工程。')
        if (
          api.snapshot().dirty &&
          !window.confirm('当前工程有未保存的修改。切换会丢弃这些修改，确定继续吗？')
        ) {
          throw Object.assign(Error('已取消'), { code: 'cancelled' })
        }
      }
      const cancel = new AbortController()
      calls.add(cancel)
      try {
        const output = op === 'save' || op === 'export'
        const ext = op === 'save' ? 'gxps.json' : params.format
        const handle =
          output && window.showSaveFilePicker
            ? await window.showSaveFilePicker({ suggestedName: 'GhostXPS.' + ext })
            : null
        const result = await api.execute(op, params, {
          actor: 'human',
          files,
          signal: cancel.signal,
          run: (p, f = [], s) => request(cancel.signal, op, p, f, s),
        })
        if (output) {
          if (handle) {
            const stream = await handle.createWritable()
            await stream.write(result.output)
            await stream.close()
            if (op === 'save') api.saved(handle.name, result.version)
          } else {
            const a = document.createElement('a')
            a.download = result.name
            a.href = URL.createObjectURL(result.output)
            a.click()
            setTimeout(() => URL.revokeObjectURL(a.href), 60000)
          }
        }
        return result
      } catch (e) {
        if (e.name === 'AbortError') throw Object.assign(Error('已取消'), { code: 'cancelled' })
        throw e
      } finally {
        calls.delete(cancel)
      }
    },
  }
}
