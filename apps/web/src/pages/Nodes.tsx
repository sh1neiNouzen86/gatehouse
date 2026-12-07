import { useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError, api, useApi } from '../api'
import { btnCls, Chip, EmptyState, ErrorBox, inputCls, Loading, PageTitle } from '../components/ui'

export default function Nodes() {
  const list = useApi(() => api.listNodes(), [])
  const [name, setName] = useState('')
  const [os, setOs] = useState('linux')
  const [address, setAddress] = useState('')
  const [tailscaleIp, setTailscaleIp] = useState('')
  const [kind, setKind] = useState('agent')
  const [formError, setFormError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setFormError(null); setBusy(true)
    try {
      await api.createNode({ name, os, address, tailscale_ip: tailscaleIp || undefined, kind })
      setName(''); setAddress(''); setTailscaleIp('')
      await list.reload()
    } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  return (
    <div>
      <PageTitle title='Nodes' />
      {list.loading ? <Loading /> : list.error ? <ErrorBox error={list.error} onRetry={list.reload} /> : !list.data?.length ? <EmptyState>No nodes yet</EmptyState> : (
        <table className='w-full text-sm'>
          <thead><tr className='border-b border-slate-800 text-left text-slate-400'><th className='py-2 pr-2'>Name</th><th className='py-2 pr-2'>OS</th><th className='py-2 pr-2'>Address</th><th className='py-2 pr-2'>Tailscale IP</th><th className='py-2 pr-2'>Kind</th><th className='py-2 pr-2'>Status</th><th className='py-2'>Last heartbeat</th></tr></thead>
          <tbody>
            {list.data.map((n) => (
              <tr key={n.id} className='border-b border-slate-800/60'>
                <td className='py-2 pr-2'>{n.name}</td>
                <td className='py-2 pr-2'>{n.os}</td>
                <td className='py-2 pr-2 font-mono text-xs'>{n.address}</td>
                <td className='py-2 pr-2 font-mono text-xs'>{n.tailscale_ip ?? '-'}</td>
                <td className='py-2 pr-2'>{n.kind}</td>
                <td className='py-2 pr-2'><Chip tone={n.status === 'online' ? 'green' : n.status === 'offline' ? 'red' : 'amber'}>{n.status}</Chip></td>
                <td className='py-2'>{n.last_heartbeat ? new Date(n.last_heartbeat).toLocaleString() : '-'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h2 className='mb-3 mt-12 text-[15px] font-medium text-ink'>Register a node</h2>
      {formError ? <div className='mb-2'><ErrorBox error={formError} /></div> : null}
      <form onSubmit={submit} className='grid max-w-2xl gap-2'>
        <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} placeholder='Name' required />
        <select className={inputCls} value={os} onChange={(e) => setOs(e.target.value)}><option value='linux'>linux</option><option value='windows'>windows</option><option value='other'>other</option></select>
        <input className={inputCls} value={address} onChange={(e) => setAddress(e.target.value)} placeholder='Address' required />
        <input className={inputCls} value={tailscaleIp} onChange={(e) => setTailscaleIp(e.target.value)} placeholder='Tailscale IP (optional)' />
        <select className={inputCls} value={kind} onChange={(e) => setKind(e.target.value)}><option value='agent'>agent</option><option value='discovery_only'>discovery_only</option></select>
        <div><button type='submit' className={btnCls} disabled={busy}>{busy ? 'Registering' : 'Register node'}</button></div>
      </form>
    </div>
  )
}
