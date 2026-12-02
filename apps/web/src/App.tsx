import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { BrowserRouter, NavLink, Route, Routes } from 'react-router-dom'
import { Activity, Globe, Layers, LayoutGrid, ListChecks, Network, ScrollText, Settings as SettingsIcon, Upload } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import Overview from './pages/Overview'
import Services from './pages/Services'
import ServiceDetail from './pages/ServiceDetail'
import Publish from './pages/Publish'
import Deployments from './pages/Deployments'
import Monitor from './pages/Monitor'
import Nodes from './pages/Nodes'
import DnsConnections from './pages/DnsConnections'
import Audit from './pages/Audit'
import Settings from './pages/Settings'
import SignIn from './components/SignIn'
import { UNAUTHORIZED_EVENT } from './api'
import { oauthReturn } from './oauth'
import type { OAuthReturn } from './oauth'

type Item = { to: string; label: string; icon: LucideIcon; end?: boolean }
const groups: { label: string; items: Item[] }[] = [
  {
    label: 'Operate',
    items: [
      { to: '/', label: 'Overview', icon: LayoutGrid, end: true },
      { to: '/services', label: 'Services', icon: Layers },
      { to: '/publish', label: 'Publish', icon: Upload },
      { to: '/deployments', label: 'Deployments', icon: ListChecks },
      { to: '/monitor', label: 'Monitor', icon: Activity },
    ],
  },
  {
    label: 'Infrastructure',
    items: [
      { to: '/nodes', label: 'Nodes', icon: Network },
      { to: '/dns', label: 'DNS', icon: Globe },
    ],
  },
  {
    label: 'System',
    items: [
      { to: '/audit', label: 'Audit', icon: ScrollText },
      { to: '/settings', label: 'Settings', icon: SettingsIcon },
    ],
  },
]

function Mark() {
  return (
    <svg width='18' height='18' viewBox='0 0 18 18' fill='none' aria-hidden='true'>
      <path d='M3 16V6l6-4 6 4v10M7 16v-5h4v5' stroke='currentColor' strokeWidth='1.5' strokeLinecap='round' strokeLinejoin='round' />
    </svg>
  )
}

// Finishes a sign-in an OAuth provider sent back, then shows the sign-in screen whenever the API answers 401.
function AuthGate({ children }: { children: ReactNode }) {
  const [locked, setLocked] = useState(false)
  const [epoch, setEpoch] = useState(0)
  const [back, setBack] = useState<OAuthReturn | null>(null)
  useEffect(() => {
    let live = true
    oauthReturn().then((r) => { if (live) setBack(r) })
    return () => { live = false }
  }, [])
  useEffect(() => {
    const on = () => setLocked(true)
    window.addEventListener(UNAUTHORIZED_EVENT, on)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, on)
  }, [])
  if (!back) return null
  if (locked) return <SignIn notice={back.error} onSignedIn={() => { setBack({}); setLocked(false); setEpoch((e) => e + 1) }} />
  return (
    <div key={epoch}>
      {back.error ? <p role='alert' className='border-b border-slate-800 bg-card px-4 py-2 text-sm text-[#ff8589]'>{back.error}</p> : null}
      {children}
    </div>
  )
}

export default function App() {
  return (
    <AuthGate>
    <BrowserRouter basename={import.meta.env.BASE_URL}>
      <div className='flex min-h-screen bg-page text-ink'>
        <aside className='sticky top-0 flex h-screen w-60 shrink-0 flex-col border-r border-slate-800 bg-deep px-4 py-5'>
          <div className='mb-6 flex h-8 items-center gap-2 px-2 text-ink'>
            <Mark />
            <span className='text-[17px] font-medium leading-none'>Gatehouse</span>
          </div>
          <nav className='flex flex-col'>
            {groups.map((group) => (
              <div key={group.label} className='mt-6 first:mt-0'>
                <div className='mb-2 px-2 text-xs text-ink-3'>{group.label}</div>
                <div className='flex flex-col gap-0.5'>
                  {group.items.map(({ to, label, icon: Icon, end }) => (
                    <NavLink
                      key={to}
                      to={to}
                      end={end}
                      className={({ isActive }) =>
                        'flex h-8 items-center gap-3 rounded-lg px-2 text-sm transition-colors duration-150 ease-gate ' +
                        (isActive ? 'bg-raised text-ink shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]' : 'text-ink-2 hover:bg-white/5 hover:text-ink')
                      }
                    >
                      <Icon size={16} strokeWidth={1.5} className='shrink-0' />
                      {label}
                    </NavLink>
                  ))}
                </div>
              </div>
            ))}
          </nav>
        </aside>
        <main className='min-w-0 flex-1 px-8 py-8'>
          <div className='mx-auto w-full max-w-[1440px]'>
            <Routes>
              <Route path='/' element={<Overview />} />
              <Route path='/services' element={<Services />} />
              <Route path='/services/:id' element={<ServiceDetail />} />
              <Route path='/publish' element={<Publish />} />
              <Route path='/deployments' element={<Deployments />} />
              <Route path='/monitor' element={<Monitor />} />
              <Route path='/nodes' element={<Nodes />} />
              <Route path='/dns' element={<DnsConnections />} />
              <Route path='/audit' element={<Audit />} />
              <Route path='/settings' element={<Settings />} />
            </Routes>
          </div>
        </main>
      </div>
    </BrowserRouter>
    </AuthGate>
  )
}
