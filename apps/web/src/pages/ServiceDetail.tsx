import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ApiError, api, useApi } from '../api'
import { btnCls, btnDangerCls, btnGhostCls, ClassificationChip, EmptyState, ErrorBox, ExposureChip, HealthChip, inputCls, Loading, PageTitle } from '../components/ui'

export default function ServiceDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const svc = useApi(() => api.getService(id ?? ''), [id])
  const [name, setName] = useState('')
  const [notes, setNotes] = useState('')
  const [editing, setEditing] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  const startEdit = () => { if (svc.data) { setName(svc.data.name); setNotes(svc.data.notes ?? ''); setEditing(true) } }
  const save = async (e: FormEvent) => {
    e.preventDefault()
    if (!id) return
    setError(null); setBusy(true)
    try { await api.updateService(id, { name, notes }); setEditing(false); await svc.reload() } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  const archive = async () => {
    if (!id || !window.confirm('Archive this service?')) return
    setError(null); setBusy(true)
    try { await api.deleteService(id); navigate('/services') } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  if (svc.loading) return <Loading />
  if (svc.error) return <ErrorBox error={svc.error} onRetry={svc.reload} />
  if (!svc.data) return <EmptyState>Service not found</EmptyState>
  const s = svc.data
  return (
    <div>
      <PageTitle title={s.name}>
        <Link to={'/publish?service_id=' + s.id} className={btnCls}>Publish</Link>
        <button type='button' onClick={archive} className={btnDangerCls} disabled={busy}>Archive</button>
      </PageTitle>
      {error ? <div className='mb-3'><ErrorBox error={error} /></div> : null}
      <dl className='grid max-w-2xl grid-cols-2 gap-x-4 gap-y-2 text-sm'>
        <dt className='text-slate-500'>Node</dt><dd>{s.node_name ?? s.node_id}</dd>
        <dt className='text-slate-500'>Endpoint</dt><dd className='font-mono text-xs'>{s.address ? s.address + ':' + s.port : s.port} ({s.protocol})</dd>
        <dt className='text-slate-500'>Source</dt><dd>{s.source}</dd>
        <dt className='text-slate-500'>Health</dt><dd><HealthChip health={s.health} /></dd>
        <dt className='text-slate-500'>Classification</dt><dd><ClassificationChip classification={s.classification} />{s.classification_reason ? <span className='ml-2 text-slate-400'>{s.classification_reason}</span> : null}</dd>
        <dt className='text-slate-500'>Exposure</dt><dd><ExposureChip exposure={s.exposure} /></dd>
        <dt className='text-slate-500'>Notes</dt><dd>{s.notes ?? '-'}</dd>
        <dt className='text-slate-500'>Created</dt><dd>{new Date(s.created_at).toLocaleString()}</dd>
      </dl>
      <h2 className='mb-3 mt-12 text-[15px] font-medium text-ink'>Edit</h2>
      {editing ? (
        <form onSubmit={save} className='grid max-w-2xl gap-2'>
          <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} placeholder='Name' required />
          <textarea className={inputCls} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder='Notes' rows={3} />
          <div className='flex gap-2'><button type='submit' className={btnCls} disabled={busy}>Save</button><button type='button' onClick={() => setEditing(false)} className={btnGhostCls}>Cancel</button></div>
        </form>
      ) : <button type='button' onClick={startEdit} className={btnGhostCls}>Edit name / notes</button>}
    </div>
  )
}
