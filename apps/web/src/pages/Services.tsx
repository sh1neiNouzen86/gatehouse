import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ApiError, api, useApi } from '../api'
import { btnCls, ClassificationChip, EmptyState, ErrorBox, ExposureChip, HealthChip, inputCls, Loading, PageTitle } from '../components/ui'

export default function Services() {
  const [params, setParams] = useSearchParams()
  const exposure = params.get('exposure') ?? ''
  const health = params.get('health') ?? ''
  const nodeId = params.get('node_id') ?? ''
  const list = useApi(() => api.listServices({ exposure: exposure || undefined, health: health || undefined, node_id: nodeId || undefined }), [exposure, health, nodeId])
  const nodes = useApi(() => api.listNodes(), [])
  const [name, setName] = useState('')
  const [node, setNode] = useState('')
  const [port, setPort] = useState('')
  const [protocol, setProtocol] = useState('http')
  const [source, setSource] = useState('manual')
  const [formError, setFormError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value); else next.delete(key)
    setParams(next)
  }
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setFormError(null)
    setBusy(true)
    try {
      await api.createService({ name, node_id: node, port: Number(port), protocol, source })
      setName(''); setNode(''); setPort('')
      await list.reload()
    } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  return (
    <div>
      <PageTitle title='Services' />
      <div className='mb-4 flex flex-wrap gap-2'>
        <select value={nodeId} onChange={(e) => setFilter('node_id', e.target.value)} className={inputCls + ' w-auto'} aria-label='Filter by node'>
          <option value=''>All nodes</option>
          {nodes.data?.map((n) => <option key={n.id} value={n.id}>{n.name}</option>)}
        </select>
        <select value={health} onChange={(e) => setFilter('health', e.target.value)} className={inputCls + ' w-auto'} aria-label='Filter by health'>
          <option value=''>All health</option>
          <option value='healthy'>healthy</option>
          <option value='unhealthy'>unhealthy</option>
          <option value='unknown'>unknown</option>
        </select>
        <select value={exposure} onChange={(e) => setFilter('exposure', e.target.value)} className={inputCls + ' w-auto'} aria-label='Filter by exposure'>
          <option value=''>All exposure</option>
          <option value='private'>private</option>
          <option value='public'>public</option>
        </select>
      </div>
      {list.loading ? <Loading /> : list.error ? <ErrorBox error={list.error} onRetry={list.reload} /> : !list.data?.length ? <EmptyState>No services match these filters</EmptyState> : (
        <table className='w-full text-sm'>
          <thead><tr className='border-b border-slate-800 text-left text-slate-400'><th className='py-2 pr-2'>Name</th><th className='py-2 pr-2'>Node</th><th className='py-2 pr-2'>Endpoint</th><th className='py-2 pr-2'>Health</th><th className='py-2 pr-2'>Classification</th><th className='py-2'>Exposure</th></tr></thead>
          <tbody>
            {list.data.map((s) => (
              <tr key={s.id} className='border-b border-slate-800/60 hover:bg-slate-900/50'>
                <td className='py-2 pr-2'><Link to={'/services/' + s.id} className='text-ink underline-offset-4 hover:underline'>{s.name}</Link></td>
                <td className='py-2 pr-2'>{s.node_name ?? s.node_id}</td>
                <td className='py-2 pr-2 font-mono text-xs'>{s.address ? s.address + ':' + s.port : s.port} ({s.protocol})</td>
                <td className='py-2 pr-2'><HealthChip health={s.health} /></td>
                <td className='py-2 pr-2'><ClassificationChip classification={s.classification} /></td>
                <td className='py-2'><ExposureChip exposure={s.exposure} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h2 className='mb-3 mt-12 text-[15px] font-medium text-ink'>Register a service</h2>
      {formError ? <div className='mb-2'><ErrorBox error={formError} /></div> : null}
      <form onSubmit={submit} className='grid max-w-2xl gap-2'>
        <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} placeholder='Name' required />
        <select className={inputCls} value={node} onChange={(e) => setNode(e.target.value)} required>
          <option value=''>Select node</option>
          {nodes.data?.map((n) => <option key={n.id} value={n.id}>{n.name}</option>)}
        </select>
        <input className={inputCls} value={port} onChange={(e) => setPort(e.target.value)} placeholder='Port' type='number' min={1} max={65535} required />
        <select className={inputCls} value={protocol} onChange={(e) => setProtocol(e.target.value)}><option value='http'>http</option><option value='https'>https</option><option value='tcp'>tcp</option></select>
        <select className={inputCls} value={source} onChange={(e) => setSource(e.target.value)}><option value='manual'>manual</option><option value='docker'>docker</option><option value='process'>process</option><option value='tailscale'>tailscale</option></select>
        <div><button type='submit' className={btnCls} disabled={busy}>{busy ? 'Registering' : 'Register service'}</button></div>
      </form>
    </div>
  )
}
