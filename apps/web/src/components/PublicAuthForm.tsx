import { useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError, req, useApi } from '../api'
import { btnCls, ErrorBox, inputCls } from './ui'

type PublicAuthStatus = { configured: boolean; username: string | null }

export default function PublicAuthForm() {
  const status = useApi(() => req<PublicAuthStatus>('/api/v1/public-auth'), [])
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [repeat, setRepeat] = useState('')
  const [error, setError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState(false)
  const valid = username.length >= 1 && username.length <= 64 && password.length >= 12 && password === repeat
  const save = async (e: FormEvent) => {
    e.preventDefault()
    if (!valid || busy) return
    setError(null); setBusy(true); setSaved(false)
    try {
      await req<PublicAuthStatus>('/api/v1/public-auth', { method: 'PUT', body: JSON.stringify({ username, password }) })
      setPassword(''); setRepeat(''); setSaved(true); status.reload()
    } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }
  return (
    <div className='rounded-lg border border-slate-800 bg-card p-4'>
      <h3 className='mb-1 text-sm font-medium text-slate-100'>Public sign-in</h3>
      {status.loading ? <p className='text-sm text-slate-400'>Loading</p> : status.data?.configured ? <p className='mb-3 text-sm text-slate-400'>Sign-in set for {status.data.username}</p> : <p className='mb-3 text-sm text-slate-400'>No sign-in set</p>}
      {status.error ? <div className='mb-3'><ErrorBox error={status.error} /></div> : null}
      {error ? <div className='mb-3'><ErrorBox error={error} /></div> : null}
      {saved ? <p className='mb-3 text-sm text-slate-300'>Sign-in saved.</p> : null}
      <form onSubmit={save} className='grid gap-2'>
        <input className={inputCls} value={username} onChange={(e) => setUsername(e.target.value)} placeholder='Username' autoComplete='username' required />
        <input className={inputCls} type='password' value={password} onChange={(e) => setPassword(e.target.value)} placeholder='Password' autoComplete='new-password' required />
        <input className={inputCls} type='password' value={repeat} onChange={(e) => setRepeat(e.target.value)} placeholder='Repeat password' autoComplete='new-password' required />
        <p className='text-xs text-slate-400'>At least 12 characters; stored only as a hash.</p>
        <div><button type='submit' className={btnCls} disabled={!valid || busy}>{busy ? 'Saving' : 'Save sign-in'}</button></div>
      </form>
    </div>
  )
}
