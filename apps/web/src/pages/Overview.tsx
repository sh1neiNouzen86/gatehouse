import { Link } from 'react-router-dom'
import type { ReactNode } from 'react'
import { api, useApi, formatDetail } from '../api'
import { monitorApi } from '../monitorApi'
import type { ServiceHealth } from '../monitorApi'
import { cardCls, Dot, EmptyState, ErrorBox, ExposureChip, Loading, PageTitle } from '../components/ui'

function Stat({ label, value, to, lamp }: { label: ReactNode; value: number; to: string; lamp?: boolean }) {
  return (
    <Link to={to} className={cardCls + ' flex flex-col gap-3 p-5 transition-colors duration-150 ease-gate hover:bg-raised'}>
      <span className='flex items-center gap-2 text-[13px] text-ink-2'>{lamp ? <Dot kind='open' /> : null}{label}</span>
      <span className='text-[32px] font-medium leading-none tabular-nums text-ink'>{value}</span>
    </Link>
  )
}

const fmtMs = (v: number | null) => (v == null ? '—' : Math.round(v) + ' ms')
const fmtPct = (v: number | null) => (v == null ? '—' : v.toFixed(1) + '%')

function worstServices(services: ServiceHealth[]) {
  return [...services].sort((a, b) => {
    const upA = a.uptime_pct ?? Infinity
    const upB = b.uptime_pct ?? Infinity
    if (upA !== upB) return upA - upB
    return (b.p95_latency_ms ?? -1) - (a.p95_latency_ms ?? -1)
  }).slice(0, 5)
}

export default function Overview() {
  const overview = useApi(() => api.getOverview(), [])
  const audit = useApi(() => api.listAudit(10), [])
  const health = useApi(() => monitorApi.services('1h'), [])
  if (overview.loading) return <Loading />
  if (overview.error) return <ErrorBox error={overview.error} onRetry={overview.reload} />
  const o = overview.data
  if (!o) return <EmptyState>No overview data</EmptyState>
  const total = o.private_services + o.public_services
  const publicShare = total ? (o.public_services / total) * 100 : 0
  const infra: [string, number, string][] = [
    ['Nodes', o.nodes, '/nodes'],
    ['DNS connections', o.dns_connections, '/dns'],
    ['Active deployments', o.deployments_active, '/deployments'],
  ]
  const services = health.data ?? []
  const noData = services.filter((s) => s.health === 'unknown' || s.uptime_pct == null).length
  const up = services.filter((s) => s.health === 'healthy' && s.uptime_pct != null).length
  const down = services.filter((s) => s.health === 'unhealthy' && s.uptime_pct != null).length
  const worst = worstServices(services)
  return (
    <div>
      <PageTitle title='Overview' />
      <div className='grid grid-cols-2 gap-4 lg:grid-cols-4'>
        <Stat label='Services' value={o.services} to='/services' />
        <Stat label='Private' value={o.private_services} to='/services?exposure=private' />
        <Stat label='Public' value={o.public_services} to='/services?exposure=public' lamp />
        <Stat label='Awaiting approval' value={o.pending_approval} to='/deployments' />
      </div>
      <div className='mt-4 grid gap-4 lg:grid-cols-3'>
        <section className={cardCls + ' p-6 lg:col-span-2'}>
          <h2 className='text-[15px] font-medium text-ink'>Exposure</h2>
          {total === 0 ? (
            <p className='mt-3 text-sm text-ink-3'>No services registered yet</p>
          ) : (
            <>
              <p className='mt-1 text-sm text-ink-2'>{o.public_services} of {total} services are open to the internet</p>
              <div className='mt-6 flex h-2 overflow-hidden rounded-full bg-raised' role='img' aria-label={`${publicShare.toFixed(0)} percent of services are public`}>
                <div className='h-full bg-ink-3/50' style={{ width: `${100 - publicShare}%` }} />
                <div className='h-full bg-lamp' style={{ width: `${publicShare}%` }} />
              </div>
              <div className='mt-4 flex gap-6 text-[13px] text-ink-2'>
                <span className='inline-flex items-center gap-2'><Dot kind='closed' />Private <span className='tabular-nums text-ink'>{o.private_services}</span></span>
                <span className='inline-flex items-center gap-2'><Dot kind='open' />Public <span className='tabular-nums text-ink'>{o.public_services}</span></span>
              </div>
            </>
          )}
        </section>
        <section className={cardCls + ' p-6'}>
          <h2 className='mb-2 text-[15px] font-medium text-ink'>Infrastructure</h2>
          <dl>
            {infra.map(([label, value, to]) => (
              <Link key={label} to={to} className='flex h-10 items-center justify-between border-b border-slate-800 text-sm last:border-0 hover:text-ink'>
                <dt className='text-ink-2'>{label}</dt>
                <dd className='font-mono tabular-nums text-ink'>{value}</dd>
              </Link>
            ))}
          </dl>
        </section>
      </div>
      <section className={cardCls + ' mt-4 p-6'}>
        <h2 className='text-[15px] font-medium text-ink'>Service health</h2>
        <p className='mt-1 text-sm text-ink-2'>Last 1 hour</p>
        {health.loading ? (
          <p className='mt-3 text-sm text-ink-3'>Loading</p>
        ) : health.error ? (
          <div className='mt-3'><ErrorBox error={health.error} onRetry={health.reload} /></div>
        ) : !services.length ? (
          <div className='mt-3'><EmptyState>No probe data yet</EmptyState></div>
        ) : (
          <>
            <div className='mt-4 flex gap-6 text-[13px] text-ink-2'>
              <span className='inline-flex items-center gap-2'><Dot kind='ok' />Up <span className='tabular-nums text-ink'>{up}</span></span>
              <span className='inline-flex items-center gap-2'><Dot kind='bad' />Down <span className='tabular-nums text-ink'>{down}</span></span>
              <span className='inline-flex items-center gap-2'><Dot kind='idle' />No data <span className='tabular-nums text-ink'>{noData}</span></span>
            </div>
            <ul className='mt-2'>
              {worst.map((s) => (
                <li key={s.service_id} className='border-b border-slate-800 last:border-0'>
                  <Link to='/monitor' className='flex h-10 items-center justify-between gap-4 text-sm hover:text-ink'>
                    <span className='flex min-w-0 items-center gap-3'>
                      <span className='truncate text-ink'>{s.name}</span>
                      <ExposureChip exposure={s.exposure} />
                    </span>
                    <span className='flex shrink-0 items-center gap-4 text-[13px] text-ink-2'>
                      <span>Uptime <span className='tabular-nums text-ink'>{fmtPct(s.uptime_pct)}</span></span>
                      <span>p95 <span className='tabular-nums text-ink'>{fmtMs(s.p95_latency_ms)}</span></span>
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </>
        )}
      </section>
      <h2 className='mb-3 mt-12 text-[15px] font-medium text-ink'>Recent activity</h2>
      {audit.loading ? <Loading /> : audit.error ? <ErrorBox error={audit.error} onRetry={audit.reload} /> : !audit.data?.length ? <EmptyState>No activity yet</EmptyState> : (
        <div className={cardCls + ' overflow-hidden'}>
          <table className='w-full text-sm'>
            <thead><tr className='border-b border-slate-800 text-left text-[13px] text-ink-3'><th className='h-10 px-4 font-medium'>When</th><th className='px-4 font-medium'>Actor</th><th className='px-4 font-medium'>Action</th><th className='px-4 font-medium'>Detail</th></tr></thead>
            <tbody>
              {audit.data.map((e) => (
                <tr key={e.id} className='border-b border-slate-800 last:border-0'>
                  <td className='h-10 whitespace-nowrap px-4 font-mono text-xs text-ink-2'>{new Date(e.at).toLocaleString()}</td>
                  <td className='px-4 text-ink-2'>{e.actor}</td>
                  <td className='px-4 text-ink'>{e.action}</td>
                  <td className='px-4 text-ink-2'>{formatDetail(e.detail)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
