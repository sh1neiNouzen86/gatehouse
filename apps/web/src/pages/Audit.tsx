import { useState } from 'react'
import { api, useApi, formatDetail } from '../api'
import { EmptyState, ErrorBox, Loading, PageTitle } from '../components/ui'

const PAGE_SIZE = 50

export default function Audit() {
  const [offset, setOffset] = useState(0)
  const [actor, setActor] = useState('')
  const [eventType, setEventType] = useState('')
  const [serviceId, setServiceId] = useState('')
  const [deploymentId, setDeploymentId] = useState('')
  const hasFilters = actor !== '' || eventType !== '' || serviceId !== '' || deploymentId !== ''
  const list = useApi(() => api.listAudit({ limit: PAGE_SIZE, offset, actor: actor || undefined, event_type: eventType || undefined, service_id: serviceId || undefined, deployment_id: deploymentId || undefined }), [offset, actor, eventType, serviceId, deploymentId])
  const rows = list.data ?? []
  const hasNext = rows.length === PAGE_SIZE
  const clearFilters = () => { setActor(''); setEventType(''); setServiceId(''); setDeploymentId(''); setOffset(0) }
  return (
    <div>
      <PageTitle title='Audit' />
      <div className='mb-4 flex flex-wrap gap-2'>
        <input className='border border-slate-800 bg-transparent px-2 py-1 text-sm' type='text' placeholder='Actor' aria-label='Actor' value={actor} onChange={(e) => { setOffset(0); setActor(e.target.value) }} />
        <input className='border border-slate-800 bg-transparent px-2 py-1 text-sm' type='text' placeholder='Event type' aria-label='Event type' value={eventType} onChange={(e) => { setOffset(0); setEventType(e.target.value) }} />
        <input className='border border-slate-800 bg-transparent px-2 py-1 text-sm' type='text' placeholder='Service ID (target only)' aria-label='Service ID (target only)' value={serviceId} onChange={(e) => { setOffset(0); setServiceId(e.target.value) }} />
        <input className='border border-slate-800 bg-transparent px-2 py-1 text-sm' type='text' placeholder='Deployment ID (target only)' aria-label='Deployment ID (target only)' value={deploymentId} onChange={(e) => { setOffset(0); setDeploymentId(e.target.value) }} />
        {hasFilters ? <button className='border border-slate-800 px-3 py-1 text-sm' type='button' onClick={clearFilters}>Clear filters</button> : null}
      </div>
      {list.loading ? <Loading /> : list.error ? <ErrorBox error={list.error} onRetry={list.reload} /> : (
        <div>
          {!rows.length ? <EmptyState>{hasFilters ? 'No audit events match these filters' : 'No audit events yet'}</EmptyState> : (
            <table className='w-full text-sm'>
              <thead><tr className='border-b border-slate-800 text-left text-slate-400'><th className='py-2 pr-2'>When</th><th className='py-2 pr-2'>Actor</th><th className='py-2 pr-2'>Action</th><th className='py-2 pr-2'>Target</th><th className='py-2'>Detail</th></tr></thead>
              <tbody>
                {rows.map((e) => (
                  <tr key={e.id} className='border-b border-slate-800/60'>
                    <td className='py-2 pr-2 whitespace-nowrap'>{new Date(e.at).toLocaleString()}</td>
                    <td className='py-2 pr-2'>{e.actor}</td>
                    <td className='py-2 pr-2'>{e.action}</td>
                    <td className='py-2 pr-2 font-mono text-xs'>{e.target_type}{e.target_id ? ' ' + e.target_id : ''}</td>
                    <td className='py-2'>{formatDetail(e.detail)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div className='mt-4 flex gap-2'>
            <button className='border border-slate-800 px-3 py-1 text-sm disabled:opacity-50' type='button' disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>Previous</button>
            <button className='border border-slate-800 px-3 py-1 text-sm disabled:opacity-50' type='button' disabled={!hasNext || offset >= 10000} onClick={() => setOffset(offset + PAGE_SIZE)}>Next</button>
          </div>
        </div>
      )}
    </div>
  )
}
