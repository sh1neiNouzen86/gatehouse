import { useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError, api, useApi } from '../api'
import { btnCls, Chip, EmptyState, ErrorBox, inputCls, Loading, PageTitle } from '../components/ui'

export default function DnsConnections() {
  const conns = useApi(() => api.listDnsConnections(), [])
  const domains = useApi(() => api.listDomains(), [])
  const [provider, setProvider] = useState('cloudflare')
  const [label, setLabel] = useState('')
  const [credential, setCredential] = useState('')
  const [zone, setZone] = useState('')
  const [domainConn, setDomainConn] = useState('')
  const [formError, setFormError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  const submitConn = async (e: FormEvent) => {
    e.preventDefault()
    setFormError(null); setBusy(true)
    try { await api.createDnsConnection({ provider, label, credential }); setLabel(''); setCredential(''); await conns.reload() } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const submitDomain = async (e: FormEvent) => {
    e.preventDefault()
    setFormError(null); setBusy(true)
    try { await api.createDomain({ zone, dns_connection_id: domainConn }); setZone(''); setDomainConn(''); await domains.reload() } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  return (
    <div>
      <PageTitle title='DNS' />
      {formError ? <div className='mb-3'><ErrorBox error={formError} /></div> : null}
      <h2 className='mb-2 text-base font-medium text-slate-100'>DNS connections</h2>
      {conns.loading ? <Loading /> : conns.error ? <ErrorBox error={conns.error} onRetry={conns.reload} /> : !conns.data?.length ? <EmptyState>No DNS connections yet</EmptyState> : (
        <table className='w-full text-sm'>
          <thead><tr className='border-b border-slate-800 text-left text-slate-400'><th className='py-2 pr-2'>Label</th><th className='py-2 pr-2'>Provider</th><th className='py-2 pr-2'>Credential hint</th><th className='py-2 pr-2'>Status</th><th className='py-2'>Created</th></tr></thead>
          <tbody>
            {conns.data.map((c) => (
              <tr key={c.id} className='border-b border-slate-800/60'>
                <td className='py-2 pr-2'>{c.label}</td>
                <td className='py-2 pr-2'>{c.provider}</td>
                <td className='py-2 pr-2 font-mono text-xs'>{c.credential_hint}</td>
                <td className='py-2 pr-2'><Chip tone={c.status === 'valid' ? 'green' : c.status === 'invalid' ? 'red' : 'amber'}>{c.status}</Chip></td>
                <td className='py-2'>{new Date(c.created_at).toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h2 className='mb-2 mt-6 text-base font-medium text-slate-100'>Add a DNS connection</h2>
      <form onSubmit={submitConn} className='grid max-w-2xl gap-2'>
        <select className={inputCls} value={provider} onChange={(e) => setProvider(e.target.value)}><option value='cloudflare'>cloudflare</option><option value='porkbun'>porkbun</option><option value='namecheap'>namecheap</option><option value='route53'>route53</option><option value='digitalocean'>digitalocean</option></select>
        <input className={inputCls} value={label} onChange={(e) => setLabel(e.target.value)} placeholder='Label' required />
        <input className={inputCls} type='password' value={credential} onChange={(e) => setCredential(e.target.value)} placeholder='Credential (write-only, never shown back)' required autoComplete='off' />
        <div><button type='submit' className={btnCls} disabled={busy}>{busy ? 'Adding' : 'Add connection'}</button></div>
      </form>
      <h2 className='mb-3 mt-12 text-[15px] font-medium text-ink'>Domains</h2>
      {domains.loading ? <Loading /> : domains.error ? <ErrorBox error={domains.error} onRetry={domains.reload} /> : !domains.data?.length ? <EmptyState>No domains yet</EmptyState> : (
        <table className='w-full text-sm'>
          <thead><tr className='border-b border-slate-800 text-left text-slate-400'><th className='py-2 pr-2'>Zone</th><th className='py-2 pr-2'>Provider</th><th className='py-2'>Created</th></tr></thead>
          <tbody>
            {domains.data.map((d) => (
              <tr key={d.id} className='border-b border-slate-800/60'>
                <td className='py-2 pr-2 font-mono text-xs'>{d.zone}</td>
                <td className='py-2 pr-2'>{d.provider ?? '-'}</td>
                <td className='py-2'>{new Date(d.created_at).toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h2 className='mb-2 mt-6 text-base font-medium text-slate-100'>Add a domain</h2>
      <form onSubmit={submitDomain} className='grid max-w-2xl gap-2'>
        <input className={inputCls} value={zone} onChange={(e) => setZone(e.target.value)} placeholder='Zone, e.g. example.com' required />
        <select className={inputCls} value={domainConn} onChange={(e) => setDomainConn(e.target.value)} required>
          <option value=''>Select DNS connection</option>
          {conns.data?.map((c) => <option key={c.id} value={c.id}>{c.label} ({c.provider})</option>)}
        </select>
        <div><button type='submit' className={btnCls} disabled={busy}>{busy ? 'Adding' : 'Add domain'}</button></div>
      </form>
    </div>
  )
}
