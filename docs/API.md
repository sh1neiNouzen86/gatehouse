# Gatehouse API contract (v1)

Single source of truth shared by `apps/api` (implements it) and `apps/web` (consumes it).
Base URL in dev: `http://127.0.0.1:8787`. The web dev server proxies `/api` to it and adds the auth header.

## Auth
- Every `/api/v1/*` request needs `Authorization: Bearer <token>`, where the token is `GATEHOUSE_API_TOKEN` (env var, must be set; no default) or a session token from signing in below. The sign-in routes themselves need none.
- Sessions start with `ghs_`, last `GATEHOUSE_SESSION_HOURS` (default 12), are stored only as a SHA-256 digest, at most 50 at a time. Saving the password ends every other session; removing a provider or identity ends the sessions it opened.
- Password guesses (sign-in and the current-password check) are limited to 10 per 15 minutes for the whole server; then 429 until the window passes. The API token always works.
- OAuth is the authorization-code flow with PKCE (S256), for GitHub or an OpenID Connect issuer (discovery must name the same issuer; the ID token's `iss`, `aud`, `nonce`, `sub` and `exp` are checked; it is taken straight from the token endpoint over TLS, so its signature is not checked). Only an identity the owner linked while signed in can sign in. The callback sends the browser to `/#oauth=<ticket>`, a single-use ticket valid 120 s that only the tab that started the flow can redeem. The callback address is `GATEHOUSE_PUBLIC_URL` + `/api/v1/auth/oauth/callback`; its query string is cut from the access log. Client secrets are stored encrypted and never returned.

| Method | Path | Body / query | Returns |
|---|---|---|---|
| GET | `/api/v1/auth/state` | no sign-in | `{account:bool, providers:[{id,kind,label}] (only those with a linked identity), redirect_uri}` |
| POST | `/api/v1/auth/login` | no sign-in. `{username, password}`; 401 wrong, 429 too many attempts | `{token, expires_at}` |
| POST | `/api/v1/auth/oauth/{provider_id}/start` | no sign-in for `login`, signed in for `link`. `{browser_key (32-128 of [A-Za-z0-9_-]), purpose:"login"\|"link"}`; 404 unknown, 409 no linked identity, 502 provider unreachable | `{url}` |
| GET | `/api/v1/auth/oauth/callback` | `state, code, error` from the provider | 303 to `/#oauth=<ticket>` or `/#oauth_error=expired\|refused\|provider` |
| POST | `/api/v1/auth/oauth/finish` | `{ticket, browser_key}`; 401 expired or other tab; 403 account not linked | login `{token, expires_at}`, link `{linked}` |
| GET | `/api/v1/auth/me` | | `{via:"api_token"\|"password"\|"oauth", username, providers:[{id,kind,label,issuer,client_id}], identities:[{id,provider_id,display}], redirect_uri}` |
| POST | `/api/v1/auth/account` | `{username, password (12-72 bytes), current_password}`; the current password is required unless signed in with the API token (403 wrong, 429) | `{username}` |
| POST | `/api/v1/auth/logout` | ends the current session (the API token cannot be signed out) | `{signed_out}` |
| POST | `/api/v1/auth/providers` | `{kind:"github"\|"oidc", label, issuer (oidc only: https, or http on localhost), client_id, client_secret}`; at most 10 | 201 `{id,kind,label,issuer,client_id}` |
| DELETE | `/api/v1/auth/providers/{id}` and `/api/v1/auth/identities/{id}` | | `{deleted:true}` |
- `/api/v1/agent/*` uses `Authorization: Bearer <GATEHOUSE_AGENT_TOKEN>` instead.
- `GET /health` and `GET /version` are open. Nothing else is: the interactive docs and the OpenAPI schema are not served (`/docs`, `/redoc`, `/openapi.json` return 404); this file is the contract.
- Errors are `{"error": {"code": "<snake_case>", "message": "<text>"}}` with a 4xx/5xx status.
- Request bodies are bounded; any violation is `422 validation_error` with the message `validation error` and no field detail. Names and node, service and domain ids: 1 to 253 and 1 to 64 characters; `port` 1 to 65535; `protocol` one of `http`, `https`, `tcp`; `source` one of `manual`, `docker`, `process`, `tailscale`, `kubernetes`; service `health` one of `unknown`, `healthy`, `unhealthy`; DNS `label` up to 100 and `credential` 1 to 8192 characters; `approved_by` 1 to 100; `notes` up to 2000; a heartbeat carries at most 2000 services; `tailscale_ip` must be an IP address.
- An unexpected server error is `500 internal_error` with no detail; the log records the exception type and route only.
- IDs are UUID4 strings. Timestamps are ISO-8601 UTC strings. Secrets never appear in any response or log.

## Endpoints

| Method | Path | Body / notes | Response |
|---|---|---|---|
| GET | `/health` | | `{"status":"ok"}` |
| GET | `/version` | | `{"name":"gatehouse","version":"0.1.0"}` |
| GET | `/api/v1/overview` | | `{"nodes":n,"services":n,"private_services":n,"public_services":n,"deployments_active":n,"dns_connections":n,"pending_approval":n}` |
| POST | `/api/v1/nodes` | `{name, os:"linux"\|"windows"\|"other", address, tailscale_ip?, kind:"agent"\|"discovery_only"}` | Node |
| GET | `/api/v1/nodes` | | `[Node]` |
| GET | `/api/v1/nodes/{id}` | | Node |
| DELETE | `/api/v1/nodes/{id}` | archives | `{"archived":true}` |
| POST | `/api/v1/services` | `{name, node_id, port, protocol:"http"\|"https"\|"tcp", source:"manual"\|"docker"\|"process"\|"tailscale"}` | Service (always `exposure:"private"`) |
| GET | `/api/v1/services` | query `?exposure=&health=&node_id=` | `[Service]` |
| GET | `/api/v1/services/{id}` | | Service |
| PATCH | `/api/v1/services/{id}` | any of `{name, health, notes}` | Service |
| DELETE | `/api/v1/services/{id}` | archives | `{"archived":true}` |
| POST | `/api/v1/dns-connections` | `{provider:"cloudflare"\|"porkbun"\|"namecheap"\|"route53"\|"digitalocean", label, credential}` (credential is write-only) | DnsConnection |
| GET | `/api/v1/dns-connections` | | `[DnsConnection]` |
| DELETE | `/api/v1/dns-connections/{id}` | revokes + deletes credential | `{"deleted":true}` |
| GET | `/api/v1/dns-connections/{id}/zones` | lists the provider's zones; only when `GATEHOUSE_LIVE_DNS=1`, otherwise 409 `live_dns_disabled`; 409 `credential_unreadable`; 502 `provider_error` with no detail; at most 1000, sorted by name | `[{id,name}]` |
| POST | `/api/v1/domains` | `{zone, dns_connection_id}` | Domain |
| GET | `/api/v1/domains` | | `[Domain]` |
| DELETE | `/api/v1/domains/{id}` | 409 while a deployment under it is approved, applying, active or failed | `{"deleted":true}` |
| GET | `/api/v1/deployments/{id}/readiness` | changes nothing; with live DNS on it reads zone settings | `{supported, reason, runtime, route, dns, domain_id, zone, items:[{key,title,status:"ok"\|"todo"\|"blocked"\|"info",who:"gatehouse"\|"you",detail,action:null\|{id,label,confirm,value}}]}` |
| GET, PUT | `/api/v1/deployments/{id}/options` | `{host_header, skip_tls_verify, tunnel_id}`; PUT only in DRAFT, VALIDATION_FAILED, READY_FOR_APPROVAL (returns it to DRAFT), ROLLED_BACK or DISABLED, else 409; 422 for a bad host header or tunnel id | the options |
| GET | `/api/v1/domains/{id}/zone-settings` | 409 `live_dns_disabled`; Cloudflare only (422) | `[{id,current,recommended,ok}]` |
| GET | `/api/v1/domains/{id}/tunnels` | same conditions | `[{id,name,status,remote}]` |
| POST | `/api/v1/domains/{id}/zone-settings` | `{confirm_zone, ids?}`; 409 `outside_changes_disabled` unless live DNS and `GATEHOUSE_MANAGE_CLOUDFLARE`; 422 unless `confirm_zone` is the zone; 409 `refused`, 502 `provider_error` | `[{id,current,recommended,ok}]` |
| POST | `/api/v1/domains/{id}/certificate-token` | `{confirm_zone}`; same conditions. Hands the proxy the connection's token; nothing is returned of it | `{where, restart_needed}` |
| POST | `/api/v1/deployments` | `{service_id, domain_id, subdomain, ingress:"tailscale"\|"tunnel"\|"direct", access:"private"\|"public"\|"public_auth"}` | Deployment (state `DRAFT`); 422 for non-private access to a `sensitive` service |
| GET | `/api/v1/deployments` | | `[Deployment]` |
| GET | `/api/v1/deployments/{id}` | | Deployment |
| GET | `/api/v1/deployments/{id}/preview` | read-only dry run, changes nothing | Preview |
| POST | `/api/v1/deployments/{id}/validate` | DRAFT to VALIDATING to READY_FOR_APPROVAL or VALIDATION_FAILED | Deployment |
| POST | `/api/v1/deployments/{id}/approve` | `{approved_by, reviewed?:bool, confirm_hostname?}` only from READY_FOR_APPROVAL; `reviewed:true` required when classification is `unknown` or `sensitive`; a `public` or `public_auth` deployment needs `confirm_hostname` equal to its hostname, else 422 | Deployment (`APPROVED`) |
| POST | `/api/v1/deployments/{id}/cancel` | only from DRAFT, VALIDATION_FAILED, READY_FOR_APPROVAL or APPROVED, else 409. Touches no route or record. State CANCELLED, which is final | Deployment |
| POST | `/api/v1/deployments/{id}/apply` | only from APPROVED: APPLYING, VERIFYING, ACTIVE (or APPLY_FAILED / VERIFICATION_FAILED). Publishes what the case needs (`docs/architecture/PUBLISHING.md`): a route as cluster objects or a Traefik file, a tunnel hostname, and with `GATEHOUSE_LIVE_DNS=1` the DNS record. A failure removes what was published | Deployment |
| POST | `/api/v1/deployments/{id}/rollback` | only from ACTIVE, APPLY_FAILED or VERIFICATION_FAILED. Restores the previous file revision; a route that has only its first revision has nothing to restore, so it is removed, and a public cluster route is always removed. A DNS record this deployment wrote is deleted when its route is removed (a note in `errors` says so if it could not be). State ROLLED_BACK. Any other state is 409; 502 if the route could not be taken down, state unchanged | Deployment |
| POST | `/api/v1/deployments/{id}/disable` | only from ACTIVE, APPLY_FAILED or VERIFICATION_FAILED, else 409. Removes that route and the DNS record it wrote, state DISABLED; 502 if the route could not be taken down | Deployment |
| POST | `/api/v1/emergency/disable-public` | disables every public route | `{"disabled":n}`, plus `"failed":m` if any route could not be removed |
| GET | `/api/v1/public-auth` | whether a sign-in for `public_auth` routes is stored | `{configured,username}` |
| PUT | `/api/v1/public-auth` | `{username, password}`: username `[A-Za-z0-9._-]` up to 64, password 12 to 72 bytes. Only a bcrypt hash is stored; in the cluster it is written to Gatehouse's own sign-in Secret; 502 `cluster_write_failed` | `{configured,username}` |
| GET | `/api/v1/audit` | query `?limit=100` (1 to 1000, else 422) newest first | `[AuditEvent]` |
| POST | `/api/v1/nodes/sync-tailscale` | read-only: imports tailnet devices as `discovery_only` nodes, updates `os`, `tailscale_ip`, `status` of existing ones | `{"created":n,"updated":n}` |
| POST | `/api/v1/dns-connections/{id}/validate` | contacts the provider only when `GATEHOUSE_LIVE_DNS=1`, otherwise 409 `live_dns_disabled` | DnsConnection |
| GET | `/api/v1/ingress/tunnel` | read-only inspection of the cloudflared config named by `GATEHOUSE_CLOUDFLARED_CONFIG` | `{status:"VERIFIED"\|"BLOCKED"\|"FAILED"\|"UNAVAILABLE", reason, tunnel, rules:[{hostname,service}]}` |
| POST | `/api/v1/agent/heartbeat` | agent token. `{node_name, tailscale_ip?, services:[{name,port,protocol,source}]}`; upserts private services, sets node online. `tailscale_ip` is taken only if it is in `100.64.0.0/10` and the node has none | `{"accepted":n}` |

## Objects
- **Node**: `{id, name, os, address, tailscale_ip, kind, status:"unknown"|"online"|"offline", last_heartbeat, created_at}`
- **Service**: `{id, name, node_id, node_name, address, port, protocol, source, classification:"safe"|"sensitive"|"unknown", classification_reason, health:"unknown"|"healthy"|"unhealthy", exposure:"private"|"public", notes, created_at}`
- **DnsConnection**: `{id, provider, label, credential_hint:"****abcd", status:"unvalidated"|"valid"|"invalid", created_at}`
- **Domain**: `{id, zone, dns_connection_id, provider, created_at}`
- **Deployment**: `{id, service_id, service_name, hostname, ingress, access, state, errors:[string], revision, created_at, updated_at}`
  - states: `DRAFT VALIDATING READY_FOR_APPROVAL APPROVED APPLYING VERIFYING ACTIVE`, failures `VALIDATION_FAILED APPLY_FAILED VERIFICATION_FAILED ROLLED_BACK DISABLED`
  - A background worker never moves a deployment to APPROVED. Only `POST .../approve` does.
  - `CANCELLED` is final.
- **Preview**: `{service, backend, hostname, dns_provider, dns_changes:[{action,type,name,content}], ingress, tls, access, status, traefik_yaml, conflicts:[{kind,hostname,route_ids,detail}], checks:[{name,ok,detail}]}`
- **AuditEvent**: `{id, at, actor, action, target_type, target_id, detail}` where `detail` is a redacted JSON **object** (for example `{"hostname":"a.example.com"}`), never a string

## Internal interfaces (so packages and API can be built in parallel)
Python import roots are listed in `pyproject.toml` (`pythonpath`). Shared types: `gatehouse_shared.models` (`RouteSpec`, `DNSRecord`, `Zone`, `OWNER_MARKER`, `ROUTE_PREFIX`) and `gatehouse_shared.classify.classify(name, port, protocol) -> (classification, reason)`.

`gatehouse_proxy.traefik` (packages/proxy-engine):
- `build_dynamic_config(routes: list[RouteSpec]) -> dict` Traefik dynamic config with `http`, `tcp` and `tls` sections as needed, never an empty one. Names start with `gh-`. `RouteSpec` is filled by `app/plan.py`.
- `render_yaml(config: dict) -> str` with a first-line header comment containing `managed-by=gatehouse`.
- `detect_conflicts(routes: list[RouteSpec]) -> list[Conflict]` (`Conflict` dataclass: `kind` in `duplicate_hostname|unsafe_backend`, `hostname`, `route_ids`, `detail`).
- `validate_config(config: dict) -> list[str]` list of error strings, empty when valid.
- `write_atomic(path: str, text: str) -> None` temp file + rename in the same directory.
- `RevisionStore(directory)`: `.save(text) -> str` (sha256 prefix id), `.list() -> list[str]` oldest first, `.get(rev_id) -> str`, `.previous(rev_id) -> str | None`.

`gatehouse_dns` (packages/dns-providers):
- `base.DNSProvider` abstract async class: `validate_credentials() -> bool`, `list_zones() -> list[Zone]`, `list_records(zone_id) -> list[DNSRecord]`, `create_record(zone_id, record) -> DNSRecord`, `update_record(zone_id, record_id, record) -> DNSRecord`, `delete_record(zone_id, record_id) -> None`, `verify_record(zone_id, record) -> bool`.
- `registry.get_provider(name: str, credential: str, *, transport=None) -> DNSProvider` (`transport` is an `httpx.AsyncBaseTransport` so tests and dry runs never touch the network).
- Providers never log or return credentials. Records created by Gatehouse carry `OWNER_MARKER` in the comment (or in a TXT companion where the provider has no comments), and only owned records may be updated or deleted.

## Settings (environment)
`GATEHOUSE_API_TOKEN` (required), `GATEHOUSE_PUBLIC_URL` (the address people open Gatehouse at; OAuth callbacks go there), `GATEHOUSE_SESSION_HOURS` (default 12), `GATEHOUSE_AGENT_TOKEN`, `GATEHOUSE_SECRET_KEY`, `GATEHOUSE_DATA_DIR`, `GATEHOUSE_DATABASE_URL`, `GATEHOUSE_TRAEFIK_DYNAMIC_DIR`, `GATEHOUSE_TRAEFIK_ACCESS_LOG` (Traefik JSON access log path; empty disables traffic ingestion), `GATEHOUSE_LIVE_DNS` (default 0), `GATEHOUSE_PROXY_ADDRESS` (what DNS records point at, the proxy host's Tailscale IP for private routes), `GATEHOUSE_PUBLIC_ENTRYPOINT` and `GATEHOUSE_PUBLIC_CERT_RESOLVER` (an existing internet-facing Traefik entrypoint and certificate resolver in the cluster; empty entrypoint turns the Kubernetes publisher off), `GATEHOUSE_PUBLIC_ADDRESS` (address for direct public records, empty detects it), `GATEHOUSE_TUNNEL_TARGET` (CNAME target for tunnel hostnames), `GATEHOUSE_BASIC_AUTH_SECRET`, `GATEHOUSE_WEB_DIR` (built web app; when set the API serves the UI itself), `GATEHOUSE_HEALTH_INTERVAL` (seconds between service health and node-heartbeat checks, 0 turns them off), `GATEHOUSE_CLOUDFLARED_CONFIG` (path to a cloudflared `config.yml`, read-only).

## Monitoring (self-built, Prometheus-compatible)

Data: `probe_samples` (one row per health probe), `spans` (trace spans), `traffic_buckets` (real requests per service per minute, from Traefik's JSON access log). All three are pruned after `GATEHOUSE_RETENTION_HOURS`. Models are in `apps/api/app/models.py`; `apps/api/app/spans.py` has `new_id()` and `record_span(...)`.

| Method | Path | Notes | Response |
|---|---|---|---|
| GET | `/api/v1/monitor/services` | query `?window=15m\|1h\|6h\|24h` (default `1h`); one row per non-archived service | `[ServiceHealth]` |
| GET | `/api/v1/monitor/services/{id}/series` | same `window` | Series |
| GET | `/api/v1/monitor/traces` | query `?service_id=&kind=probe\|request&limit=50` (max 200), newest first | `[TraceSummary]` |
| GET | `/api/v1/monitor/traces/{trace_id}` | all spans of the trace | Trace |
| GET | `/api/v1/monitor/config` | `{"grafana_url":"" or url,"metrics_path":"/metrics","retention_hours":n}` | object |
| GET | `/metrics` | Prometheus text format 0.0.4. Auth: `Authorization: Bearer <GATEHOUSE_METRICS_TOKEN>` if that is set, otherwise the API token. Not under `/api/v1`. | text |

- **ServiceHealth**: `{service_id, name, node_name, exposure, health, uptime_pct, last_latency_ms, p95_latency_ms, last_checked, probes, requests, error_rate_pct}`. `uptime_pct` and the latencies come from probe samples in the window (null when there are none). `requests` and `error_rate_pct` come from traffic buckets (null when there is no traffic data).
- **Series**: `{service_id, window, points:[{at, up, status_code, total_ms, connect_ms, tls_ms, ttfb_ms}], traffic:[{minute, requests, errors, avg_ms}]}`, oldest first.
- **TraceSummary**: `{trace_id, root_name, service_id, kind, started_at, duration_ms, status, span_count}`.
- **Trace**: `{trace_id, spans:[{span_id, parent_id, name, kind, service_id, started_at, duration_ms, status, attrs}]}`; `attrs` is an object and never holds secrets.
- **Probe traces**: each health probe writes one trace: a root span `probe <service name>` (kind `probe`) with child spans `connect`, `tls` (only for https) and `ttfb` (kind `phase`), `attrs` holding `url`, `status_code`, `error`.
- **Request traces**: the API records a root span (kind `request`, name `<METHOD> <route template>`) only for responses with status 500 and above, or slower than 500 ms. Request counters for `/metrics` are kept in memory for all requests.

Prometheus metric names (labels in braces):
`gatehouse_service_up{service,node,exposure}` 1 or 0 (last probe);
`gatehouse_service_probe_seconds{service,phase}` last probe, phase is `total|connect|tls|ttfb`;
`gatehouse_service_requests_1h{service}` and `gatehouse_service_errors_1h{service}` (traffic buckets, last hour);
`gatehouse_deployments{state}`, `gatehouse_nodes{status}`;
`gatehouse_api_requests_total{method,route,status}` counter and `gatehouse_api_request_seconds_sum` / `_count{method,route}` (since process start).

Every Prometheus label value must be escaped (`\`, `"`, newline).
