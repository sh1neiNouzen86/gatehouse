import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError, api } from '../api'
import type { Domain, DomainSwitchResult } from '../api'
import { btnCls, ErrorBox, inputCls } from './ui'

// Move every active route from one domain to another in one step. The server does it make-before-break:
// a route's old hostname is only taken down once its new one is live.
export default function DomainSwitch({ domains, onDone }: { domains: Domain[]; onDone?: () => void }) {
  const [counts, setCounts] = useState<Record<string, number>>({})
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const [result, setResult] = useState<DomainSwitchResult | null>(null)

  const loadCounts = async () => {
    const next: Record<string, number> = {}
    await Promise.all(domains.map(async (d) => { try { next[d.id] = (await api.domainRoutes(d.id)).length } catch { next[d.id] = 0 } }))
    setCounts(next)
  }
  useEffect(() => {
    loadCounts()
    // Default to "move from the domain that has routes, to the other one".
    const withRoutes = domains.find((d) => d.id !== to)
    if (!from && withRoutes) setFrom(withRoutes.id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [domains])

  const target = domains.find((d) => d.id === to)
  const source = domains.find((d) => d.id === from)
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!source || !target) return
    setBusy(true); setError(null); setResult(null)
    try {
      setResult(await api.switchDomain(source.id, { to_domain_id: target.id, approved_by: 'owner (web)', confirm_zone: confirm.trim() }))
      setConfirm('')
      await loadCounts()
      onDone?.()
    } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }

  if (domains.length < 2) return <p className='max-w-2xl text-sm text-slate-400'>Add a second domain to switch your routes between domains.</p>
  return (
    <div className='max-w-2xl'>
      <p className='mb-2 text-sm text-slate-400'>Move every active route to another domain, keeping each subdomain. New hostnames go live first; each old hostname and its DNS record is removed only once its replacement is active.</p>
      <form onSubmit={submit} className='grid gap-2'>
        <div className='grid grid-cols-2 gap-2'>
          <select aria-label='From domain' className={inputCls} value={from} onChange={(e) => { setFrom(e.target.value); setResult(null) }}>
            <option value=''>From</option>
            {domains.map((d) => <option key={d.id} value={d.id}>{d.zone} ({counts[d.id] ?? '…'} routes)</option>)}
          </select>
          <select aria-label='To domain' className={inputCls} value={to} onChange={(e) => { setTo(e.target.value); setConfirm(''); setResult(null) }}>
            <option value=''>To</option>
            {domains.filter((d) => d.id !== from).map((d) => <option key={d.id} value={d.id}>{d.zone}</option>)}
          </select>
        </div>
        {source && target ? (
          <>
            <label htmlFor='switch-confirm' className='text-sm text-slate-300'>Type <span className='font-mono'>{target.zone}</span> to move {counts[source.id] ?? 0} route(s) from {source.zone}</label>
            <input id='switch-confirm' className={inputCls} value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder={target.zone} autoComplete='off' spellCheck={false} />
          </>
        ) : null}
        <div><button type='submit' className={btnCls} disabled={busy || !source || !target || confirm.trim().toLowerCase() !== target?.zone.toLowerCase() || !counts[from]}>{busy ? 'Switching' : 'Switch domain'}</button></div>
      </form>
      {error ? <div className='mt-3'><ErrorBox error={error} /></div> : null}
      {result ? (
        <ul className='mt-3 text-sm'>
          {result.moved.map((m) => <li key={m.from} className='py-1'><span className='font-mono text-xs'>{m.from}</span> → <span className='font-mono text-xs'>{m.to}</span> moved</li>)}
          {result.failed.map((m) => <li key={m.from} className='py-1 text-red-400'><span className='font-mono text-xs'>{m.from}</span> stayed: {m.error}</li>)}
          {!result.moved.length && !result.failed.length ? <li className='text-slate-400'>No active routes on {result.from}.</li> : null}
        </ul>
      ) : null}
    </div>
  )
}
