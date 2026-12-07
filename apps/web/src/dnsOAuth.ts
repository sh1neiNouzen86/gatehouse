import { api } from './api'
import type { DnsConnection } from './api'

// A random value that stays in this browser tab. The server only finishes a sign-in for the tab that started it.
// No provider token is ever stored or returned to this file: the callback carries an opaque ticket in the
// URL fragment, it is consumed immediately, and finish returns only the created DnsConnection.
const KEY = 'gatehouse.dns-oauth.key'

function newKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(32))
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

/** Sends the browser to the provider to connect a DNS account, using a sign-in profile stored on the server. */
export async function beginDnsOAuthWithClient(oauthClientId: string, label: string): Promise<void> {
  const key = newKey()
  sessionStorage.setItem(KEY, key)
  try {
    const { url } = await api.dnsOAuthStart({ oauth_client_id: oauthClientId, label, browser_key: key })
    // Only follow an https provider authorisation URL from the backend.
    // A relative, http or javascript: URL is refused, and the browser key
    // is dropped so it cannot be replayed against a later callback.
    let target: URL
    try {
      target = new URL(url)
    } catch {
      throw new Error('The sign-in URL from the server was not usable. Start again.')
    }
    if (target.protocol !== 'https:') throw new Error('The sign-in URL from the server was not usable. Start again.')
    window.location.assign(target.toString())
  } catch (err) {
    sessionStorage.removeItem(KEY)
    throw err
  }
}

export interface DnsOAuthReturn { error?: string; connection?: DnsConnection }

const MESSAGES: Record<string, string> = {
  expired: 'That sign-in took too long or was already used. Start again.',
  refused: 'The provider did not approve the sign-in.',
  provider: 'The provider could not be reached or answered unexpectedly. Check the client ID, secret and scopes.',
}

async function complete(): Promise<DnsOAuthReturn> {
  const match = /^#(dns_oauth|dns_oauth_error)=([A-Za-z0-9_-]+)$/.exec(window.location.hash)
  if (!match) return {}
  // Take it out of the address bar before anything else can read or reload it.
  window.history.replaceState(null, '', window.location.pathname + window.location.search)
  if (match[1] === 'dns_oauth_error') return { error: MESSAGES[match[2]] ?? 'Sign-in failed.' }
  const key = sessionStorage.getItem(KEY) ?? ''
  sessionStorage.removeItem(KEY)
  if (!key) return { error: 'This tab did not start that sign-in. Start again from here.' }
  try {
    const connection = await api.dnsOAuthFinish({ ticket: match[2], browser_key: key })
    return { connection }
  } catch (err) {
    return { error: err instanceof Error ? err.message : 'Sign-in failed.' }
  }
}

let pending: Promise<DnsOAuthReturn> | null = null

/** Finishes a sign-in the provider sent back, once per page load (React runs effects twice in development). */
export function dnsOAuthReturn(): Promise<DnsOAuthReturn> {
  pending ??= complete()
  return pending
}
