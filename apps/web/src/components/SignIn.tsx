import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError, api, setToken } from '../api'
import type { AuthState } from '../api'
import { beginOAuth } from '../oauth'
import { btnCls, btnGhostCls, cardCls, inputCls } from './ui'

export default function SignIn({ onSignedIn, notice }: { onSignedIn: () => void; notice?: string }) {
  const [state, setState] = useState<AuthState | null>(null)
  const [loading, setLoading] = useState(true)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [token, setTokenValue] = useState('')
  const [showToken, setShowToken] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let live = true
    api.authState().then((s) => { if (live) setState(s) }).catch(() => { if (live) setState({ account: false, providers: [], redirect_uri: '' }) }).finally(() => { if (live) setLoading(false) })
    return () => { live = false }
  }, [])

  const submitLogin = async (e: FormEvent) => {
    e.preventDefault()
    if (!username.trim() || !password) return
    setBusy(true)
    setError('')
    setToken('')
    try {
      const s = await api.login({ username: username.trim(), password })
      setToken(s.token)
      setPassword('')
      onSignedIn()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not sign in.')
    } finally {
      setBusy(false)
    }
  }

  const submitToken = async (e: FormEvent) => {
    e.preventDefault()
    const value = token.trim()
    if (!value) return
    setBusy(true)
    setError('')
    setToken(value)
    try {
      await api.getOverview()
      setTokenValue('')
      onSignedIn()
    } catch (err) {
      setToken('')
      setError(err instanceof ApiError && err.status === 401 ? 'That token was not accepted.' : err instanceof Error ? err.message : 'Could not sign in.')
    } finally {
      setBusy(false)
    }
  }

  const signInWith = async (id: string) => {
    setError('')
    try {
      await beginOAuth(id, 'login')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not sign in.')
    }
  }

  const account = state?.account ?? false
  const providers = state?.providers ?? []
  const useToken = !account || showToken
  return (
    <div className='flex min-h-screen items-center justify-center bg-page px-4 text-ink'>
      <div className={cardCls + ' w-full max-w-sm p-6'}>
        <h1 className='text-lg font-medium'>Gatehouse</h1>
        <p className='mt-1 text-sm text-ink-2'>Sign-in is kept for this browser tab only.</p>
        {notice ? <p role='alert' className='mt-3 text-sm text-bad'>{notice}</p> : null}
        {loading ? <p className='mt-5 text-sm text-ink-2'>Loading</p> : (
          <>
            {!account ? <p className='mt-5 text-sm text-ink-2'>No password sign-in yet. Sign in with the API token once, then create one in Settings.</p> : null}
            {useToken ? (
              <form onSubmit={submitToken}>
                <label className='mt-5 block text-[13px] text-ink-2' htmlFor='gh-token'>API token</label>
                <input id='gh-token' type='password' autoComplete='off' spellCheck={false} autoFocus value={token} onChange={(e) => setTokenValue(e.target.value)} className={inputCls + ' mt-1 w-full font-mono'} />
                {error ? <p role='alert' className='mt-3 text-sm text-bad'>{error}</p> : null}
                <button type='submit' className={btnCls + ' mt-5 w-full'} disabled={busy || !token.trim()}>{busy ? 'Checking' : 'Sign in'}</button>
              </form>
            ) : (
              <form onSubmit={submitLogin}>
                <label className='mt-5 block text-[13px] text-ink-2' htmlFor='gh-username'>Username</label>
                <input id='gh-username' type='text' autoComplete='username' autoFocus value={username} onChange={(e) => setUsername(e.target.value)} className={inputCls + ' mt-1 w-full'} />
                <label className='mt-4 block text-[13px] text-ink-2' htmlFor='gh-password'>Password</label>
                <input id='gh-password' type='password' autoComplete='current-password' value={password} onChange={(e) => setPassword(e.target.value)} className={inputCls + ' mt-1 w-full'} />
                {error ? <p role='alert' className='mt-3 text-sm text-bad'>{error}</p> : null}
                <button type='submit' className={btnCls + ' mt-5 w-full'} disabled={busy || !username.trim() || !password}>{busy ? 'Signing in' : 'Sign in'}</button>
              </form>
            )}
            {providers.map((p) => (
              <button key={p.id} type='button' className={btnGhostCls + ' mt-3 w-full'} onClick={() => signInWith(p.id)}>Continue with {p.label}</button>
            ))}
            {account && !showToken ? <button type='button' className='mt-4 w-full text-center text-sm text-ink-2 underline' onClick={() => { setError(''); setShowToken(true) }}>Use the API token instead</button> : null}
            {account && showToken ? <button type='button' className='mt-4 w-full text-center text-sm text-ink-2 underline' onClick={() => { setError(''); setShowToken(false) }}>Use username and password</button> : null}
          </>
        )}
      </div>
    </div>
  )
}
