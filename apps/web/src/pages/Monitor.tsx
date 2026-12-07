import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { ExternalLink } from 'lucide-react'
import { ApiError, useApi } from '../api'
import { monitorApi } from '../monitorApi'
import type { MonitorWindow, Series, ServiceHealth, Trace, TraceSummary } from '../monitorApi'
import LineChart from '../components/LineChart'
import Waterfall from '../components/Waterfall'
import { btnCls, btnGhostCls, cardCls, Chip, EmptyState, ErrorBox, ExposureChip, HealthChip, Loading, PageTitle } from '../components/ui'

const WINDOWS: MonitorWindow[] = ['15m', '1h', '6h', '24h']
const REFRESH_MS = 15000
const DASH = '—'

const fmtMs = (v: number | null) => (v == null ? DASH : Math.round(v) + ' ms')
const fmtPct = (v: number | null) => (v == null ? DASH : v.toFixed(1) + '%')
const fmtInt = (v: number | null) => (v == null ? DASH : v.toLocaleString())

function toApiError(e: unknown) {
  return e instanceof ApiError ? e : new ApiError('error', String(e), 0)
}

function onRowKeyDown(e: KeyboardEvent, fn: () => void) {
  if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fn() }
}

export default function Monitor() {
  const [window, setWindow] = useState<MonitorWindow>('1h')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(null)
  const [tick, setTick] = useState(0)
  const reload = () => setTick((t) => t + 1)

  const config = useApi(() => monitorApi.config(), [])

  const [services, setServices] = useState<ServiceHealth[] | null>(null)
  const [servicesError, setServicesError] = useState<ApiError | null>(null)
  const [servicesLoading, setServicesLoading] = useState(true)
  const selectedRef = useRef<string | null>(null)
  selectedRef.current = selectedId

  useEffect(() => {
    let live = true
    const load = async (silent: boolean) => {
      if (!silent) { setServicesLoading(true); setServicesError(null) }
      try {
        const d = await monitorApi.services(window)
        if (!live) return
        setServices(d)
        setServicesError(null)
        if (selectedRef.current && !d.some((s) => s.service_id === selectedRef.current)) setSelectedId(null)
      } catch (e) { if (live) setServicesError(toApiError(e)) } finally { if (live && !silent) setServicesLoading(false) }
    }
    void load(false)
    const id = setInterval(() => { void load(true) }, REFRESH_MS)
    return () => { live = false; clearInterval(id) }
  }, [window, tick])

  const [series, setSeries] = useState<Series | null>(null)
  const [seriesError, setSeriesError] = useState<ApiError | null>(null)
  const [seriesLoading, setSeriesLoading] = useState(false)

  useEffect(() => {
    if (!selectedId) { setSeries(null); setSeriesError(null); setSeriesLoading(false); return }
    let live = true
    const load = async (silent: boolean) => {
      if (!silent) { setSeriesLoading(true); setSeriesError(null) }
      try {
        const d = await monitorApi.series(selectedId, window)
        if (live) { setSeries(d); setSeriesError(null) }
      } catch (e) { if (live) setSeriesError(toApiError(e)) } finally { if (live && !silent) setSeriesLoading(false) }
    }
    void load(false)
    const id = setInterval(() => { void load(true) }, REFRESH_MS)
    return () => { live = false; clearInterval(id) }
  }, [window, selectedId, tick])

  const [traces, setTraces] = useState<TraceSummary[] | null>(null)
  const [tracesError, setTracesError] = useState<ApiError | null>(null)
  const [tracesLoading, setTracesLoading] = useState(false)

  useEffect(() => {
    if (!selectedId) { setTraces(null); setTracesError(null); setTracesLoading(false); return }
    let live = true
    const load = async (silent: boolean) => {
      if (!silent) { setTracesLoading(true); setTracesError(null) }
      try {
        const d = await monitorApi.traces({ service_id: selectedId, limit: 50 })
        if (live) { setTraces(d); setTracesError(null) }
      } catch (e) { if (live) setTracesError(toApiError(e)) } finally { if (live && !silent) setTracesLoading(false) }
    }
    void load(false)
    const id = setInterval(() => { void load(true) }, REFRESH_MS)
    return () => { live = false; clearInterval(id) }
  }, [selectedId, tick])

  const [traceDetail, setTraceDetail] = useState<Trace | null>(null)
  const [traceError, setTraceError] = useState<ApiError | null>(null)
  const [traceLoading, setTraceLoading] = useState(false)

  useEffect(() => {
    if (!selectedTraceId) { setTraceDetail(null); setTraceError(null); setTraceLoading(false); return }
    let live = true
    setTraceLoading(true)
    setTraceError(null)
    monitorApi.trace(selectedTraceId)
      .then((d) => { if (live) setTraceDetail(d) })
      .catch((e) => { if (live) setTraceError(toApiError(e)) })
      .finally(() => { if (live) setTraceLoading(false) })
    return () => { live = false }
  }, [selectedTraceId, tick])

  const selected = services?.find((s) => s.service_id === selectedId) ?? null
  const selectedTrace = traces?.find((t) => t.trace_id === selectedTraceId) ?? null
  const grafanaUrl = config.data?.grafana_url ?? ''

  const latencySeries = series ? [
    { name: 'Total', color: '#ededed', points: series.points.map((p) => ({ x: new Date(p.at).getTime(), y: p.up ? p.total_ms : null })) },
    { name: 'Connect', color: '#a1a1a6', points: series.points.map((p) => ({ x: new Date(p.at).getTime(), y: p.up ? p.connect_ms : null })) },
    { name: 'TTFB', color: '#4cc38a', points: series.points.map((p) => ({ x: new Date(p.at).getTime(), y: p.up ? p.ttfb_ms : null })) },
  ] : []
  const trafficSeries = series ? [
    { name: 'Requests', color: '#ededed', points: series.traffic.map((b) => ({ x: new Date(b.minute).getTime(), y: b.requests })) },
    { name: 'Errors', color: '#e5484d', points: series.traffic.map((b) => ({ x: new Date(b.minute).getTime(), y: b.errors })) },
  ] : []

  const selectService = (id: string) => { setSelectedId(id); setSelectedTraceId(null) }

  return (
    <div>
      <PageTitle title='Monitor'>
        {grafanaUrl ? (
          <a href={grafanaUrl} target='_blank' rel='noopener noreferrer' className={btnGhostCls + ' gap-2'}>
            <ExternalLink size={16} strokeWidth={1.5} />Grafana
          </a>
        ) : null}
      </PageTitle>

      <div className='mb-4 flex gap-2' role='group' aria-label='Time window'>
        {WINDOWS.map((w) => (
          <button key={w} type='button' aria-pressed={window === w} onClick={() => setWindow(w)} className={window === w ? btnCls : btnGhostCls}>{w}</button>
        ))}
      </div>

      {servicesLoading ? <Loading /> : servicesError ? <ErrorBox error={servicesError} onRetry={reload} /> : !services || services.length === 0 ? <EmptyState>No services to monitor</EmptyState> : (
        <div className={cardCls + ' overflow-x-auto'}>
          <table className='w-full min-w-[900px] text-left text-sm'>
            <thead><tr className='border-b border-slate-800 text-[13px] text-ink-3'>
              <th className='h-10 px-4 font-medium'>Service</th><th className='px-4 font-medium'>Node</th><th className='px-4 font-medium'>Exposure</th><th className='px-4 font-medium'>Health</th><th className='px-4 font-medium'>Uptime</th><th className='px-4 font-medium'>Last latency</th><th className='px-4 font-medium'>p95</th><th className='px-4 font-medium'>Requests</th><th className='px-4 font-medium'>Error rate</th>
            </tr></thead>
            <tbody>
              {services.map((s) => (
                <tr key={s.service_id} tabIndex={0} aria-selected={selectedId === s.service_id} onClick={() => selectService(s.service_id)} onKeyDown={(e) => onRowKeyDown(e, () => selectService(s.service_id))} className={'cursor-pointer border-b border-slate-800 last:border-0 ' + (selectedId === s.service_id ? 'bg-raised' : 'hover:bg-white/5')}>
                  <td className='h-10 px-4 text-ink'>{s.name}</td>
                  <td className='px-4 text-ink-2'>{s.node_name ?? DASH}</td>
                  <td className='px-4'><ExposureChip exposure={s.exposure} /></td>
                  <td className='px-4'><HealthChip health={s.health} /></td>
                  <td className='px-4 text-ink-2'>{fmtPct(s.uptime_pct)}</td>
                  <td className='px-4 text-ink-2'>{fmtMs(s.last_latency_ms)}</td>
                  <td className='px-4 text-ink-2'>{fmtMs(s.p95_latency_ms)}</td>
                  <td className='px-4 text-ink-2'>{fmtInt(s.requests)}</td>
                  <td className='px-4 text-ink-2'>{fmtPct(s.error_rate_pct)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {selected ? (
        <div className='mt-8'>
          <h2 className='mb-4 text-lg font-medium text-ink'>{selected.name}</h2>
          <div className='grid gap-4 lg:grid-cols-2'>
            <section className={cardCls + ' p-5'} aria-label='Latency'>
              <h3 className='mb-4 text-[13px] text-ink-2'>Latency</h3>
              {seriesLoading ? <Loading /> : seriesError ? <ErrorBox error={seriesError} onRetry={reload} /> : !series || series.points.length === 0 ? <EmptyState>No probe samples in this window</EmptyState> : <LineChart series={latencySeries} height={220} unit='ms' yMin={0} />}
            </section>
            <section className={cardCls + ' p-5'} aria-label='Traffic'>
              <h3 className='mb-4 text-[13px] text-ink-2'>Traffic</h3>
              {seriesLoading ? <Loading /> : seriesError ? <ErrorBox error={seriesError} onRetry={reload} /> : !series || series.traffic.length === 0 ? <EmptyState>No traffic in this window</EmptyState> : <LineChart series={trafficSeries} height={220} yMin={0} />}
            </section>
          </div>

          <section className={'mt-4 ' + cardCls + ' p-5'} aria-label='Recent traces'>
            <h3 className='mb-4 text-[13px] text-ink-2'>Recent traces</h3>
            {tracesLoading ? <Loading /> : tracesError ? <ErrorBox error={tracesError} onRetry={reload} /> : !traces || traces.length === 0 ? <EmptyState>No traces for this service</EmptyState> : (
              <div className='overflow-x-auto'>
                <table className='w-full min-w-[640px] text-left text-sm'>
                  <thead><tr className='border-b border-slate-800 text-[13px] text-ink-3'>
                    <th className='h-10 px-4 font-medium'>Trace</th><th className='px-4 font-medium'>Kind</th><th className='px-4 font-medium'>Started</th><th className='px-4 font-medium'>Duration</th><th className='px-4 font-medium'>Status</th><th className='px-4 font-medium'>Spans</th>
                  </tr></thead>
                  <tbody>
                    {traces.map((t) => (
                      <tr key={t.trace_id} tabIndex={0} aria-selected={selectedTraceId === t.trace_id} onClick={() => setSelectedTraceId(t.trace_id)} onKeyDown={(e) => onRowKeyDown(e, () => setSelectedTraceId(t.trace_id))} className={'cursor-pointer border-b border-slate-800 last:border-0 ' + (selectedTraceId === t.trace_id ? 'bg-raised' : 'hover:bg-white/5')}>
                        <td className='h-10 px-4'><span className='block text-ink'>{t.root_name}</span><span className='block font-mono text-xs text-ink-3'>{t.trace_id.slice(0, 8)}</span></td>
                        <td className='px-4 text-ink-2'>{t.kind}</td>
                        <td className='whitespace-nowrap px-4 font-mono text-xs text-ink-2'>{new Date(t.started_at).toLocaleString()}</td>
                        <td className='px-4 text-ink-2'>{fmtMs(t.duration_ms)}</td>
                        <td className='px-4'><Chip tone={t.status === 'ok' ? 'green' : t.status === 'error' ? 'red' : 'neutral'}>{t.status}</Chip></td>
                        <td className='px-4 text-ink-2'>{t.span_count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {selectedTraceId ? (
            <section className={'mt-4 ' + cardCls + ' p-5'} aria-label='Trace detail'>
              <h3 className='mb-4 text-[13px] text-ink-2'>{selectedTrace ? selectedTrace.root_name : 'Trace'}</h3>
              {traceLoading ? <Loading /> : traceError ? <ErrorBox error={traceError} onRetry={reload} /> : !traceDetail || traceDetail.spans.length === 0 ? <EmptyState>No spans in this trace</EmptyState> : (
                <Waterfall spans={traceDetail.spans.map((s) => ({ span_id: s.span_id, parent_id: s.parent_id, name: s.name, kind: s.kind, started_at: s.started_at, duration_ms: s.duration_ms, status: s.status }))} />
              )}
            </section>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
