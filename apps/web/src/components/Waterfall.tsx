import { useMemo } from 'react'

export type WaterfallSpan = {
  span_id: string
  parent_id: string | null
  name: string
  kind: string
  started_at: string
  duration_ms: number
  status: string
}

export type WaterfallProps = { spans: WaterfallSpan[] }

function formatMs(v: number): string {
  if (v >= 1000) return (v / 1000).toFixed(1) + ' s'
  if (v >= 10) return Math.round(v) + ' ms'
  return v.toFixed(1) + ' ms'
}

function isError(status: string): boolean {
  const s = status.toLowerCase()
  return s === 'error' || s === 'failed' || s === 'failure'
}

type Row = { span: WaterfallSpan; depth: number; startMs: number }

export default function Waterfall({ spans }: WaterfallProps) {
  const rows = useMemo((): Row[] => {
    const byId = new Map<string, WaterfallSpan>()
    for (const s of spans) byId.set(s.span_id, s)
    const sorted = [...spans].sort((a, b) => Date.parse(a.started_at) - Date.parse(b.started_at))
    const depthOf = (s: WaterfallSpan): number => {
      let depth = 0
      let cur = s
      const seen = new Set<string>([cur.span_id])
      while (cur.parent_id !== null && byId.has(cur.parent_id) && depth < 20) {
        const parent = byId.get(cur.parent_id) as WaterfallSpan
        if (seen.has(parent.span_id)) break
        seen.add(parent.span_id)
        depth += 1
        cur = parent
      }
      return depth
    }
    return sorted.map((s) => ({ span: s, depth: depthOf(s), startMs: Date.parse(s.started_at) || 0 }))
  }, [spans])
  if (rows.length === 0) {
    return <div className='py-8 text-center text-sm text-ink-3'>No spans in this trace</div>
  }
  const traceStart = Math.min(...rows.map((r) => r.startMs))
  const traceEnd = Math.max(...rows.map((r) => r.startMs + Math.max(0, r.span.duration_ms)))
  const total = Math.max(1, traceEnd - traceStart)
  const summary = 'Waterfall with ' + rows.length + ' spans, total ' + formatMs(total)
  const axisTicks = [0, 0.25, 0.5, 0.75, 1]
  return (
    <div role='img' aria-label={summary} className='w-full'>
      <div className='flex items-center gap-2'>
        <div className='w-60 shrink-0' />
        <div className='relative h-5 flex-1'>
          {axisTicks.map((f) => (
            <span key={f} className='absolute top-0 whitespace-nowrap font-mono text-[11px] text-ink-3' style={{ left: (f * 100) + '%', transform: f === 1 ? 'translateX(-100%)' : 'translateX(-50%)' }}>{formatMs(f * total)}</span>
          ))}
        </div>
        <div className='w-20 shrink-0' />
      </div>
      <div className='mt-1 space-y-1'>
        {rows.map((r) => {
          const leftPct = ((r.startMs - traceStart) / total) * 100
          const widthPct = (Math.max(0, r.span.duration_ms) / total) * 100
          const err = isError(r.span.status)
          return (
            <div key={r.span.span_id} className='flex items-center gap-2'>
              <div className='w-60 shrink-0 truncate text-xs text-ink-2' style={{ paddingLeft: r.depth * 16 }} title={r.span.name + ' (' + r.span.kind + ')'}>{r.span.name}</div>
              <div className='relative h-4 flex-1 rounded bg-raised'>
                <div className={'absolute top-0 h-4 rounded-sm ' + (err ? 'bg-bad' : 'bg-ink-2')} style={{ left: leftPct + '%', width: widthPct + '%', minWidth: '2px' }} />
              </div>
              <div className='w-20 shrink-0 text-right font-mono text-xs text-ink-2'>{formatMs(r.span.duration_ms)}</div>
            </div>
          )
        })}
      </div>
    </div>
  )
}
