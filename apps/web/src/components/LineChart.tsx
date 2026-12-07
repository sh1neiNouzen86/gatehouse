import { useEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent, MouseEvent } from 'react'

export type LinePoint = { x: number; y: number | null }
export type LineSeries = { name: string; color?: string; points: LinePoint[] }

export type LineChartProps = {
  series: LineSeries[]
  height?: number
  unit?: string
  yMin?: number
}

const PALETTE = ['#ededed', '#a1a1a6', '#85858b', '#5c5c62']

function formatMs(v: number): string {
  if (v >= 1000) return (v / 1000).toFixed(1) + ' s'
  if (v >= 10) return Math.round(v) + ' ms'
  return v.toFixed(1) + ' ms'
}

function formatTime(x: number, seconds = false): string {
  const d = new Date(x)
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  if (!seconds) return hh + ':' + mm
  return hh + ':' + mm + ':' + String(d.getSeconds()).padStart(2, '0')
}

function seriesColor(s: LineSeries, i: number): string {
  return s.color ?? PALETTE[i % PALETTE.length]
}

export default function LineChart({ series, height, unit, yMin }: LineChartProps) {
  const chartHeight = height ?? 220
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const [width, setWidth] = useState(720)
  const [hover, setHover] = useState<number | null>(null)
  useEffect(() => {
    const el = wrapRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver((entries) => {
      const w = entries[0].contentRect.width
      if (w > 0) setWidth(w)
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [series])
  const xs = useMemo(() => {
    const set = new Set<number>()
    for (const s of series) for (const p of s.points) set.add(p.x)
    return [...set].sort((a, b) => a - b)
  }, [series])
  const yValues = useMemo(() => {
    const out: number[] = []
    for (const s of series) for (const p of s.points) if (p.y !== null) out.push(p.y)
    return out
  }, [series])
  const hasData = xs.length > 0 && yValues.length > 0
  const xMin = hasData ? xs[0] : 0
  const xMax = hasData ? xs[xs.length - 1] : 1
  const yMinVal = hasData ? (yMin ?? Math.min(0, ...yValues)) : 0
  let yMaxVal = hasData ? Math.max(...yValues) : 1
  if (yMaxVal <= yMinVal) yMaxVal = yMinVal + 1
  yMaxVal = yMaxVal + (yMaxVal - yMinVal) * 0.05
  const left = 52
  const right = 12
  const top = 12
  const bottom = 26
  const plotW = Math.max(10, width - left - right)
  const plotH = Math.max(10, chartHeight - top - bottom)
  const xScale = (x: number): number => left + ((x - xMin) / (xMax - xMin || 1)) * plotW
  const yScale = (y: number): number => top + (1 - (y - yMinVal) / (yMaxVal - yMinVal)) * plotH
  const ticks = [0, 1, 2, 3].map((i) => yMinVal + (i * (yMaxVal - yMinVal)) / 3)
  const xLabels = useMemo(() => {
    if (xs.length === 0) return []
    const step = Math.max(1, Math.ceil(xs.length / 5))
    return xs.filter((_, i) => i % step === 0)
  }, [xs])
  const nearest = (clientX: number, rect: DOMRect): number => {
    const svgX = (clientX - rect.left) * (width / rect.width)
    let best = 0
    let bestDist = Infinity
    xs.forEach((x, i) => {
      const d = Math.abs(xScale(x) - svgX)
      if (d < bestDist) { bestDist = d; best = i }
    })
    return best
  }
  const onMove = (e: MouseEvent<SVGSVGElement>): void => {
    const rect = e.currentTarget.getBoundingClientRect()
    setHover(nearest(e.clientX, rect))
  }
  const onKey = (e: KeyboardEvent<HTMLDivElement>): void => {
    if (xs.length === 0) return
    if (e.key === 'ArrowLeft') setHover((h) => Math.max(0, (h ?? 0) - 1))
    else if (e.key === 'ArrowRight') setHover((h) => Math.min(xs.length - 1, (h ?? 0) + 1))
    else if (e.key === 'Home') setHover(0)
    else if (e.key === 'End') setHover(xs.length - 1)
  }
  if (!hasData) {
    return <div ref={wrapRef} className='py-8 text-center text-sm text-ink-3'>No data in this window</div>
  }
  const summary = 'Line chart with ' + series.length + ' series and ' + xs.length + ' points' + (unit ? ', unit ' + unit : '')
  const hoverX = hover !== null ? xs[hover] : null
  const tipLeft = hoverX !== null ? Math.min(Math.max(xScale(hoverX), 90), width - 90) : 0
  return (
    <div ref={wrapRef} tabIndex={0} onKeyDown={onKey} className='relative w-full outline-none'>
      <div className='mb-2 flex flex-wrap gap-4'>
        {series.map((s, i) => (
          <span key={s.name + i} className='flex items-center gap-1.5 text-xs text-ink-2'>
            <span aria-hidden='true' className='inline-block h-2.5 w-2.5 rounded-sm' style={{ backgroundColor: seriesColor(s, i) }} />
            {s.name}
          </span>
        ))}
      </div>
      <svg role='img' aria-label={summary} width={width} height={chartHeight} className='block w-full' onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        {ticks.map((t, i) => (
          <g key={i}>
            <line x1={left} x2={width - right} y1={yScale(t)} y2={yScale(t)} stroke='#2a2a2d' strokeWidth={1} />
            <text x={left - 8} y={yScale(t) + 4} textAnchor='end' fontSize={11} fill='#85858b'>{formatMs(t)}</text>
          </g>
        ))}
        {xLabels.map((x) => (
          <text key={x} x={xScale(x)} y={chartHeight - 6} textAnchor='middle' fontSize={11} fill='#85858b'>{formatTime(x, xMax - xMin < 10 * 60 * 1000)}</text>
        ))}
        {series.map((s, si) => {
          const segs: LinePoint[][] = []
          let cur: LinePoint[] = []
          for (const p of s.points) {
            if (p.y === null) { if (cur.length > 0) segs.push(cur); cur = [] } else cur.push(p)
          }
          if (cur.length > 0) segs.push(cur)
          return segs.map((seg, gi) => {
            const d = seg.map((p, i) => (i === 0 ? 'M' : 'L') + xScale(p.x).toFixed(1) + ' ' + yScale(p.y as number).toFixed(1)).join(' ')
            return <path key={si + '-' + gi} d={d} fill='none' stroke={seriesColor(s, si)} strokeWidth={1.5} />
          })
        })}
        {hoverX !== null && (
          <g>
            <line x1={xScale(hoverX)} x2={xScale(hoverX)} y1={top} y2={top + plotH} stroke='#a1a1a6' strokeWidth={1} strokeDasharray='3 3' />
            {series.map((s, si) => {
              const p = s.points.find((q) => q.x === hoverX)
              if (!p || p.y === null) return null
              return <circle key={si} cx={xScale(p.x)} cy={yScale(p.y)} r={3.5} fill={seriesColor(s, si)} stroke='#141415' strokeWidth={1} />
            })}
          </g>
        )}
      </svg>
      {hover !== null && hoverX !== null && (
        <div className='pointer-events-none absolute z-10 rounded-lg border border-slate-800 bg-raised px-3 py-2 text-xs shadow-lg' style={{ left: tipLeft, top: 8, transform: 'translateX(-50%)' }}>
          <div className='font-mono text-ink-3'>{formatTime(hoverX, true)}</div>
          {series.map((s, si) => {
            const p = s.points.find((q) => q.x === hoverX)
            return (
              <div key={si} className='flex items-center gap-2 text-ink-2'>
                <span aria-hidden='true' className='inline-block h-2 w-2 rounded-sm' style={{ backgroundColor: seriesColor(s, si) }} />
                <span>{s.name}</span>
                <span className='font-mono text-ink'>{p && p.y !== null ? formatMs(p.y) : '—'}</span>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
