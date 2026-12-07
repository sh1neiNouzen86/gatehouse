import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError, api, useApi } from '../api'
import type { DnsOAuthClient, DnsOAuthProvider, ProviderZone } from '../api'
import { beginDnsOAuthWithClient, dnsOAuthReturn } from '../dnsOAuth'
import { btnCls, btnGhostCls, Chip, EmptyState, ErrorBox, inputCls, Loading, PageTitle } from '../components/ui'
import DomainSwitch from '../components/DomainSwitch'

type CredentialField = { key: string; label: string; placeholder: string; secret?: boolean }
type ProviderInfo = { name: string; fields: CredentialField[]; hint: string; oauth?: boolean; oauthPrereq?: string }
const PROVIDERS: Record<string, ProviderInfo> = {
  cloudflare: { name: 'Cloudflare', oauth: true, fields: [{ key: 'token', label: 'API token', placeholder: 'Paste your Cloudflare API token', secret: true }], hint: 'Create a scoped API token in the Cloudflare dashboard with DNS access for your zones. Use a token, not your Global API Key.', oauthPrereq: 'Register an OAuth client for Gatehouse in the Cloudflare dashboard first, then paste its client ID below (and its secret, if your client has one). Enter the scopes that client was granted, comma-separated.' },
  porkbun: { name: 'Porkbun', fields: [{ key: 'apiKey', label: 'API key', placeholder: 'Paste your Porkbun API key' }, { key: 'secret', label: 'Secret API key', placeholder: 'Paste your Porkbun secret API key', secret: true }], hint: 'Create the key in your Porkbun account and enable API access for it first.' },
  namecheap: { name: 'Namecheap', fields: [{ key: 'apiUser', label: 'API user', placeholder: 'Namecheap API user' }, { key: 'apiKey', label: 'API key', placeholder: 'Paste your Namecheap API key', secret: true }, { key: 'clientIp', label: 'Client IP', placeholder: 'Public IP allowed for API access' }], hint: 'Create the key in your Namecheap account and enable API access. The IP is the public IP allowed for API access.' },
  route53: { name: 'Amazon Route 53', fields: [{ key: 'accessKey', label: 'Access key', placeholder: 'Paste your access key' }, { key: 'secretKey', label: 'Secret access key', placeholder: 'Paste your secret access key', secret: true }], hint: 'Use IAM credentials with Route 53 access to the hosted zones you want to manage.' },
  digitalocean: { name: 'DigitalOcean', oauth: true, fields: [{ key: 'token', label: 'Personal access token', placeholder: 'Paste your DigitalOcean personal access token', secret: true }], hint: 'Create a personal access token in DigitalOcean with access to domains, then paste it here.', oauthPrereq: 'You can leave the client ID blank and Gatehouse will register a public client with DigitalOcean for you, or paste the client ID of a client you already registered (and its secret, if it has one). Enter the scopes to request, comma-separated.' },
}

function providerName(id: string) { return PROVIDERS[id]?.name ?? id }
function suggestedLabel(id: string) { return providerName(id) + ' - main' }

export default function DnsConnections() {
  const conns = useApi(() => api.listDnsConnections(), [])
  const domains = useApi(() => api.listDomains(), [])
  const oauthClients = useApi(() => api.listDnsOAuthClients(), [])
  const [provider, setProvider] = useState('cloudflare')
  const [label, setLabel] = useState(suggestedLabel('cloudflare'))
  const [labelEdited, setLabelEdited] = useState(false)
  const [method, setMethod] = useState<'oauth' | 'token'>('oauth')
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [oauthScopes, setOauthScopes] = useState('')
  const [credParts, setCredParts] = useState<Record<string, string>>({})
  const [showCredential, setShowCredential] = useState(false)
  const [zone, setZone] = useState('')
  const [domainConn, setDomainConn] = useState('')
  const [formError, setFormError] = useState<ApiError | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [zonesConn, setZonesConn] = useState('')
  const [zones, setZones] = useState<ProviderZone[] | null>(null)
  const [zonesLoading, setZonesLoading] = useState(false)
  const [zonesError, setZonesError] = useState<ApiError | null>(null)
  const [validatingId, setValidatingId] = useState<string | null>(null)
  const providerInfo = PROVIDERS[provider] ?? { name: provider, fields: [{ key: 'token', label: 'Credential', placeholder: 'Paste your credential', secret: true }], hint: 'Paste the credential exactly as your provider issued it.' }
  const oauthSupported = providerInfo.oauth === true
  const effectiveMethod = oauthSupported ? method : 'token'
  const changeProvider = (next: string) => { setProvider(next); setCredParts({}); setClientId(''); setClientSecret(''); setOauthScopes(''); setShowCredential(false); setMethod(PROVIDERS[next]?.oauth ? 'oauth' : 'token'); setFormError(null); setNotice(null); if (!labelEdited) setLabel(suggestedLabel(next)) }
  const afterConnection = async (id: string) => {
    setZonesConn(id); setDomainConn(id); setZones(null); setZonesError(null)
    try {
      const validated = await api.validateDnsConnection(id, true); await conns.reload()
      if (validated.status !== 'valid') { setFormError(new ApiError('error', 'Connection saved, but could not be validated. Check provider access and validate again, or add a new connection with corrected credentials.', 0)); return }
      try { setZonesLoading(true); setZones(await api.listProviderZones(id, true)) } catch (err) { setZones(null); setZonesError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setZonesLoading(false) }
    } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) }
  }
  useEffect(() => {
    let live = true
    dnsOAuthReturn().then(async (result) => {
      if (!live) return
      if (result.error) { setFormError(new ApiError('error', result.error, 0)); return }
      if (!result.connection) return
      setNotice('Connected ' + result.connection.label + ' (' + providerName(result.connection.provider) + ').')
      await conns.reload()
      if (!live) return
      await afterConnection(result.connection.id)
    })
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  const submitConn = async (e: FormEvent) => {
    e.preventDefault()
    setFormError(null); setNotice(null); setBusy(true)
    try {
      const credential = providerInfo.fields.map((f) => (credParts[f.key] ?? '').trim()).join(':')
      const created = await api.createDnsConnection({ provider, label: label.trim() || suggestedLabel(provider), credential })
      setCredParts({}); setShowCredential(false); setLabel(suggestedLabel(provider)); setLabelEdited(false)
      await conns.reload()
      await afterConnection(created.id)
    } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const submitOAuth = async (e: FormEvent) => {
    e.preventDefault()
    setFormError(null); setNotice(null); setBusy(true)
    try {
      const scopes = oauthScopes.split(',').map((s) => s.trim()).filter(Boolean)
      if (scopes.length === 0) { setFormError(new ApiError('error', provider === 'digitalocean' ? 'DigitalOcean has no default scopes. Enter the scopes to request, comma-separated.' : 'Cloudflare requires the scopes your registered client was granted. Enter them, comma-separated.', 0)); return }
      const profileLabel = label.trim() || suggestedLabel(provider)
      const created = await api.createDnsOAuthClient({ provider: provider as DnsOAuthProvider, label: profileLabel, client_id: clientId.trim() || undefined, client_secret: clientSecret.trim() || undefined, scopes })
      await oauthClients.reload()
      setClientId(''); setClientSecret(''); setOauthScopes('')
      await beginDnsOAuthWithClient(created.id, profileLabel)
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) setFormError(new ApiError('error', 'Provider sign-in is unavailable. Try again later or use an API token.', 404))
      else setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0))
    } finally { setBusy(false) }
  }
  const connectWithClient = async (client: DnsOAuthClient) => {
    setFormError(null); setNotice(null); setBusy(true)
    try { await beginDnsOAuthWithClient(client.id, client.label) } catch (err) { if (err instanceof ApiError && err.status === 404) setFormError(new ApiError('error', 'Provider sign-in is unavailable. Try again later or use an API token.', 404)); else setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const deleteClient = async (client: DnsOAuthClient) => {
    setFormError(null); setBusy(true)
    try { await api.deleteDnsOAuthClient(client.id); await oauthClients.reload() } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const validateConn = async (id: string) => {
    setValidatingId(id); setFormError(null)
    try { await api.validateDnsConnection(id, true); await conns.reload() } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setValidatingId(null) }
  }
  const deleteConn = async (id: string) => {
    setFormError(null); setBusy(true)
    try { await api.deleteDnsConnection(id); await conns.reload() } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const loadZones = async () => {
    if (!zonesConn) return
    setZonesLoading(true); setZonesError(null)
    try { setZones(await api.listProviderZones(zonesConn, true)) } catch (err) { setZones(null); setZonesError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setZonesLoading(false) }
  }
  const applyZone = (z: ProviderZone) => { setZone(z.name) }
  const submitDomain = async (e: FormEvent) => {
    e.preventDefault()
    setFormError(null); setNotice(null); setBusy(true)
    try { await api.createDomain({ zone: zone.trim(), dns_connection_id: domainConn }); setZone(''); await domains.reload() } catch (err) { setFormError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  return (
    <div>
      <PageTitle title='DNS connections' />
      {notice ? <p className='mb-3 text-sm text-emerald-300'>{notice}</p> : null}
      {formError ? <div className='mb-3'><ErrorBox error={formError} /></div> : null}
      {conns.loading ? <Loading /> : conns.error ? <ErrorBox error={conns.error} onRetry={conns.reload} /> : !conns.data?.length ? <EmptyState>No DNS connections yet</EmptyState> : (
        <table className='w-full text-sm'>
          <thead><tr className='border-b border-slate-800 text-left text-slate-400'><th className='py-2 pr-2'>Label</th><th className='py-2 pr-2'>Provider</th><th className='py-2 pr-2'>Status</th><th className='py-2 pr-2'>Created</th><th className='py-2'></th></tr></thead>
          <tbody>
            {conns.data.map((c) => (
              <tr key={c.id} className='border-b border-slate-800/60'>
                <td className='py-2 pr-2'>{c.label}</td>
                <td className='py-2 pr-2'>{providerName(c.provider)}</td>
                <td className='py-2 pr-2'><Chip tone={c.status === 'valid' ? 'green' : c.status === 'invalid' ? 'red' : 'amber'}>{c.status}</Chip></td>
                <td className='py-2 pr-2'>{new Date(c.created_at).toLocaleString()}</td>
                <td className='py-2'><span className='flex gap-2'><button type='button' className={btnGhostCls + ' h-8 px-3'} disabled={validatingId === c.id} onClick={() => validateConn(c.id)}>{validatingId === c.id ? 'Validating' : 'Validate'}</button><button type='button' className={btnGhostCls + ' h-8 px-3'} disabled={busy} onClick={() => deleteConn(c.id)}>Delete</button></span></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h2 className='mb-2 mt-6 text-base font-medium text-slate-100'>Add a connection</h2>
      <div className='grid max-w-2xl gap-2'>
        <select className={inputCls} value={provider} onChange={(e) => changeProvider(e.target.value)} aria-label='Provider'>
          {Object.entries(PROVIDERS).map(([id, info]) => <option key={id} value={id}>{info.name}</option>)}
        </select>
        <input className={inputCls} value={label} onChange={(e) => { setLabel(e.target.value); setLabelEdited(true) }} placeholder='Label' aria-label='Label' />
      </div>
      <form onSubmit={effectiveMethod === 'oauth' ? submitOAuth : submitConn} className='mt-2 grid max-w-2xl gap-2'>
        {effectiveMethod === 'oauth' ? (
          <>
            <p className='text-xs text-slate-400'>{providerInfo.oauthPrereq}</p>
            <div>
              <label htmlFor='dns-oauth-client-id' className='text-sm text-slate-300'>{provider === 'digitalocean' ? 'OAuth client ID (optional)' : 'OAuth client ID'}</label>
              <input id='dns-oauth-client-id' className={inputCls} value={clientId} onChange={(e) => setClientId(e.target.value)} placeholder={provider === 'digitalocean' ? 'Leave blank to use dynamic public registration' : 'Paste your OAuth client ID'} required={provider !== 'digitalocean'} autoComplete='off' spellCheck={false} />
            </div>
            <div>
              <label htmlFor='dns-oauth-client-secret' className='text-sm text-slate-300'>OAuth client secret (if your client has one)</label>
              <input id='dns-oauth-client-secret' className={inputCls} type={showCredential ? 'text' : 'password'} value={clientSecret} onChange={(e) => setClientSecret(e.target.value)} placeholder='Paste your OAuth client secret' autoComplete='new-password' spellCheck={false} />
            </div>
            <div>
              <label htmlFor='dns-oauth-scopes' className='text-sm text-slate-300'>Scopes</label>
              <input id='dns-oauth-scopes' className={inputCls} value={oauthScopes} onChange={(e) => setOauthScopes(e.target.value)} placeholder={provider === 'digitalocean' ? 'Scopes to request, comma-separated' : 'Scopes granted to your client, comma-separated'} autoComplete='off' spellCheck={false} />
            </div>
            <div><button type='button' className={btnGhostCls + ' h-10 px-3'} onClick={() => setShowCredential(!showCredential)} aria-pressed={showCredential}>{showCredential ? 'Hide secret' : 'Show secret'}</button></div>
            <p className='text-xs text-slate-400'>Signing in saves this client on the server, so you can reconnect in one click from Saved sign-ins below.</p>
            <div><button type='submit' className={btnCls} disabled={busy}>{busy ? 'Connecting' : 'Connect with ' + providerInfo.name}</button></div>
            <div><button type='button' className={btnGhostCls + ' h-10 px-3'} onClick={() => setMethod('token')}>Use an API token instead</button></div>
          </>
        ) : (
          <>
            {providerInfo.fields.map((field) => (
              <div key={field.key}>
                <label htmlFor={'dns-cred-' + field.key} className='text-sm text-slate-300'>{field.label}</label>
                <input id={'dns-cred-' + field.key} className={inputCls} type={field.secret && !showCredential ? 'password' : 'text'} value={credParts[field.key] ?? ''} onChange={(e) => setCredParts((prev) => ({ ...prev, [field.key]: e.target.value }))} placeholder={field.placeholder} required autoComplete='new-password' spellCheck={false} />
              </div>
            ))}
            {providerInfo.fields.some((f) => f.secret) ? <div><button type='button' className={btnGhostCls + ' h-10 px-3'} onClick={() => setShowCredential(!showCredential)} aria-pressed={showCredential}>{showCredential ? 'Hide secrets' : 'Show secrets'}</button></div> : null}
            <p className='text-xs text-slate-400'>{providerInfo.hint}</p>
            <p className='text-xs text-slate-400'>Paste a token or key, not your account password. Only a hint is shown back, never the full credential.</p>
            {oauthSupported ? null : <p className='text-xs text-slate-400'>{providerInfo.name} has no sign-in flow here, use an API token or key.</p>}
            <div><button type='submit' className={btnCls} disabled={busy}>{busy ? 'Adding' : 'Add connection'}</button></div>
            {oauthSupported ? <div><button type='button' className={btnGhostCls + ' h-10 px-3'} onClick={() => setMethod('oauth')}>Use sign-in instead</button></div> : null}
          </>
        )}
      </form>
      {oauthClients.loading ? <div className='mt-6'><Loading /></div> : oauthClients.error ? <div className='mt-6'><ErrorBox error={oauthClients.error} onRetry={oauthClients.reload} /></div> : oauthClients.data?.length ? (
        <>
          <h2 className='mb-2 mt-6 text-base font-medium text-slate-100'>Saved sign-ins</h2>
          <p className='mb-2 max-w-2xl text-sm text-slate-400'>Saved on the server, never in this browser. One click signs in again with the saved client; deleting removes it from the server.</p>
          <ul className='mt-2 max-w-2xl text-sm'>
            {oauthClients.data.map((p) => (
              <li key={p.id} className='flex items-center justify-between gap-2 border-b border-slate-800/60 py-2'>
                <span>{p.label} ({providerName(p.provider)}){p.client_id_hint ? ' - ' + p.client_id_hint : ''}{p.scopes.length ? ' - ' + p.scopes.join(', ') : ''}</span>
                <span className='flex gap-2'>
                  <button type='button' className={btnGhostCls + ' h-8 px-3'} disabled={busy} onClick={() => connectWithClient(p)}>Sign in with {p.label}</button>
                  <button type='button' className={btnGhostCls + ' h-8 px-3'} disabled={busy} onClick={() => deleteClient(p)}>Delete</button>
                </span>
              </li>
            ))}
          </ul>
        </>
      ) : null}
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
