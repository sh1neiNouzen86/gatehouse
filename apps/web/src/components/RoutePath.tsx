import type { ReactNode } from 'react'
import type { Preview } from '../api'
import { Dot } from './ui'

function Stop({ title, sub, lamp, mono }: { title: ReactNode; sub: string; lamp?: boolean; mono?: boolean }) {
  return (
    <div className='min-w-0 rounded-lg border border-slate-800 bg-raised px-4 py-3'>
      <div className='flex items-center gap-2 text-sm text-ink'>{lamp !== undefined ? <Dot kind={lamp ? 'open' : 'closed'} /> : null}{title}</div>
      <div className={'mt-1 truncate text-xs text-ink-3 ' + (mono ? 'font-mono' : '')}>{sub}</div>
    </div>
  )
}

function Link({ label, lit }: { label: string; lit: boolean }) {
  return (
    <div className='flex items-center gap-3 px-2 py-1 md:flex-1 md:flex-col md:justify-center md:gap-1'>
      <span className='text-xs text-ink-3'>{label}</span>
      <div className={'h-px flex-1 md:w-full md:flex-none ' + (lit ? 'bg-lamp' : 'bg-slate-700')} />
    </div>
  )
}

/** How a request reaches the service. The amber line is the stretch that is open to the internet. */
export default function RoutePath({ preview }: { preview: Preview }) {
  const open = preview.access !== 'private'
  const via = preview.ingress === 'tunnel' ? 'Cloudflare Tunnel' : preview.ingress === 'direct' ? 'Direct' : 'Tailscale'
  return (
    <div className='flex flex-col md:flex-row md:items-stretch'>
      <Stop lamp={open} title={open ? 'Internet' : 'Tailnet device'} sub={open ? 'Anyone can connect' : 'Your devices only'} />
      <Link label={via} lit={open} />
      <Stop title='Traefik' sub={preview.hostname} mono />
      <Link label='Local' lit={false} />
      <Stop title='Service' sub={preview.backend || 'not set'} mono />
    </div>
  )
}
