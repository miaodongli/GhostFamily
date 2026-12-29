import { build } from 'vite'
import { readFile, writeFile } from 'node:fs/promises'
await build({
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  build: {
    lib: {
      entry: 'src/main.tsx',
      formats: ['iife'],
      name: 'GhostFTIR',
      fileName: () => 'editor.js',
      cssFileName: 'editor',
    },
    cssCodeSplit: false,
    target: 'es2022',
    // The output directory also holds earlier versioned offline archives.
    emptyOutDir: false,
  },
})
const [sdk, js, css] = await Promise.all(
  ['v1.js', 'dist/editor.js', 'dist/editor.css'].map((p) => readFile(p, 'utf8')),
)
await writeFile(
  'dist/index.html',
  `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"/><title>GhostFTIR</title><style>${css}</style><body><div id="root"></div><script>${sdk};\n${js.replace(/<\/script/gi, '<\\/script')}</script></body></html>`,
)
