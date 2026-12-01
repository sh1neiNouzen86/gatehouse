import { useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError, api, setToken } from '../api'
import { btnCls, cardCls, inputCls } from './ui'

export default function SignIn({ onSignedIn }: { onSignedIn: () => void }) {
  const [value, setValue] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const token = value.trim()
    if (!token) return
    setBusy(true)
    setError('')
    setToken(token)
    try {
      await api.getOverview()
      setValue('')
      onSignedIn()
    } catch (err) {
      setToken('')
      setError(err instanceof ApiError && err.status === 401 ? 'That token was not accepted.' : err instanceof Error ? err.message : 'Could not sign in.')
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className='flex min-h-screen items-center justify-center bg-page px-4 text-ink'>
      <form onSubmit={submit} className={cardCls + ' w-full max-w-sm p-6'}>
        <h1 className='text-lg font-medium'>Gatehouse</h1>
        <p className='mt-1 text-sm text-ink-2'>Enter the API token to continue. It is kept for this browser tab only.</p>
        <label className='mt-5 block text-[13px] text-ink-2' htmlFor='gh-token'>API token</label>
        <input id='gh-token' type='password' autoComplete='off' spellCheck={false} autoFocus value={value} onChange={(e) => setValue(e.target.value)} className={inputCls + ' mt-1 w-full font-mono'} />
        {error ? <p role='alert' className='mt-3 text-sm text-[#ff8589]'>{error}</p> : null}
        <button type='submit' className={btnCls + ' mt-5 w-full'} disabled={busy || !value.trim()}>{busy ? 'Checking' : 'Sign in'}</button>
      </form>
    </div>
  )
}
