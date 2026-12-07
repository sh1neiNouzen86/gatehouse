import { useCallback, useEffect, useState } from 'react'
import { ApiError, api } from '../api'
import type { Deployment, DeploymentOptions, ReadinessAction, ReadinessItem, ReadinessReport, Tunnel } from '../api'
import { btnCls, btnGhostCls, Chip, ErrorBox, inputCls, Loading } from './ui'

const EDITABLE = ['DRAFT', 'VALIDATION_FAILED', 'READY_FOR_APPROVAL', 'ROLLED_BACK', 'DISABLED']
const STATUS = { ok: ['green', 'Ready'], todo: ['blue', 'To do'], blocked: ['red', 'Blocked'], info: ['neutral', 'Note'] } as const

const asError = (err: unknown) => (err instanceof ApiError ? err : new ApiError('error', String(err), 0))

/** What this publication still needs, who does it, and the settings that belong to this publication only. */
export default function Readiness({ deployment, protocol, onChanged }: { deployment: Deployment; protocol?: string; onChanged: () => void }) {
  const [report, setReport] = useState<ReadinessReport | null>(null)
  const [options, setOptions] = useState<DeploymentOptions>({ host_header: '', skip_tls_verify: false, tunnel_id: '' })
  const [tunnels, setTunnels] = useState<Tunnel[] | null>(null)
  const [tunnelError, setTunnelError] = useState('')
  const [typed, setTyped] = useState<Record<string, string>>({})
  const [note, setNote] = useState('')
  const [error, setError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  const editable = EDITABLE.includes(deployment.state)
  const id = deployment.id

  const load = useCallback(async () => {
    try {
      const [next, saved] = await Promise.all([api.getReadiness(id), api.getOptions(id)])
      setReport(next); setOptions(saved)
    } catch (err) { setError(asError(err)) }
  }, [id])
  useEffect(() => { setReport(null); setError(null); setNote(''); setTyped({}) }, [id])
  useEffect(() => { void load() }, [load, deployment.state])

  const domainId = deployment.ingress === 'tunnel' ? report?.domain_id : null
  useEffect(() => {
    if (!domainId) return
    let live = true
    setTunnelError('')
    api.listTunnels(domainId).then((found) => { if (live) setTunnels(found) }).catch((err) => { if (live) { setTunnels(null); setTunnelError(asError(err).message) } })
    return () => { live = false }
  }, [domainId])

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true); setError(null); setNote('')
    try { await work() } catch (err) { setError(asError(err)) } finally { await load(); setBusy(false) }
  }
  const save = (next: DeploymentOptions) => run(async () => { await api.putOptions(id, next); onChanged() })
  const act = (action: ReadinessAction) => {
    if (action.id === 'set_host_header') return save({ ...options, host_header: action.value })
    if (action.id === 'skip_tls_verify') return save({ ...options, skip_tls_verify: true })
    const zone = typed[action.id] ?? ''
    if (!report?.domain_id) return
    const domain = report.domain_id
    if (action.id === 'apply_zone_settings') return run(() => api.applyZoneSettings(domain, zone))
    return run(async () => { await api.storeCertificateToken(domain, zone); setNote('The proxy has the token. Restart the proxy once so it reads it.') })
  }

  const control = (item: ReadinessItem) => {
    const action = item.action
    if (!action) return null
    const needsOptions = action.id === 'set_host_header' || action.id === 'skip_tls_verify'
    const needsZone = action.confirm === 'zone'
    const zoneOk = !needsZone || (!!report?.zone && (typed[action.id] ?? '').trim().toLowerCase() === report.zone.toLowerCase())
    return (
      <div className='mt-2 flex flex-wrap items-center gap-2'>
        {needsZone ? <input className={inputCls + ' w-56 font-mono'} aria-label={'Type the zone name to confirm: ' + action.label} value={typed[action.id] ?? ''} onChange={(e) => setTyped({ ...typed, [action.id]: e.target.value })} placeholder={'Type ' + (report?.zone ?? 'the zone')} autoComplete='off' spellCheck={false} /> : null}
        <button type='button' className={btnGhostCls} disabled={busy || !zoneOk || (needsOptions && !editable)} onClick={() => { void act(action) }}>{action.label}</button>
      </div>
    )
  }

  const web = protocol !== 'tcp' && report?.route !== 'name_only'
  const tunnel = deployment.ingress === 'tunnel'
  return (
    <div className='mt-6 rounded-lg border border-slate-800 bg-card p-4'>
      <div className='mb-3 flex items-center justify-between gap-3'>
        <h2 className='text-sm font-medium text-ink'>Setup checks</h2>
        <button type='button' className={btnGhostCls} disabled={busy} onClick={() => { void run(async () => undefined) }}>Check again</button>
      </div>
      {error ? <div className='mb-3'><ErrorBox error={error} /></div> : null}
      {note ? <p className='mb-3 text-sm text-ink-2'>{note}</p> : null}
      {web || tunnel ? (
        <form className='mb-4 grid max-w-xl gap-2 border-b border-slate-800 pb-4' onSubmit={(e) => { e.preventDefault(); void save(options) }}>
          {web ? (
            <>
              <label className='block text-[13px] text-ink-2'>Host header sent to the service (empty sends the public name)
                <input className={inputCls + ' mt-1 w-full font-mono'} value={options.host_header} disabled={!editable} onChange={(e) => setOptions({ ...options, host_header: e.target.value })} autoComplete='off' spellCheck={false} />
              </label>
              <label className='flex items-center gap-2 text-[13px] text-ink-2'><input type='checkbox' checked={options.skip_tls_verify} disabled={!editable} onChange={(e) => setOptions({ ...options, skip_tls_verify: e.target.checked })} />Accept a certificate from the service that does not verify</label>
            </>
          ) : null}
          {tunnel ? (
            <label className='block text-[13px] text-ink-2'>Tunnel
              {tunnels ? (
                <select className={inputCls + ' mt-1 w-full'} value={options.tunnel_id} disabled={!editable} onChange={(e) => setOptions({ ...options, tunnel_id: e.target.value })}>
                  <option value=''>Not chosen</option>
                  {tunnels.map((t) => <option key={t.id} value={t.id} disabled={!t.remote}>{t.name} ({t.remote ? t.status : 'configured on its own host'})</option>)}
                </select>
              ) : <input className={inputCls + ' mt-1 w-full font-mono'} value={options.tunnel_id} disabled={!editable} onChange={(e) => setOptions({ ...options, tunnel_id: e.target.value })} placeholder='Tunnel id' autoComplete='off' spellCheck={false} />}
              {tunnelError ? <span className='mt-1 block text-xs text-ink-3'>Could not list tunnels: {tunnelError}</span> : null}
            </label>
          ) : null}
          <div><button type='submit' className={btnCls} disabled={busy || !editable}>Save options</button></div>
        </form>
      ) : null}
      {!report ? <Loading /> : (
        <ul className='divide-y divide-slate-800'>
          {report.items.map((item) => (
            <li key={item.key} className='grid gap-x-4 py-3 text-sm sm:grid-cols-[7rem_1fr]'>
              <Chip tone={STATUS[item.status][0]}>{STATUS[item.status][1]}</Chip>
              <div>
                <div className='text-ink'>{item.title} <span className='text-ink-3'>· {item.who === 'you' ? 'you' : 'Gatehouse'}</span></div>
                <p className='mt-0.5 max-w-2xl text-[13px] text-ink-2'>{item.detail}</p>
                {control(item)}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
