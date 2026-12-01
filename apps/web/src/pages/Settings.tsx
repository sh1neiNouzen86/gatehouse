import { api, getToken, signOut, useApi } from '../api'
import { btnGhostCls, Chip, ErrorBox, Loading, PageTitle } from '../components/ui'

export default function Settings() {
  const version = useApi(() => api.getVersion(), [])
  const health = useApi(() => api.getHealth(), [])
  const reachable = !health.loading && !health.error && health.data?.status === 'ok'
  return (
    <div>
      <PageTitle title='Settings' />
      {version.loading || health.loading ? <Loading /> : null}
      {version.error ? <div className='mb-3'><ErrorBox error={version.error} onRetry={version.reload} /></div> : null}
      {health.error ? <div className='mb-3'><ErrorBox error={health.error} onRetry={health.reload} /></div> : null}
      <dl className='grid max-w-2xl grid-cols-2 gap-x-4 gap-y-2 text-sm'>
        <dt className='text-slate-500'>API reachable</dt><dd><Chip tone={reachable ? 'green' : 'red'}>{reachable ? 'reachable' : 'unreachable'}</Chip></dd>
        <dt className='text-slate-500'>Health</dt><dd>{health.data?.status ?? '-'}</dd>
        <dt className='text-slate-500'>Name</dt><dd>{version.data?.name ?? '-'}</dd>
        <dt className='text-slate-500'>Version</dt><dd>{version.data?.version ?? '-'}</dd>
      </dl>
      {getToken() ? (
        <div className='mt-6'>
          <p className='max-w-2xl text-sm text-slate-400'>You are signed in with an API token that is kept for this browser tab only.</p>
          <button type='button' className={btnGhostCls + ' mt-3'} onClick={signOut}>Sign out</button>
        </div>
      ) : (
        <p className='mt-4 max-w-2xl text-sm text-slate-400'>No token is stored in this browser. In development the dev-server proxy adds it; otherwise you are asked for it when the API requires one.</p>
      )}
    </div>
  )
}
