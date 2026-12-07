import { useState } from 'react'
import { ApiError, api, useApi } from '../api'
import { btnDangerCls, btnGhostCls, cardCls, EmptyState, ErrorBox, ExposureChip, Loading, PageTitle, StateChip } from '../components/ui'

// States from which the API allows rollback and disable (ALLOWED_TRANSITIONS in apps/api/app/deploy.py).
const REVERSIBLE = ['ACTIVE', 'APPLY_FAILED', 'VERIFICATION_FAILED']

// States from which the API allows cancel (ALLOWED_TRANSITIONS in apps/api/app/deploy.py).
const CANCELLABLE = ['DRAFT', 'VALIDATION_FAILED', 'READY_FOR_APPROVAL', 'APPROVED']

// States that no longer hold a hostname (_ENDED in apps/api/app/api/deployments.py).
const ENDED = ['DISABLED', 'CANCELLED', 'ROLLED_BACK']

export default function Deployments() {
  const list = useApi(() => api.listDeployments(), [])
  const [error, setError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  const [history, setHistory] = useState(false)
  // Ended deployments (switched away, disabled, cancelled) are history: by default show only what holds a hostname now.
  const ended = (list.data ?? []).filter((d) => ENDED.includes(d.state)).length
  const rows = history ? [...(list.data ?? [])].reverse() : (list.data ?? []).filter((d) => !ENDED.includes(d.state))
  const run = async (fn: () => Promise<unknown>) => {
    setError(null); setBusy(true)
    try { await fn(); await list.reload() } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  return (
    <div>
      <PageTitle title='Deployments'>
        <button type='button' className={btnGhostCls} onClick={() => setHistory(!history)} disabled={!ended}>{history ? 'Current only' : 'Show history (' + ended + ')'}</button>
        <button type='button' className={btnDangerCls} disabled={busy} onClick={() => { if (window.confirm('Disable all public routes?')) run(() => api.emergencyDisablePublic()) }}>Disable all public routes</button>
      </PageTitle>
      {error ? <div className='mb-4'><ErrorBox error={error} /></div> : null}
      {list.loading ? <Loading /> : list.error ? <ErrorBox error={list.error} onRetry={list.reload} /> : !rows.length ? <EmptyState>{list.data?.length ? 'No current deployments' : 'No deployments yet'}</EmptyState> : (
        <div className={cardCls + ' overflow-hidden'}>
          <table className='w-full text-sm'>
            <thead><tr className='border-b border-slate-800 text-left text-[13px] text-ink-3'><th className='h-10 px-4'>Service</th><th className='px-4'>Hostname</th><th className='px-4'>Ingress</th><th className='px-4'>Access</th><th className='px-4'>State</th><th className='px-4'>Errors</th><th className='px-4'>Actions</th></tr></thead>
            <tbody>
              {rows.map((d) => {
                const reversible = REVERSIBLE.includes(d.state)
                const cancellable = CANCELLABLE.includes(d.state)
                return (
                  <tr key={d.id} className='border-b border-slate-800 last:border-0'>
                    <td className='h-14 px-4 text-ink'>{d.service_name ?? d.service_id}</td>
                    <td className='px-4 font-mono text-xs text-ink-2'>{d.hostname ?? '-'}</td>
                    <td className='px-4 text-ink-2'>{d.ingress}</td>
                    <td className='px-4'><ExposureChip exposure={d.access === 'private' ? 'private' : 'public'} /></td>
                    <td className='px-4'><StateChip state={d.state} /></td>
                    <td className='px-4 text-[#ff8589]'>{d.errors?.join('; ') ?? ''}</td>
                    <td className='px-4'>
                      <div className='flex gap-2'>
                        <button type='button' className={btnGhostCls + ' h-8 px-3'} disabled={busy || !reversible} onClick={() => { if (window.confirm('Roll back this deployment?')) run(() => api.rollbackDeployment(d.id)) }}>Roll back</button>
                        <button type='button' className={btnDangerCls + ' h-8 px-3'} disabled={busy || !reversible} onClick={() => { if (window.confirm('Disable this deployment?')) run(() => api.disableDeployment(d.id)) }}>Disable</button>
                        <button type='button' className={btnGhostCls + ' h-8 px-3'} disabled={busy || !cancellable} onClick={() => { if (window.confirm('Cancel this deployment?')) run(() => api.cancelDeployment(d.id)) }}>Cancel</button>
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
