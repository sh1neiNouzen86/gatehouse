import { api, setToken } from './api'

// A random value that stays in this browser tab. The server only finishes a sign-in for the tab that started it.
const KEY = 'gatehouse.oauth.key'

function newKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(32))
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

/** Sends the browser to the provider. `link` needs a signed-in user and ties the provider account to this Gatehouse. */
export async function beginOAuth(providerId: string, purpose: 'login' | 'link'): Promise<void> {
  const key = newKey()
  sessionStorage.setItem(KEY, key)
  const { url } = await api.oauthStart(providerId, { browser_key: key, purpose })
  window.location.assign(url)
}

export interface OAuthReturn { error?: string; linked?: string }

const MESSAGES: Record<string, string> = {
  expired: 'That sign-in took too long or was already used. Start again.',
  refused: 'The provider did not approve the sign-in.',
  provider: 'The provider could not be reached or answered unexpectedly. Check the client ID, secret and issuer.',
}

async function complete(): Promise<OAuthReturn> {
  const match = /^#(oauth|oauth_error)=([A-Za-z0-9_-]+)$/.exec(window.location.hash)
  if (!match) return {}
  // Take it out of the address bar before anything else can read or reload it.
  window.history.replaceState(null, '', window.location.pathname + window.location.search)
  if (match[1] === 'oauth_error') return { error: MESSAGES[match[2]] ?? 'Sign-in failed.' }
  const key = sessionStorage.getItem(KEY) ?? ''
  sessionStorage.removeItem(KEY)
  if (!key) return { error: 'This tab did not start that sign-in. Start again from here.' }
  try {
    const result = await api.oauthFinish({ ticket: match[2], browser_key: key })
    if (result.token) setToken(result.token)
    if (result.linked) window.history.replaceState(null, '', import.meta.env.BASE_URL + 'settings')
    return { linked: result.linked }
  } catch (err) {
    return { error: err instanceof Error ? err.message : 'Sign-in failed.' }
  }
}

let pending: Promise<OAuthReturn> | null = null

/** Finishes a sign-in the provider sent back, once per page load (React runs effects twice in development). */
export function oauthReturn(): Promise<OAuthReturn> {
  pending ??= complete()
  return pending
}
