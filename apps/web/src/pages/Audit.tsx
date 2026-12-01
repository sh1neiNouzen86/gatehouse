import { api, useApi, formatDetail } from '../api'
import { EmptyState, ErrorBox, Loading, PageTitle } from '../components/ui'

export default function Audit() {
  const list = useApi(() => api.listAudit(100), [])
  return (
    <div>
      <PageTitle title='Audit' />
      {list.loading ? <Loading /> : list.error ? <ErrorBox error={list.error} onRetry={list.reload} /> : !list.data?.length ? <EmptyState>No audit events yet</EmptyState> : (
        <table className='w-full text-sm'>
          <thead><tr className='border-b border-slate-800 text-left text-slate-400'><th className='py-2 pr-2'>When</th><th className='py-2 pr-2'>Actor</th><th className='py-2 pr-2'>Action</th><th className='py-2 pr-2'>Target</th><th className='py-2'>Detail</th></tr></thead>
          <tbody>
            {list.data.map((e) => (
              <tr key={e.id} className='border-b border-slate-800/60'>
                <td className='py-2 pr-2 whitespace-nowrap'>{new Date(e.at).toLocaleString()}</td>
                <td className='py-2 pr-2'>{e.actor}</td>
                <td className='py-2 pr-2'>{e.action}</td>
                <td className='py-2 pr-2 font-mono text-xs'>{e.target_type}{e.target_id ? ' ' + e.target_id : ''}</td>
                <td className='py-2'>{formatDetail(e.detail)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
