import type { ReactNode } from 'react'
import { ApiError } from '../api'

export const cardCls = 'rounded-xl border border-slate-800 bg-card'

export function Loading() {
  return <div className='py-12 text-center text-sm text-ink-3'>Loading</div>
}

export function ErrorBox({ error, onRetry }: { error: ApiError | Error | string | null; onRetry?: () => void }) {
  if (!error) return null
  const msg = typeof error === 'string' ? error : error.message
  const code = error instanceof ApiError ? error.code + (error.status ? ' (' + error.status + ')' : '') : ''
  return (
    <div className='rounded-lg border border-bad/30 bg-bad/10 px-4 py-3 text-sm'>
      <div className='flex items-center gap-2 text-ink'><Dot kind='bad' />{code || 'Error'}</div>
      <div className='mt-1 text-ink-2'>{msg}</div>
      {onRetry ? <button type='button' onClick={onRetry} className={btnGhostCls + ' mt-3 h-8 px-3'}>Retry</button> : null}
    </div>
  )
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <div className='rounded-xl border border-dashed border-slate-800 px-4 py-8 text-center text-sm text-ink-3'>{children}</div>
}

/** The gate lamp. `closed` (hollow ring) is private, `open` (amber) is public. Amber means nothing else. */
export type LampKind = 'ok' | 'bad' | 'open' | 'closed' | 'info' | 'idle'
export function Dot({ kind }: { kind: LampKind }) {
  const cls: Record<LampKind, string> = {
    ok: 'bg-ok',
    bad: 'bg-bad',
    open: 'bg-lamp',
    closed: 'border border-ink-3',
    info: 'bg-ink-2',
    idle: 'bg-ink-3/40',
  }
  return <span aria-hidden='true' className={'inline-block h-2 w-2 shrink-0 rounded-full ' + cls[kind]} />
}

function Status({ kind, children }: { kind: LampKind; children: ReactNode }) {
  return <span className='inline-flex items-center gap-2 whitespace-nowrap text-[13px] text-ink-2'><Dot kind={kind} />{children}</span>
}

type Tone = 'green' | 'amber' | 'red' | 'neutral' | 'blue'
const toneLamp: Record<Tone, LampKind> = { green: 'ok', red: 'bad', blue: 'info', amber: 'idle', neutral: 'idle' }
export function Chip({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <Status kind={toneLamp[tone]}>{children}</Status>
}

export function HealthChip({ health }: { health: string }) {
  return <Status kind={health === 'healthy' ? 'ok' : health === 'unhealthy' ? 'bad' : 'idle'}>{health[0].toUpperCase() + health.slice(1)}</Status>
}

export function ExposureChip({ exposure }: { exposure: string }) {
  return exposure === 'public' ? <Status kind='open'>Public</Status> : <Status kind='closed'>Private</Status>
}

const stateLabel = (state: string) => {
  const words = state.toLowerCase().replace(/_/g, ' ')
  return words[0].toUpperCase() + words.slice(1)
}
export function StateChip({ state }: { state: string }) {
  let kind: LampKind = 'idle'
  if (state === 'ACTIVE') kind = 'ok'
  else if (state === 'DRAFT' || state === 'VALIDATING' || state === 'APPLYING' || state === 'VERIFYING' || state === 'READY_FOR_APPROVAL' || state === 'APPROVED') kind = 'info'
  else if (state === 'VALIDATION_FAILED' || state === 'APPLY_FAILED' || state === 'VERIFICATION_FAILED') kind = 'bad'
  return <Status kind={kind}>{stateLabel(state)}</Status>
}

export function ClassificationChip({ classification }: { classification: string }) {
  const kind: LampKind = classification === 'safe' ? 'ok' : classification === 'sensitive' ? 'bad' : 'idle'
  return <Status kind={kind}>{classification[0].toUpperCase() + classification.slice(1)}</Status>
}

export function PageTitle({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className='mb-8 flex items-end justify-between gap-4'>
      <h1 className='text-[28px] font-medium leading-[1.15] text-ink'>{title}</h1>
      <div className='flex gap-2'>{children}</div>
    </div>
  )
}

const control = 'h-9 rounded-lg text-sm transition-[background-color,border-color,transform] duration-150 ease-gate disabled:opacity-50'
export const inputCls = 'rounded-lg border border-slate-800 bg-raised px-3 h-9 text-sm text-ink placeholder:text-ink-3 transition-colors duration-150 ease-gate hover:border-slate-700 focus:border-ink-3 focus:outline-none'
export const btnCls = control + ' inline-flex items-center justify-center bg-ink px-4 font-medium text-page shadow-[inset_0_1px_0_rgba(255,255,255,0.12)] hover:bg-white active:scale-[0.98]'
export const btnGhostCls = control + ' inline-flex items-center justify-center border border-slate-700 bg-raised px-4 text-ink hover:bg-slate-700/60 active:scale-[0.98]'
export const btnDangerCls = control + ' inline-flex items-center justify-center border border-bad/40 bg-raised px-4 text-[#ff8589] hover:bg-bad/10 active:scale-[0.98]'
