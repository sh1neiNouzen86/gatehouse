# Threat model

Written from the code and from checks run during the build, last revised 2026-12-02. Status words mean exactly this: **verified** = run against a dev instance, a mock, or the production pod, with the level stated; **config only** = read, never run; **not verified** = no evidence. A mock never counts as a live result. The production pod on the production host runs the image built before the fixes listed under "Found and fixed"; those fixes are in the working tree and are not live until it is rebuilt.

## What is protected

- Control of which services are reachable, and from where (private = Tailscale only, public = internet).
- DNS provider credentials.
- The API, agent and metrics tokens, and the Fernet key that encrypts DNS credentials.
- The existing Cloudflare tunnel (`existing-tunnel`), which Gatehouse never modifies.

## Trust boundaries and controls

| Boundary | Threat | Control (file) | Status |
|---|---|---|---|
| Browser or script to API | Unauthenticated control | Bearer token on every `/api/v1` route except the agent heartbeat (its own token); `/health` and `/version` are open; `/metrics` has its own token. Comparison is constant-time on bytes (`app/security.py`). `/docs`, `/redoc` and `/openapi.json` are not served (`app/main.py`) | Verified on a dev instance: of 39 operations in the schema, 37 return 401 with no token, a wrong token and an empty bearer; the other two are `/health` and `/version`. The three doc routes return 404. Token attempts are not rate limited |
| Agents to API | Forged heartbeats or inventory | Separate agent token, rejected when unset; request bodies are bounded (`app/schemas.py`) | Verified on a dev instance: the API token on the heartbeat route and the agent token on an API route both return 401; 11 malformed payloads returned 422 and a real Linux agent heartbeat was accepted |
| Request to Traefik rule | Router-rule injection through a hostname such as `` a`) || Host(`victim `` | The hostname is checked in the schema, in the deploy checks and in the generator, which also validates the route id, the access value and the backend URL (`gatehouse_proxy/traefik.py`) | Verified (integration, local): a backtick injection, a trailing newline, a dotted route id, an unknown access value and `tcp://`, credential, path and portless backends are each refused by the generator |
| Unsafe backend | A route whose backend is cloud metadata or a sensitive port | `detect_conflicts` flags link-local, unspecified and multicast hosts (including decimal and hex shorthand) and sensitive ports; it runs before approval and again inside apply. The generator itself does not check this | Verified (integration, local) |
| Publishing by accident | A service becomes public without intent | New services are private; deployments follow `ALLOWED_TRANSITIONS`, and rollback and disable now enforce it (409); apply only after approve; sensitive services cannot deploy; the UI requires the hostname typed for a public approval (`apps/web/src/pages/Publish.tsx`) | State machine verified (integration, local). The UI gate was clicked through live on the production host: Approve is disabled when empty, disabled with wrong text, enabled with the exact hostname once the checks pass; it was never clicked. **The gate is UI only: the approve endpoint takes no hostname, so a direct API call skips it** |
| API to DNS provider | Overwriting or deleting records Gatehouse did not create | Ownership marker in the Cloudflare, Porkbun, DigitalOcean and Route 53 adapters (`docs/providers/`) | Mock and inline checks only; no live call. **Namecheap writes are disabled** |
| DNS changes | Unintended real DNS writes | The only adapter call in the API is credential validation, and it needs `GATEHOUSE_LIVE_DNS=1`; otherwise it answers 409 without network traffic. Apply writes Traefik files only | Verified live on the production host (409 `live_dns_disabled`) and by searching for callers: no endpoint creates, updates or deletes a DNS record |
| Credentials at rest | Theft from the database | Fernet encryption; the key is `GATEHOUSE_SECRET_KEY` or `<data>/secret.key`, created owner-only from the first byte (`app/config.py`) | The database alone is useless, but the key sits in the same data directory by default, so a copy of the directory is not protected. Responses carry only the last four characters |
| Logs, responses, config | Secrets in output | Redacting filter on the root and uvicorn loggers; `httpx` and `httpcore` pinned to WARNING; unhandled errors log the exception type and route only (`app/security.py`, `app/main.py`) | Verified live (scoped, acceptance 15): a canary placeholder credential and the API token were searched for in pod logs, 13 API responses, generated Traefik files and revisions, and the raw SQLite file: no hits, and a control search proved the detector works. See the logging finding below |
| Health prober | SSRF to internal or metadata addresses | Resolves once, then connects to the validated IP; only loopback, Tailscale and `GATEHOUSE_PROBE_ALLOW` ranges; link-local always refused, including IPv4-mapped IPv6, `fe80::` and decimal shorthand (`app/workers/probe_timing.py`) | Verified (integration, local): all forms refused without a request. The prober does not verify TLS certificates, and it sends no credentials |
| Static files | Path traversal or symlink escape to read files | The SPA fallback never reads a path; assets go through Starlette `StaticFiles` (`app/web_static.py`) | Verified on a dev instance: encoded `..`, and symlinks to a file outside the web directory and to `/etc/hostname`, all return 404 |
| Kubernetes discovery | Reading or changing cluster state | One GET of `/api/v1/services` with the pod's service account, paginated; never reads secrets, never writes; the token is not logged (`gatehouse_discovery/kubernetes.py`). The sync archives a missing service only from a complete list | Verified live: in namespace `edge` the account cannot get secrets or patch services and can list services (`kubectl auth can-i`). Pagination and the truncated-list guard verified with a mock |
| Existing tunnel | Gatehouse writes to or competes with the tunnel | No code path writes to it: `inspect_tunnel` opens a local YAML file read-only and calls no API; the service account has no write rights in `edge` | Baseline compared at the end of this work: unchanged. Inspection itself is **BLOCKED** (see below) |
| `/metrics` | Information leak, label injection | Separate optional token, otherwise the API token; label values are escaped (`app/metrics.py`) | Verified on a dev instance: 401 with no token, a wrong token, or the API token when a metrics token is set; 200 with the right one |
| Compose host ports | Traefik reachable from the network | Ports bind to `GATEHOUSE_TRAEFIK_BIND`, default `127.0.0.1` | Config only; Docker was never run |
| Web container | Anyone reaching it gets the API | nginx adds the API token to `/api`; it listens on `127.0.0.1:8080` and must never be a public route | Config only |

## Found and fixed during the build (working tree, not yet running in production)

| Finding | Effect before the fix | Fix |
|---|---|---|
| A non-ASCII `Authorization` value raised in the token compare (`app/security.py`, `app/api/metrics_route.py`) | HTTP 500 instead of 401 on every route. Each 500 also writes a trace row, so an anonymous client could cause database writes | Compare as bytes |
| `httpx` logs request URLs at INFO and Namecheap puts `ApiKey` in the query string; the redaction filter sits on the root logger and never sees records from child loggers | With root logging at INFO (the Windows service installer sets exactly that) the key appeared verbatim in the log. Reproduced with a mock transport | `httpx` and `httpcore` pinned to WARNING. Only reachable with `GATEHOUSE_LIVE_DNS=1` and a Namecheap connection |
| Cloudflare, DigitalOcean and Route 53 read only the first page of zones and records | A larger account silently lost zones and records; DigitalOcean ownership checks could not find records past the first 20 | All pages followed, with an error after 100 pages |
| Kubernetes sync ignored `metadata.continue` and archived every service it did not see | On a cluster with more than 1000 service ports, services were hidden on every sync | Follows the continue token; archives only from a complete list |
| `GET /audit?limit=-1` | SQLite treats a negative limit as no limit | `limit` is 1 to 1000 |
| Rollback of a first revision returned 409; of a second revision returned 500; rollback and disable ignored the state table | A live route could not be rolled back; invalid transitions were accepted | First-revision rollback removes the file, two-revision rollback restores revision 1, invalid transitions return 409 |
| Request bodies had no bounds; an unknown access value meant "no middleware" (public) | Oversized or malformed input accepted; a bad value would have produced a public route | Bounds on every body; the generator fails closed |
| Label regexes used `match`, so a trailing newline validated; decimal and hex IPv4 shorthand passed the unsafe-host check; IPv4-mapped IPv6 passed the prober's link-local check | Validation bypasses | `fullmatch`, `inet_aton`, address unwrapping |
| `secret.key` was written, then `chmod`ed | A window in which it was world-readable | Created with mode 0600 |
| `/docs`, `/redoc`, `/openapi.json` were served | The API shape was visible without a token | Not served |

## Known gaps

- **The existing tunnel cannot be inspected: BLOCKED.** It runs as the Windows service `cloudflared tunnel run --token-file ...`, which from that invocation appears to be a remotely managed tunnel whose rules live in Cloudflare, not in a local `config.yml`. Gatehouse's inspector reads a local file, so it reports "cloudflared config not available". Reading the rules would need a read-only Cloudflare API call with a token the owner has not provided. What was shown instead: no Gatehouse code path writes to the tunnel; its service account cannot write in `edge`; and the `edge` Service and Endpoints resource versions, the token file's size and date, the two `cloudflared` process ids and the service's state are the same as before this work.
- Gatehouse never compares a hostname against the tunnel's rules: `hostname_conflicts` exists in `gatehouse_ingress` and nothing calls it. The certificate probe in `gatehouse_certs` is likewise not called by anything, so no certificate is ever checked.
- **Certificates for private hostnames**: the shipped Traefik config uses the ACME HTTP-01 challenge, which cannot validate a hostname that points at a Tailscale address. Open decision, `docs/DECISIONS.md` item 8.
- A `private` route is a source-address allow-list of `100.64.0.0/10` at Traefik. It is not a network boundary if something in front rewrites the source address.
- Namecheap writes are disabled; no adapter has ever talked to a real provider; Route 53 signing matched one published AWS example and has never signed a real request.
- No endpoint writes DNS or lists a provider's zones, so acceptance items 5 and 7 are not implemented.
- The typed-hostname gate is UI only. A deployment in `READY_FOR_APPROVAL` can never be cancelled, only approved or re-validated.
- Agents report every listener as `tcp`, and the generator refuses `tcp` backends, so no agent-discovered service can be published today. A heartbeat marks a matching service healthy until the next probe. The agent token can create nodes and up to 2000 services per heartbeat.
- The health pass is serial with a 5 second timeout per service and a cap of 200 services, so many unreachable services can stretch a pass beyond its interval.
- Agents talk to the API over plain HTTP by default (`http://127.0.0.1:8787`); across machines they should use the tailnet or HTTPS.
- The Windows service runs as LocalSystem and was never run on Windows. Docker Compose, the Prometheus/Grafana profile and the systemd unit were never started.
- Sensitive classification keys on the process name, so an `ssh -L` forward looks sensitive.
