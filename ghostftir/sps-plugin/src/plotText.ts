import { useEffect, useMemo, useState } from 'react'

// Match the SVG's CSS fonts in CSS pixels. Widths include fallback glyphs
// (in particular the middle dot, Chinese titles and superscript units).
function plotText() {
  const style = getComputedStyle(document.documentElement)
  const context = document.createElement('canvas').getContext('2d')!
  const mono = style.getPropertyValue('--mono')
  function font(role: string, weight: number, family: string) {
    const size = parseFloat(style.getPropertyValue(role))
    const font = weight + ' ' + size + 'px ' + family
    return {
      size,
      height: Math.ceil(size * 1.45),
      width(value: string) {
        context.font = font
        const m = context.measureText(value)
        return Math.ceil(Math.max(m.width, m.actualBoundingBoxLeft + m.actualBoundingBoxRight))
      },
    }
  }
  return {
    ticks: font('--meta', 400, mono),
    badge: font('--code', 600, mono),
    title: font('--ui', 400, style.fontFamily),
  }
}
export function usePlotText() {
  const [fonts, loaded] = useState(0)
  useEffect(() => {
    const done = () => loaded(n => n + 1)
    document.fonts.addEventListener('loadingdone', done)
    return () => document.fonts.removeEventListener('loadingdone', done)
  }, [])
  return useMemo(plotText, [SPS.appearance, fonts])
}
