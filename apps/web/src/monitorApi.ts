import { req } from './api'
import type { Exposure, Health } from './api'

export type MonitorWindow = '15m' | '1h' | '6h' | '24h'

export interface ServiceHealth {
  service_id: string
  name: string
  node_name: string | null
  exposure: Exposure
  health: Health
  uptime_pct: number | null
  last_latency_ms: number | null
  p95_latency_ms: number | null
  last_checked: string | null
  probes: number
  requests: number | null
  error_rate_pct: number | null
}

export interface SeriesPoint {
  at: string
  up: boolean
  status_code: number | null
  total_ms: number | null
  connect_ms: number | null
  tls_ms: number | null
  ttfb_ms: number | null
}

export interface TrafficBucket {
  minute: string
  requests: number
  errors: number
  avg_ms: number | null
}

export interface Series {
  service_id: string
  window: MonitorWindow
  points: SeriesPoint[]
  traffic: TrafficBucket[]
}

export interface TraceSummary {
  trace_id: string
  root_name: string
  service_id: string | null
  kind: 'probe' | 'request'
  started_at: string
  duration_ms: number
  status: string
  span_count: number
}

export interface TraceSpan {
  span_id: string
  parent_id: string | null
  name: string
  kind: string
  service_id: string | null
  started_at: string
  duration_ms: number
  status: string
  attrs: Record<string, unknown> | null
}

export interface Trace {
  trace_id: string
  spans: TraceSpan[]
}

export interface MonitorConfig {
  grafana_url: string
  metrics_path: string
  retention_hours: number
}

export const monitorApi = {
  services: (window: MonitorWindow) => req<ServiceHealth[]>('/api/v1/monitor/services?window=' + window),
  series: (id: string, window: MonitorWindow) => req<Series>('/api/v1/monitor/services/' + encodeURIComponent(id) + '/series?window=' + window),
  traces: (q?: { service_id?: string; kind?: 'probe' | 'request'; limit?: number }) => {
    const p = new URLSearchParams()
    if (q?.service_id) p.set('service_id', q.service_id)
    if (q?.kind) p.set('kind', q.kind)
    if (q?.limit) p.set('limit', String(q.limit))
    const qs = p.toString()
    return req<TraceSummary[]>('/api/v1/monitor/traces' + (qs ? '?' + qs : ''))
  },
  trace: (id: string) => req<Trace>('/api/v1/monitor/traces/' + encodeURIComponent(id)),
  config: () => req<MonitorConfig>('/api/v1/monitor/config'),
}
