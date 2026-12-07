import AccountSettings from '../components/AccountSettings'
import { api, getToken, signOut, useApi } from '../api'
import { btnGhostCls, Chip, ErrorBox, Loading, PageTitle } from '../components/ui'

export default function Settings() {
  const version = useApi(() => api.getVersion(), [])
  const health = useApi(() => api.getHealth(), [])
  const reachable = !health.loading && !health.error && health.data?.status === 'ok'
  const handleSignOut = async () => {
    try { await api.logout() } catch { /* ignore */ }
    signOut()
  }
  return (
    <div>
      <PageTitle title='Settings' />
      {version.loading || health.loading ? <Loading /> : null}
      {version.error ? <div className='mb-3'><ErrorBox error={version.error} onRetry={version.reload} /></div> : null}
      {health.error ? <div className='mb-3'><ErrorBox error={health.error} onRetry={health.reload} /></div> : null}
      <dl className='grid max-w-2xl grid-cols-2 gap-x-4 gap-y-2 text-sm'>
        <dt className='text-ink-3'>API reachable</dt><dd><Chip tone={reachable ? 'green' : 'red'}>{reachable ? 'reachable' : 'unreachable'}</Chip></dd>
        <dt className='text-ink-3'>Health</dt><dd>{health.data?.status ?? '-'}</dd>
        <dt className='text-ink-3'>Name</dt><dd>{version.data?.name ?? '-'}</dd>
        <dt className='text-ink-3'>Version</dt><dd>{version.data?.version ?? '-'}</dd>
      </dl>
      <AccountSettings />
      {getToken() ? (
        <div className='mt-6'>
          <p className='max-w-2xl text-sm text-ink-2'>Signed in for this browser tab only.</p>
          <button type='button' className={btnGhostCls + ' mt-3'} onClick={handleSignOut}>Sign out</button>
        </div>
      ) : (
        <p className='mt-4 max-w-2xl text-sm text-ink-2'>No token is stored in this browser. In development the dev-server proxy adds it; otherwise you are asked for it when the API requires one.</p>
      )}
    </div>
  )
}
