import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError, api, useApi } from '../api'
import type { ProviderKind } from '../api'
import { beginOAuth, oauthReturn } from '../oauth'
import { btnCls, btnDangerCls, btnGhostCls, cardCls, ErrorBox, inputCls, Loading } from './ui'

export default function AccountSettings() {
  const me = useApi(() => api.me(), [])
  const back = useApi(() => oauthReturn(), [])
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [repeat, setRepeat] = useState('')
  const [current, setCurrent] = useState('')
  const [error, setError] = useState<ApiError | null>(null)
  const [busy, setBusy] = useState(false)
  const [saved, setSaved] = useState(false)
  const [kind, setKind] = useState<ProviderKind>('github')
  const [label, setLabel] = useState('')
  const [issuer, setIssuer] = useState('')
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null)

  useEffect(() => {
    if (me.data && me.data.username) setUsername(me.data.username)
  }, [me.data])

  const meData = me.data
  const showCurrent = !!meData && meData.via !== 'api_token' && meData.username !== null
  const valid = /^[A-Za-z0-9._-]{1,64}$/.test(username) && password.length >= 12 && password.length <= 72 && password === repeat && (!showCurrent || current.length > 0)
  const addValid = label.trim().length > 0 && clientId.trim().length > 0 && clientSecret.length > 0 && (kind !== 'oidc' || issuer.trim().length > 0)

  const save = async (e: FormEvent) => {
    e.preventDefault()
    if (!valid || busy) return
    setError(null); setBusy(true); setSaved(false)
    try {
      await api.saveAccount({ username, password, current_password: showCurrent ? current : '' })
      setPassword(''); setRepeat(''); setCurrent(''); setSaved(true); me.reload()
    } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }

  const add = async (e: FormEvent) => {
    e.preventDefault()
    if (!addValid || busy) return
    setError(null); setBusy(true)
    try {
      await api.addProvider({ kind, label: label.trim(), issuer: kind === 'oidc' ? issuer.trim() : '', client_id: clientId.trim(), client_secret: clientSecret })
      setKind('github'); setLabel(''); setIssuer(''); setClientId(''); setClientSecret(''); me.reload()
    } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }

  const unlink = async (id: string) => {
    if (busy) return
    setError(null); setBusy(true)
    try { await api.deleteIdentity(id); me.reload() } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }

  const remove = async (id: string) => {
    if (confirmRemove !== id) { setConfirmRemove(id); return }
    if (busy) return
    setError(null); setBusy(true)
    try { await api.deleteProvider(id); setConfirmRemove(null); me.reload() } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)) } finally { setBusy(false) }
  }

  const link = async (id: string) => {
    if (busy) return
    setError(null); setBusy(true)
    try { await beginOAuth(id, 'link') } catch (err) { setError(err instanceof ApiError ? err : new ApiError('error', String(err), 0)); setBusy(false) }
  }

  const redirectOrigin = (() => {
    if (!meData) return ''
    try { return new URL(meData.redirect_uri).origin } catch { return '' }
  })()

  return (
    <div className='mt-8 grid max-w-2xl gap-4'>
      {back.data?.linked ? <p className='text-sm text-ink-2'>Linked {back.data.linked}. You can now sign in with it.</p> : null}
      {error ? <ErrorBox error={error} /> : null}
      {me.loading && !meData ? <Loading /> : null}
      {me.error ? <ErrorBox error={me.error} onRetry={me.reload} /> : null}
      {meData ? (
        <>
          <div className={cardCls + ' p-4'}>
            <h3 className='mb-1 text-sm font-medium text-ink'>Your sign-in</h3>
            <p className='mb-3 text-sm text-ink-2'>{meData.username ? 'Username: ' + meData.username : 'No username and password yet.'}</p>
            {meData.via === 'api_token' ? <p className='mb-3 text-sm text-ink-2'>You are signed in with the API token.</p> : null}
            {saved ? <p className='mb-3 text-sm text-ink-2'>Saved.</p> : null}
            <form onSubmit={save} className='grid gap-2'>
              <label className='grid gap-1 text-sm text-ink-2'>Username<input className={inputCls} value={username} onChange={(e) => setUsername(e.target.value)} autoComplete='username' required /></label>
              <label className='grid gap-1 text-sm text-ink-2'>New password<input className={inputCls} type='password' value={password} onChange={(e) => setPassword(e.target.value)} autoComplete='new-password' required /></label>
              <label className='grid gap-1 text-sm text-ink-2'>Repeat password<input className={inputCls} type='password' value={repeat} onChange={(e) => setRepeat(e.target.value)} autoComplete='new-password' required /></label>
              {showCurrent ? <label className='grid gap-1 text-sm text-ink-2'>Current password<input className={inputCls} type='password' value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete='current-password' required /></label> : null}
              <p className='text-xs text-ink-2'>At least 12 characters; stored only as a hash.</p>
              <div><button type='submit' className={btnCls} disabled={!valid || busy}>{busy ? 'Saving' : 'Save sign-in'}</button></div>
            </form>
          </div>
          <div className={cardCls + ' p-4'}>
            <h3 className='mb-1 text-sm font-medium text-ink'>OAuth sign-in</h3>
            <p className='mb-3 text-sm text-ink-2'>Create an OAuth app at your provider with this callback address:</p>
            <p className='mb-3 text-sm'><code className='break-all font-mono text-xs text-ink-2'>{meData.redirect_uri}</code></p>
            {redirectOrigin && redirectOrigin !== window.location.origin ? <p className='mb-3 text-sm text-ink-2'>Open Gatehouse at {redirectOrigin} to use OAuth. This tab is on a different address.</p> : null}
            {meData.providers.length === 0 ? <p className='mb-3 text-sm text-ink-2'>No provider added.</p> : null}
            {meData.providers.map((provider) => (
              <div key={provider.id} className='mb-3 rounded-lg border border-slate-800 p-3'>
                <p className='text-sm text-ink'>{provider.label}</p>
                <p className='text-sm text-ink-2'>{provider.kind === 'github' ? 'GitHub' : 'OpenID Connect'}</p>
                {provider.issuer ? <p className='text-sm text-ink-2'>Issuer: {provider.issuer}</p> : null}
                <p className='text-sm text-ink-2'>Client ID: {provider.client_id}</p>
                {meData.identities.filter((identity) => identity.provider_id === provider.id).map((identity) => (
                  <div key={identity.id} className='mt-2 flex items-center justify-between gap-2'>
                    <span className='text-sm text-ink-2'>{identity.display}</span>
                    <button type='button' className={btnGhostCls} disabled={busy} onClick={() => unlink(identity.id)}>Unlink</button>
                  </div>
                ))}
                <div className='mt-3 flex flex-wrap gap-2'>
                  <button type='button' className={btnGhostCls} disabled={busy} onClick={() => link(provider.id)}>Link my account</button>
                  <button type='button' className={btnDangerCls} disabled={busy} onClick={() => remove(provider.id)}>{confirmRemove === provider.id ? 'Confirm remove' : 'Remove'}</button>
                </div>
              </div>
            ))}
            <form onSubmit={add} className='grid gap-2'>
              <label className='grid gap-1 text-sm text-ink-2'>Provider kind<select className={inputCls} value={kind} onChange={(e) => setKind(e.target.value as ProviderKind)}><option value='github'>GitHub</option><option value='oidc'>OpenID Connect</option></select></label>
              <label className='grid gap-1 text-sm text-ink-2'>Name on the sign-in button<input className={inputCls} value={label} onChange={(e) => setLabel(e.target.value)} required /></label>
              {kind === 'oidc' ? <label className='grid gap-1 text-sm text-ink-2'>Issuer URL<input className={inputCls} value={issuer} onChange={(e) => setIssuer(e.target.value)} placeholder='https://accounts.google.com' required /></label> : null}
              <label className='grid gap-1 text-sm text-ink-2'>Client ID<input className={inputCls} value={clientId} onChange={(e) => setClientId(e.target.value)} required /></label>
              <label className='grid gap-1 text-sm text-ink-2'>Client secret<input className={inputCls} type='password' value={clientSecret} onChange={(e) => setClientSecret(e.target.value)} autoComplete='off' required /></label>
              <div><button type='submit' className={btnCls} disabled={!addValid || busy}>{busy ? 'Adding' : 'Add provider'}</button></div>
            </form>
          </div>
        </>
      ) : null}
    </div>
  )
}
