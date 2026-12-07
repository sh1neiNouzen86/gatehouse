import { useCallback, useEffect, useState } from 'react'

export class ApiError extends Error {
  code: string
  status: number
  constructor(code: string, message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.status = status
  }
}

export type NodeStatus = 'unknown' | 'online' | 'offline'
export type Health = 'unknown' | 'healthy' | 'unhealthy'
export type Classification = 'safe' | 'sensitive' | 'unknown'
export type Exposure = 'private' | 'public'
export type Access = 'private' | 'public' | 'public_auth'
export type Ingress = 'tailscale' | 'tunnel' | 'direct'

export interface Overview { nodes: number; services: number; private_services: number; public_services: number; deployments_active: number; dns_connections: number; pending_approval: number }
export interface Node { id: string; name: string; os: 'linux' | 'windows' | 'other'; address: string; tailscale_ip?: string | null; kind: 'agent' | 'discovery_only'; status: NodeStatus; last_heartbeat?: string | null; created_at: string }
export interface Service { id: string; name: string; node_id: string; node_name?: string | null; address?: string | null; port: number; protocol: 'http' | 'https' | 'tcp'; source: 'manual' | 'docker' | 'process' | 'tailscale' | 'kubernetes'; classification: Classification; classification_reason?: string | null; health: Health; exposure: Exposure; notes?: string | null; created_at: string }
export interface DnsConnection { id: string; provider: string; label: string; credential_hint: string; status: 'unvalidated' | 'valid' | 'invalid'; created_at: string }
export interface Domain { id: string; zone: string; dns_connection_id: string; provider?: string | null; created_at: string }
export interface DomainSwitchMove { from: string; to: string; service: string; error?: string }
export interface DomainSwitchResult { from: string; to: string; moved: DomainSwitchMove[]; failed: DomainSwitchMove[] }
export interface ProviderZone { id: string; name: string }
export interface Deployment { id: string; service_id: string; service_name?: string | null; hostname?: string | null; ingress: Ingress; access: Access; state: string; errors: string[]; revision?: string | null; created_at: string; updated_at: string }
export interface DnsChange { action: string; type: string; name: string; content: string }
export interface Conflict { kind: string; hostname: string; route_ids: string[]; detail: string }
export interface Check { name: string; ok: boolean; detail: string }
export interface DeploymentOptions { host_header: string; skip_tls_verify: boolean; tunnel_id: string }
export interface ReadinessAction { id: 'set_host_header' | 'skip_tls_verify' | 'store_cert_token' | 'apply_zone_settings'; label: string; confirm: 'zone' | null; value: string }
export interface ReadinessItem { key: string; title: string; status: 'ok' | 'todo' | 'blocked' | 'info'; who: 'gatehouse' | 'you'; detail: string; action: ReadinessAction | null }
export interface ReadinessReport { supported: boolean; reason: string; runtime: string; route: string; dns: string; domain_id: string | null; zone: string | null; items: ReadinessItem[] }
export interface Tunnel { id: string; name: string; status: string; remote: boolean }
export interface Preview { service?: unknown; backend?: string | null; hostname: string; dns_provider?: string | null; dns_changes: DnsChange[]; ingress: Ingress; tls?: boolean | null; access: Access; status?: string | null; traefik_yaml: string; conflicts: Conflict[]; checks: Check[] }
export interface AuditEvent { id: string; at: string; actor: string; action: string; target_type: string; target_id?: string | null; detail?: Record<string, unknown> | string | null }
export interface AuditQuery { limit?: number; offset?: number; actor?: string; event_type?: string; service_id?: string; deployment_id?: string }
export interface Version { name: string; version: string }
export type ProviderKind = 'github' | 'oidc'
export interface AuthProvider { id: string; kind: ProviderKind; label: string }
export interface AuthState { account: boolean; providers: AuthProvider[]; redirect_uri: string }
export interface ProviderDetail extends AuthProvider { issuer: string; client_id: string }
export interface Identity { id: string; provider_id: string; display: string }
export interface Me { via: 'api_token' | 'password' | 'oauth'; username: string | null; providers: ProviderDetail[]; identities: Identity[]; redirect_uri: string }
export interface Session { token: string; expires_at: string }
export interface OAuthResult { token?: string; linked?: string }

// Where Gatehouse is mounted (e.g. '/' on its own domain, '/gatehouse/' behind a path prefix). The server writes
// a <base href> into index.html from the proxy's X-Forwarded-Prefix, so one build works at any prefix.
export function basePath(): string {
  if (typeof document === 'undefined') return '/'
  const path = new URL(document.baseURI).pathname
  return path.endsWith('/') ? path : path + '/'
}
export type DnsOAuthProvider = 'cloudflare' | 'digitalocean'
// OAuth sign-in profiles live on the server only; the browser never stores client secrets.
export interface DnsOAuthStartBody { oauth_client_id: string; label: string; browser_key: string }
export interface DnsOAuthStartResponse { url: string }
export interface DnsOAuthFinishBody { ticket: string; browser_key: string }
export interface DnsOAuthClient { id: string; provider: DnsOAuthProvider; label: string; client_id_hint: string; has_secret: boolean; scopes: string[]; created_at: string }
export interface DnsOAuthClientCreate { provider: DnsOAuthProvider; label: string; client_id?: string; client_secret?: string; scopes: string[] }

const TOKEN_KEY = 'gatehouse.token'
export const UNAUTHORIZED_EVENT = 'gatehouse:unauthorized'

// The API token is typed in on the sign-in screen and kept for this browser tab only (sessionStorage).
// In development the Vite proxy adds the token itself, so this never triggers there.
export function getToken(): string {
  try { return sessionStorage.getItem(TOKEN_KEY) ?? '' } catch { return '' }
}

export function setToken(token: string): void {
  try {
    if (token) sessionStorage.setItem(TOKEN_KEY, token)
    else sessionStorage.removeItem(TOKEN_KEY)
  } catch { /* storage unavailable: the token then lives only until the next reload */ }
}

export function signOut(): void {
  setToken('')
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
}

export async function req<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response
  const token = getToken()
  try {
    res = await fetch(basePath() + path.slice(1), {
      ...init,
      headers: { ...(init?.body ? { 'Content-Type': 'application/json' } : {}), ...(token ? { Authorization: 'Bearer ' + token } : {}), ...(init?.headers ?? {}) },
    })
  } catch {
    throw new ApiError('network', 'Network error: could not reach the API', 0)
  }
  let data: unknown = null
  const text = await res.text()
  if (text) { try { data = JSON.parse(text) } catch { data = text } }
  if (!res.ok) {
    if (res.status === 401 && typeof window !== 'undefined') window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
    const err = data as { error?: { code?: string; message?: string } } | null
    throw new ApiError(err?.error?.code ?? 'error', err?.error?.message ?? ('Request failed: ' + res.status), res.status)
  }
  return data as T
}

export const api = {
  getHealth: () => req<{ status: string }>('/health'),
  getVersion: () => req<Version>('/version'),
  getOverview: () => req<Overview>('/api/v1/overview'),
  listNodes: () => req<Node[]>('/api/v1/nodes'),
  createNode: (body: { name: string; os: string; address: string; tailscale_ip?: string; kind: string }) => req<Node>('/api/v1/nodes', { method: 'POST', body: JSON.stringify(body) }),
  deleteNode: (id: string) => req<{ archived: boolean }>('/api/v1/nodes/' + id, { method: 'DELETE' }),
  listServices: (q?: { exposure?: string; health?: string; node_id?: string }) => {
    const p = new URLSearchParams()
    if (q?.exposure) p.set('exposure', q.exposure)
    if (q?.health) p.set('health', q.health)
    if (q?.node_id) p.set('node_id', q.node_id)
    const s = p.toString()
    return req<Service[]>('/api/v1/services' + (s ? '?' + s : ''))
  },
  getService: (id: string) => req<Service>('/api/v1/services/' + id),
  createService: (body: { name: string; node_id: string; port: number; protocol: string; source: string }) => req<Service>('/api/v1/services', { method: 'POST', body: JSON.stringify(body) }),
  updateService: (id: string, body: { name?: string; health?: string; notes?: string }) => req<Service>('/api/v1/services/' + id, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteService: (id: string) => req<{ archived: boolean }>('/api/v1/services/' + id, { method: 'DELETE' }),
  listDnsConnections: () => req<DnsConnection[]>('/api/v1/dns-connections'),
  createDnsConnection: (body: { provider: string; label: string; credential: string }) => req<DnsConnection>('/api/v1/dns-connections', { method: 'POST', body: JSON.stringify(body) }),
  deleteDnsConnection: (id: string) => req<{ deleted: boolean }>('/api/v1/dns-connections/' + id, { method: 'DELETE' }),
  validateDnsConnection: (id: string, readOnly = false) => req<DnsConnection>('/api/v1/dns-connections/' + id + '/validate' + (readOnly ? '?read_only=true' : ''), { method: 'POST' }),
  listProviderZones: (id: string, readOnly = false) => req<ProviderZone[]>('/api/v1/dns-connections/' + id + '/zones' + (readOnly ? '?read_only=true' : '')),
  listDomains: () => req<Domain[]>('/api/v1/domains'),
  createDomain: (body: { zone: string; dns_connection_id: string }) => req<Domain>('/api/v1/domains', { method: 'POST', body: JSON.stringify(body) }),
  domainRoutes: (id: string) => req<Deployment[]>('/api/v1/domains/' + id + '/routes'),
  switchDomain: (id: string, body: { to_domain_id: string; approved_by: string; confirm_zone: string }) => req<DomainSwitchResult>('/api/v1/domains/' + id + '/switch', { method: 'POST', body: JSON.stringify(body) }),
  listDeployments: () => req<Deployment[]>('/api/v1/deployments'),
  getDeployment: (id: string) => req<Deployment>('/api/v1/deployments/' + id),
  createDeployment: (body: { service_id: string; domain_id: string; subdomain: string; ingress: string; access: string }) => req<Deployment>('/api/v1/deployments', { method: 'POST', body: JSON.stringify(body) }),
  getPreview: (id: string) => req<Preview>('/api/v1/deployments/' + id + '/preview'),
  validateDeployment: (id: string) => req<Deployment>('/api/v1/deployments/' + id + '/validate', { method: 'POST' }),
  approveDeployment: (id: string, body: { approved_by: string; reviewed?: boolean; confirm_hostname?: string }) => req<Deployment>('/api/v1/deployments/' + id + '/approve', { method: 'POST', body: JSON.stringify(body) }),
  applyDeployment: (id: string) => req<Deployment>('/api/v1/deployments/' + id + '/apply', { method: 'POST' }),
  rollbackDeployment: (id: string) => req<Deployment>('/api/v1/deployments/' + id + '/rollback', { method: 'POST' }),
  disableDeployment: (id: string) => req<Deployment>('/api/v1/deployments/' + id + '/disable', { method: 'POST' }),
  cancelDeployment: (id: string) => req<Deployment>('/api/v1/deployments/' + id + '/cancel', { method: 'POST' }),
  getReadiness: (id: string) => req<ReadinessReport>('/api/v1/deployments/' + id + '/readiness'),
  getOptions: (id: string) => req<DeploymentOptions>('/api/v1/deployments/' + id + '/options'),
  putOptions: (id: string, body: DeploymentOptions) => req<DeploymentOptions>('/api/v1/deployments/' + id + '/options', { method: 'PUT', body: JSON.stringify(body) }),
  listTunnels: (domainId: string) => req<Tunnel[]>('/api/v1/domains/' + domainId + '/tunnels'),
  applyZoneSettings: (domainId: string, confirmZone: string) => req<unknown>('/api/v1/domains/' + domainId + '/zone-settings', { method: 'POST', body: JSON.stringify({ confirm_zone: confirmZone }) }),
  storeCertificateToken: (domainId: string, confirmZone: string) => req<{ where: string; restart_needed: boolean }>('/api/v1/domains/' + domainId + '/certificate-token', { method: 'POST', body: JSON.stringify({ confirm_zone: confirmZone }) }),
  emergencyDisablePublic: () => req<{ disabled: number }>('/api/v1/emergency/disable-public', { method: 'POST' }),
  listAudit: (q?: AuditQuery | number) => {
    const query = typeof q === 'number' ? { limit: q } : q
    const p = new URLSearchParams()
    if (query?.limit != null) p.set('limit', String(query.limit))
    if (query?.offset != null) p.set('offset', String(query.offset))
    if (query?.actor) p.set('actor', query.actor)
    if (query?.event_type) p.set('event_type', query.event_type)
    if (query?.service_id) p.set('service_id', query.service_id)
    if (query?.deployment_id) p.set('deployment_id', query.deployment_id)
    const s = p.toString()
    return req<AuditEvent[]>('/api/v1/audit' + (s ? '?' + s : ''))
  },
  authState: () => req<AuthState>('/api/v1/auth/state'),
  login: (body: { username: string; password: string }) => req<Session>('/api/v1/auth/login', { method: 'POST', body: JSON.stringify(body) }),
  logout: () => req<{ signed_out: boolean }>('/api/v1/auth/logout', { method: 'POST' }),
  me: () => req<Me>('/api/v1/auth/me'),
  saveAccount: (body: { username: string; password: string; current_password: string }) => req<{ username: string }>('/api/v1/auth/account', { method: 'POST', body: JSON.stringify(body) }),
  addProvider: (body: { kind: ProviderKind; label: string; issuer: string; client_id: string; client_secret: string }) => req<ProviderDetail>('/api/v1/auth/providers', { method: 'POST', body: JSON.stringify(body) }),
  deleteProvider: (id: string) => req<{ deleted: boolean }>('/api/v1/auth/providers/' + id, { method: 'DELETE' }),
  deleteIdentity: (id: string) => req<{ deleted: boolean }>('/api/v1/auth/identities/' + id, { method: 'DELETE' }),
  oauthStart: (providerId: string, body: { browser_key: string; purpose: 'login' | 'link' }) => req<{ url: string }>('/api/v1/auth/oauth/' + providerId + '/start', { method: 'POST', body: JSON.stringify(body) }),
  oauthFinish: (body: { ticket: string; browser_key: string }) => req<OAuthResult>('/api/v1/auth/oauth/finish', { method: 'POST', body: JSON.stringify(body) }),
  listDnsOAuthClients: () => req<DnsOAuthClient[]>('/api/v1/dns-connections/oauth/clients'),
  createDnsOAuthClient: (body: DnsOAuthClientCreate) => req<DnsOAuthClient>('/api/v1/dns-connections/oauth/clients', { method: 'POST', body: JSON.stringify(body) }),
  deleteDnsOAuthClient: (id: string) => req<{ deleted: boolean }>('/api/v1/dns-connections/oauth/clients/' + id, { method: 'DELETE' }),
  dnsOAuthStart: (body: DnsOAuthStartBody) => req<DnsOAuthStartResponse>('/api/v1/dns-connections/oauth/start', { method: 'POST', body: JSON.stringify(body) }),
  dnsOAuthFinish: (body: DnsOAuthFinishBody) => req<DnsConnection>('/api/v1/dns-connections/oauth/finish', { method: 'POST', body: JSON.stringify(body) }),
}

export function useApi<T>(fn: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [loading, setLoading] = useState(true)
  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try { setData(await fn()) } catch (e) { setError(e instanceof ApiError ? e : new ApiError('error', String(e), 0)) } finally { setLoading(false) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  useEffect(() => { let live = true; setLoading(true); fn().then((d) => { if (live) setData(d) }).catch((e) => { if (live) setError(e instanceof ApiError ? e : new ApiError('error', String(e), 0)) }).finally(() => { if (live) setLoading(false) }); return () => { live = false } }, deps)
  return { data, error, loading, reload: load }
}

/** Audit detail arrives as a JSON object (already redacted by the API); show it as `key: value` pairs. */
export function formatDetail(detail: AuditEvent['detail']): string {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  return Object.entries(detail).map(([key, value]) => key + ': ' + (typeof value === 'string' ? value : JSON.stringify(value))).join(', ')
}
