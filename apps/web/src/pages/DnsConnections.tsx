import { useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError, api, useApi } from '../api'
import type { ProviderZone } from '../api'
import { btnCls, btnGhostCls, Chip, EmptyState, ErrorBox, inputCls, Loading, PageTitle } from '../components/ui'
import DomainSwitch from '../components/DomainSwitch'

type CredentialField = { key: string; label: string; placeholder: string; secret?: boolean }
const PROVIDERS: Record<string, { name: string; fields: CredentialField[]; hint: string }> = {
  cloudflare: { name: 'Cloudflare', fields: [{ key: 'token', label: 'API token', placeholder: 'Paste your Cloudflare API token', secret: true }], hint: 'Create a scoped API token in the Cloudflare dashboard with DNS access for your zones. Use a token, not your Global API Key.' },
  porkbun: { name: 'Porkbun', fields: [{ key: 'apiKey', label: 'API key', placeholder: 'Paste your Porkbun API key' }, { key: 'secret', label: 'Secret API key', placeholder: 'Paste your Porkbun secret API key', secret: true }], hint: 'Create the key in your Porkbun account and enable API access for it first.' },
  namecheap: { name: 'Namecheap', fields: [{ key: 'apiUser', label: 'API user', placeholder: 'Namecheap API user' }, { key: 'apiKey', label: 'API key', placeholder: 'Paste your Namecheap API key', secret: true }, { key: 'clientIp', label: 'Client IP', placeholder: 'Public IP allowed for API access' }], hint: 'Create the key in your Namecheap account and enable API access. The IP is the public IP allowed for API access.' },
  route53: { name: 'Amazon Route 53', fields: [{ key: 'accessKey', label: 'Access key', placeholder: 'Paste your access key' }, { key: 'secretKey', label: 'Secret access key', placeholder: 'Paste your secret access key', secret: true }], hint: 'Use IAM credentials with Route 53 access to the hosted zones you want to manage.' },
  digitalocean: { name: 'DigitalOcean', fields: [{ key: 'token', label: 'Personal access token', placeholder: 'Paste your DigitalOcean personal access token', secret: true }], hint: 'Create a personal access token in DigitalOcean with access to domains, then paste it here.' },
}

function providerName(id: string) { return PROVIDERS[id]?.name ?? id }
function suggestedLabel(id: string) { return providerName(id) + ' - main' }

export default function DnsConnections() {
  const conns = useApi(() => api.listDnsConnections(), [])
  const domains = useApi(() => api.listDomains(), [])
  const [provider, setProvider] = useState('cloudflare')
  const [label, setLabel] = useState(suggestedLabel('cloudflare'))
  const [labelEdited, setLabelEdited] = useState(false)
  const [credParts, setCredParts] = useState<Record<string, string>>({})
  const [showCredential, setShowCredential] = useState(false)
  const [zone, setZone] = useState('')
  const [domainConn, setDomainConn] = useState('')
  const [formError, setFormError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  const [zonesConn, setZonesConn] = useState('')
  const [zones, setZones] = useState<ProviderZone[] | null>(null)
  const [zonesLoading, setZonesLoading] = useState(false)
  const [zonesError, setZonesError] = useState<ApiError | null>(null)
  const [validatingId, setValidatingId] = useState<string | null>(null)
  const providerInfo = PROVIDERS[provider] ?? { name: provider, fields: [{ key: 'token', label: 'Credential', placeholder: 'Paste your credential', secret: true }], hint: 'Paste the credential exactly as your provider issued it.' }
  const changeProvider = (next: string) => { setProvider(next); setCredParts({}); setShowCredential(false); if (!labelEdited) setLabel(suggestedLabel(next)) }
  const submitConn = async (e: FormEvent) => {
    e.preventDefault()
    setFormError(null); setBusy(true)
    try {
      const credential = providerInfo.fields.map((f) => (credParts[f.key] ?? '').trim()).join(':')
      const created = await api.createDnsConnection({ provider, label: label.trim() || suggestedLabel(provider), credential })
      setCredParts({}); setShowCredential(false); setLabel(suggestedLabel(provider)); setLabelEdited(false)
      await conns.reload()
      setZonesConn(created.id); setDomainConn(created.id); setZones(null); setZonesError(null)
      try {
        const validated = await api.validateDnsConnection(created.id, true); await conns.reload()
        if (validated.status !== 'valid') { setFormError(new ApiError('error', 'Connection saved, but could not be validated. Check provider access and validate again, or add a new connection with corrected credentials.', 0)); return }
        try { setZonesLoading(true); setZones(await api.listProviderZones(created.id, true)) } catch (err) { setZones(null); setZonesError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setZonesLoading(false) }
      } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)); return }
    } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const submitDomain = async (e: FormEvent) => {
    e.preventDefault()
    setFormError(null); setBusy(true)
    try { await api.createDomain({ zone, dns_connection_id: domainConn }); setZone(''); setDomainConn(''); await domains.reload() } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const validateConn = async (id: string) => {
    setFormError(null); setValidatingId(id)
    try { await api.validateDnsConnection(id, true); await conns.reload() } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setValidatingId(null) }
  }
  const loadZones = async (id: string = zonesConn) => {
    if (!id) return
    setZonesError(null); setZonesLoading(true)
    try { setZones(await api.listProviderZones(id, true)) } catch (err) { setZones(null); setZonesError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setZonesLoading(false) }
  }
  const applyZone = (z: ProviderZone) => { setZone(z.name); setDomainConn(zonesConn) }
  return (
    <div>
      <PageTitle title='DNS' />
      {formError ? <div className='mb-3'><ErrorBox error={formError} /></div> : null}
      <h2 className='mb-2 text-base font-medium text-slate-100'>DNS connections</h2>
      {conns.loading ? <Loading /> : conns.error ? <ErrorBox error={conns.error} onRetry={conns.reload} /> : !conns.data?.length ? <EmptyState>No DNS connections yet</EmptyState> : (
        <table className='w-full text-sm'>
          <thead><tr className='border-b border-slate-800 text-left text-slate-400'><th className='py-2 pr-2'>Label</th><th className='py-2 pr-2'>Provider</th><th className='py-2 pr-2'>Credential hint</th><th className='py-2 pr-2'>Status</th><th className='py-2 pr-2'>Created</th><th className='py-2'>Actions</th></tr></thead>
          <tbody>
            {conns.data.map((c) => (
              <tr key={c.id} className='border-b border-slate-800/60'>
                <td className='py-2 pr-2'>{c.label}</td>
                <td className='py-2 pr-2'>{providerName(c.provider)}</td>
                <td className='py-2 pr-2 font-mono text-xs'>{c.credential_hint}</td>
                <td className='py-2 pr-2'><Chip tone={c.status === 'valid' ? 'green' : c.status === 'invalid' ? 'red' : 'amber'}>{c.status}</Chip></td>
                <td className='py-2 pr-2'>{new Date(c.created_at).toLocaleString()}</td>
                <td className='py-2'><button type='button' className={btnGhostCls + ' h-8 px-3'} disabled={busy || validatingId === c.id} onClick={() => validateConn(c.id)}>{validatingId === c.id ? 'Validating' : 'Validate'}</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h2 className='mb-2 mt-6 text-base font-medium text-slate-100'>Add a DNS connection</h2>
      <p className='mb-2 max-w-2xl text-sm text-slate-400'>Connect a DNS provider so Gatehouse can read your zones. Start with one provider; you can add more later.</p>
      <form onSubmit={submitConn} className='grid max-w-2xl gap-2'>
        <label htmlFor='dns-provider' className='text-sm text-slate-300'>Provider</label>
        <select id='dns-provider' className={inputCls} value={provider} onChange={(e) => changeProvider(e.target.value)}>{Object.entries(PROVIDERS).map(([id, info]) => <option key={id} value={id}>{info.name}</option>)}</select>
        <label htmlFor='dns-label' className='text-sm text-slate-300'>Connection name</label>
        <input id='dns-label' className={inputCls} value={label} onChange={(e) => { setLabel(e.target.value); setLabelEdited(true) }} placeholder={suggestedLabel(provider)} required />
        <p className='text-xs text-slate-400'>Use a name you will recognise later. The default is the provider name plus main.</p>
        {providerInfo.fields.map((field) => (
          <div key={field.key}>
            <label htmlFor={'dns-cred-' + field.key} className='text-sm text-slate-300'>{field.label}</label>
            <input id={'dns-cred-' + field.key} className={inputCls} type={field.secret && !showCredential ? 'password' : 'text'} value={credParts[field.key] ?? ''} onChange={(e) => setCredParts((prev) => ({ ...prev, [field.key]: e.target.value }))} placeholder={field.placeholder} required autoComplete='new-password' spellCheck={false} />
          </div>
        ))}
        {providerInfo.fields.some((f) => f.secret) ? <div><button type='button' className={btnGhostCls + ' h-10 px-3'} onClick={() => setShowCredential(!showCredential)} aria-pressed={showCredential}>{showCredential ? 'Hide secrets' : 'Show secrets'}</button></div> : null}
        <p className='text-xs text-slate-400'>{providerInfo.hint}</p>
        <p className='text-xs text-slate-400'>Paste a token or key, not your account password. Only a hint is shown back, never the full credential.</p>
        <div><button type='submit' className={btnCls} disabled={busy}>{busy ? 'Adding' : 'Add connection'}</button></div>
      </form>
      <h2 className='mb-2 mt-6 text-base font-medium text-slate-100'>Provider zones</h2>
      <p className='mb-2 max-w-2xl text-sm text-slate-400'>Zones are fetched automatically after you add a connection. You can also list them again here.</p>
      <div className='grid max-w-2xl gap-2'>
        <select className={inputCls} value={zonesConn} onChange={(e) => { setZonesConn(e.target.value); setZones(null); setZonesError(null) }}>
          <option value=''>Select DNS connection</option>
          {conns.data?.map((c) => <option key={c.id} value={c.id}>{c.label} ({providerName(c.provider)})</option>)}
        </select>
        <div><button type='button' className={btnGhostCls} disabled={busy || zonesLoading || !zonesConn} onClick={() => loadZones()}>{zonesLoading ? 'Loading zones' : 'List zones'}</button></div>
      </div>
      {zonesError ? <div className='mb-3 mt-2'><ErrorBox error={zonesError} /></div> : null}
      {zonesLoading ? <div className='mt-2'><Loading /></div> : zones ? !zones.length ? <div className='mt-2'><EmptyState>No zones found for this connection</EmptyState></div> : (
        <ul className='mt-2 max-w-2xl text-sm'>
          {zones.map((z) => (
            <li key={z.id} className='flex items-center justify-between gap-2 border-b border-slate-800/60 py-2'>
              <span className='font-mono text-xs'>{z.name}</span>
              <button type='button' className={btnGhostCls + ' h-8 px-3'} onClick={() => applyZone(z)}>Use</button>
            </li>
          ))}
        </ul>
      ) : null}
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
      <h2 className='mb-2 mt-6 text-base font-medium text-slate-100'>Switch domain</h2>
      {domains.data ? <DomainSwitch domains={domains.data} /> : null}
      <h2 className='mb-2 mt-6 text-base font-medium text-slate-100'>Add a domain</h2>
      <form onSubmit={submitDomain} className='grid max-w-2xl gap-2'>
        <input className={inputCls} value={zone} onChange={(e) => setZone(e.target.value)} placeholder='Zone, e.g. example.com' required />
        <select className={inputCls} value={domainConn} onChange={(e) => setDomainConn(e.target.value)} required>
          <option value=''>Select DNS connection</option>
          {conns.data?.map((c) => <option key={c.id} value={c.id}>{c.label} ({providerName(c.provider)})</option>)}
        </select>
        <div><button type='submit' className={btnCls} disabled={busy}>{busy ? 'Adding' : 'Add domain'}</button></div>
      </form>
    </div>
  )
}
