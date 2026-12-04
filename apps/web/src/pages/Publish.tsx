import { useState } from 'react'
import type { FormEvent } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ApiError, api, useApi } from '../api'
import type { Deployment, Preview } from '../api'
import RoutePath from '../components/RoutePath'
import PublicAuthForm from '../components/PublicAuthForm'
import Readiness from '../components/Readiness'
import { btnCls, btnGhostCls, Chip, EmptyState, ErrorBox, inputCls, Loading, PageTitle, StateChip } from '../components/ui'

export default function Publish() {
  const [params] = useSearchParams()
  const services = useApi(() => api.listServices(), [])
  const domains = useApi(() => api.listDomains(), [])
  const [serviceId, setServiceId] = useState(params.get('service_id') ?? '')
  const [domainId, setDomainId] = useState('')
  const [subdomain, setSubdomain] = useState('')
  const [ingress, setIngress] = useState('tailscale')
  const [access, setAccess] = useState('private')
  const [deployment, setDeployment] = useState<Deployment | null>(null)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  const [confirmHost, setConfirmHost] = useState('')
  const [reviewed, setReviewed] = useState(false)
  const service = services.data?.find((s) => s.id === serviceId)
  const target = deployment ? services.data?.find((s) => s.id === deployment.service_id) : undefined
  const needsReview = !!target && target.classification !== 'safe'
  const isPublic = deployment ? deployment.access !== 'private' : false
  const typedOk = !isPublic || (!!deployment?.hostname && confirmHost === deployment.hostname)
  const checksBlock = !!preview && (preview.checks.some((c) => !c.ok) || preview.conflicts.length > 0)
  const approvable = !!deployment && deployment.state === 'READY_FOR_APPROVAL' && typedOk && (!needsReview || reviewed) && !checksBlock
  const cancellable = !!deployment && ['DRAFT', 'VALIDATION_FAILED', 'READY_FOR_APPROVAL', 'APPROVED'].includes(deployment.state)
  const createDraft = async (e: FormEvent) => {
    e.preventDefault()
    setError(null); setBusy(true); setPreview(null); setConfirmHost(''); setReviewed(false)
    try { setDeployment(await api.createDeployment({ service_id: serviceId, domain_id: domainId, subdomain, ingress, access })) } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const validate = async () => {
    if (!deployment) return
    setError(null); setBusy(true)
    try {
      const d = await api.validateDeployment(deployment.id)
      setDeployment(d)
      setPreview(await api.getPreview(deployment.id))
    } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const approve = async () => {
    if (!deployment || !approvable) return
    setError(null); setBusy(true)
    try { setDeployment(await api.approveDeployment(deployment.id, { approved_by: 'owner', reviewed: needsReview ? reviewed : undefined, confirm_hostname: isPublic ? confirmHost : undefined })) } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const apply = async () => {
    if (!deployment) return
    setError(null); setBusy(true)
    try { setDeployment(await api.applyDeployment(deployment.id)) } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const cancel = async () => {
    if (!deployment || !cancellable) return
    if (!window.confirm('Cancel this deployment?')) return
    setError(null); setBusy(true)
    try { setDeployment(await api.cancelDeployment(deployment.id)) } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const optionsChanged = async () => {
    if (!deployment) return
    setPreview(null)
    try { setDeployment(await api.getDeployment(deployment.id)) } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) }
  }
  return (
    <div>
      <PageTitle title='Publish' />
      {service?.classification === 'sensitive' ? <div className='mb-3 rounded-lg border border-bad/30 bg-bad/10 px-4 py-3 text-sm text-ink'>Sensitive service: it can only be published privately. Public access is refused.</div> : null}
      {error ? <div className='mb-3'><ErrorBox error={error} /></div> : null}
      <form onSubmit={createDraft} className='grid max-w-2xl gap-2'>
        <select className={inputCls} value={serviceId} onChange={(e) => setServiceId(e.target.value)} required>
          <option value=''>Select service</option>
          {services.data?.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.classification}, {s.exposure})</option>)}
        </select>
        <select className={inputCls} value={domainId} onChange={(e) => setDomainId(e.target.value)} required>
          <option value=''>Select domain</option>
          {domains.data?.map((d) => <option key={d.id} value={d.id}>{d.zone}</option>)}
        </select>
        <input className={inputCls} value={subdomain} onChange={(e) => setSubdomain(e.target.value)} placeholder='Subdomain' required />
        {/* Access first: it decides which ingress can work (Tailscale is private only; a tunnel is always public). */}
        <select aria-label='Access' className={inputCls} value={access} onChange={(e) => { setAccess(e.target.value); setIngress(e.target.value === 'private' ? 'tailscale' : 'direct') }}><option value='private'>private</option><option value='public'>public</option><option value='public_auth'>public_auth</option></select>
        <select aria-label='Ingress' className={inputCls} value={ingress} onChange={(e) => setIngress(e.target.value)}>
          {access === 'private' ? <option value='tailscale'>tailscale</option> : <><option value='direct'>direct (router port 443)</option><option value='tunnel'>tunnel</option></>}
        </select>
        <div><button type='submit' className={btnCls} disabled={busy}>{busy ? 'Working' : 'Create draft'}</button></div>
      </form>
      {access === 'public_auth' ? <div className='mt-4 max-w-2xl'><PublicAuthForm /></div> : null}
      {deployment ? (
        <div className='mt-6 rounded-lg border border-slate-800 bg-card p-4'>
          <div className='mb-3 flex flex-wrap items-center gap-2 text-sm'><span>Deployment</span><StateChip state={deployment.state} />{deployment.hostname ? <span className='font-mono text-xs'>{deployment.hostname}</span> : null}</div>
          {deployment.errors?.length ? <div className='mb-3 rounded-lg border border-bad/30 bg-bad/10 px-4 py-3 text-sm text-ink'>{deployment.errors.map((e) => <div key={e}>{e}</div>)}</div> : null}
          {isPublic ? (
            <div className='mb-3 rounded-lg border border-lamp/40 bg-lamp/10 px-4 py-3 text-sm text-ink'>
              <p>This deployment is {deployment.access === 'public_auth' ? 'public with basic auth' : 'public'}: once applied, {deployment.hostname} is reachable from the internet.</p>
              <label className='mt-2 block text-[13px] text-ink-2'>Type the hostname to enable Approve
                <input className={inputCls + ' mt-1 w-full font-mono'} value={confirmHost} onChange={(e) => setConfirmHost(e.target.value)} placeholder={deployment.hostname ?? ''} autoComplete='off' spellCheck={false} />
              </label>
            </div>
          ) : null}
          {needsReview ? (
            <label className='mb-3 flex items-center gap-2 text-[13px] text-ink-2'><input type='checkbox' checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} />I have checked what {target?.name} is ({target?.classification}) and want to publish it</label>
          ) : null}
          {checksBlock ? <div className='mb-3 rounded-lg border border-bad/30 bg-bad/10 px-4 py-3 text-sm text-ink'>A check failed or there is a conflict. Fix it and validate again before approving.</div> : null}
          <div className='flex flex-wrap gap-2'>
            <button type='button' onClick={validate} className={btnCls} disabled={busy}>Validate</button>
            <button type='button' onClick={approve} className={btnCls} disabled={busy || !approvable}>Approve</button>
            <button type='button' onClick={apply} className={btnCls} disabled={busy || deployment.state !== 'APPROVED'}>Apply</button>
            <button type='button' onClick={cancel} className={btnGhostCls} disabled={busy || !cancellable}>Cancel draft</button>
            <button type='button' onClick={async () => { if (deployment) setPreview(await api.getPreview(deployment.id)) }} className={btnGhostCls} disabled={busy}>Refresh preview</button>
          </div>
        </div>
      ) : null}
      {deployment ? <Readiness deployment={deployment} protocol={target?.protocol} onChanged={() => { void optionsChanged() }} /> : null}
      {preview ? (
        <div className='mt-6 rounded-lg border border-dashed border-slate-700 bg-card p-6'>
          <div className='mb-4 text-[13px] text-ink-2'>Preview: nothing is applied yet. Applying publishes the route below; DNS changes are written only when real DNS is switched on.</div><div className='mb-6'><RoutePath preview={preview} /></div>
          <dl className='grid max-w-2xl grid-cols-2 gap-x-4 gap-y-2 text-sm'>
            <dt className='text-slate-500'>Hostname</dt><dd className='font-mono text-xs'>{preview.hostname}</dd>
            <dt className='text-slate-500'>Backend</dt><dd className='font-mono text-xs'>{preview.backend ?? '-'}</dd>
            <dt className='text-slate-500'>Ingress</dt><dd>{preview.ingress}</dd>
            <dt className='text-slate-500'>Access</dt><dd>{preview.access}</dd>
            <dt className='text-slate-500'>DNS provider</dt><dd>{preview.dns_provider ?? '-'}</dd>
            <dt className='text-slate-500'>TLS</dt><dd>{preview.tls ? 'yes' : 'no'}</dd>
          </dl>
          <h3 className='mb-1 mt-4 text-sm font-medium text-slate-100'>DNS changes</h3>
          {preview.dns_changes?.length ? <ul className='list-disc pl-5 text-sm'>{preview.dns_changes.map((c, i) => <li key={i}>{c.action} {c.type} {c.name} -&gt; {c.content}</li>)}</ul> : <p className='text-sm text-slate-400'>No DNS changes</p>}
          <h3 className='mb-1 mt-4 text-sm font-medium text-slate-100'>Checks</h3>
          {preview.checks?.length ? <ul className='text-sm'>{preview.checks.map((c, i) => <li key={i}><Chip tone={c.ok ? 'green' : 'red'}>{c.ok ? 'pass' : 'fail'}</Chip> <span className='ml-1'>{c.name}{c.detail ? ' — ' + c.detail : ''}</span></li>)}</ul> : <p className='text-sm text-slate-400'>No checks</p>}
          {preview.conflicts?.length ? <div className='mt-4'><h3 className='mb-1 text-sm font-medium text-[#ff8589]'>Conflicts</h3><ul className='list-disc pl-5 text-sm text-ink-2'>{preview.conflicts.map((c, i) => <li key={i}>{c.kind} {c.hostname}: {c.detail}</li>)}</ul></div> : null}
          <h3 className='mb-1 mt-4 text-sm font-medium text-slate-100'>Proxy configuration</h3>
          {preview.traefik_yaml ? <pre className='overflow-auto rounded-lg bg-slate-950 p-3 text-xs text-slate-300'>{preview.traefik_yaml}</pre> : <p className='text-sm text-slate-400'>No proxy route to show.</p>}
        </div>
      ) : null}
      {services.loading || domains.loading ? <div className='mt-4'><Loading /></div> : null}
      {!services.data?.length && !services.loading ? <div className='mt-4'><EmptyState>No services to publish yet</EmptyState></div> : null}
    </div>
  )
}
