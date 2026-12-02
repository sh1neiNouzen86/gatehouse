# Gatehouse (working name)

Self-hosted reverse proxy and domain orchestrator. Discover services on your machines, pick a domain, choose private (Tailscale) or public, review the generated config, approve it, apply it, and watch it.

Status: early build. What was and was not verified on the development machine is in `docs/operations/ENVIRONMENT_REPORT.md`. The API contract is `docs/API.md`.

## Run locally

```bash
uv sync --python 3.13
(cd apps/web && npm install)
scripts/dev.sh        # API on 127.0.0.1:8787, web UI on 127.0.0.1:5173
```

`scripts/dev.sh` creates `.env` with random tokens on first run. The dev web server forwards the API token itself. When the API serves the UI (any install except dev), the UI asks you to sign in and keeps the sign-in for that browser tab only. The first time, sign in with the API token, then set a username and password (and optionally a GitHub or OpenID Connect sign-in) in Settings.

## Safety model

- Every service starts **private**. Nothing is published, and no DNS record, tunnel or firewall rule changes, without an explicit approval step. Apply is only possible after approval.
- Nothing contacts a DNS provider unless `GATEHOUSE_LIVE_DNS=1`. With it on, applying an approved deployment writes and verifies that hostname's record, and rollback or disable deletes it. Records Gatehouse did not create are never changed.
- Approving a public route needs the hostname typed, checked by the server. A public route in a cluster is published only when a public entrypoint is configured, and `public_auth` puts a username and password in front of it (stored only as a hash).
- Sensitive ports and services (databases, SSH, RDP, admin panels, and so on) can only be published privately, after a reviewed confirmation. Public access is refused.
- Cloudflare tunnels and zone settings are changed only with `GATEHOUSE_MANAGE_CLOUDFLARE=1` and live DNS, each change confirmed. Both are off by default.

## What can be published

Web and raw TCP services; private, public or behind a password; over Tailscale, a tunnel or direct; into Kubernetes or plain Traefik 3. The setup checks on the Publish page say what is ready and what is left to do. The full table, including what is refused and what has been verified, is `docs/architecture/PUBLISHING.md`.
- DNS credentials are encrypted at rest and are never returned by the API or written to logs or the audit trail.
- Node agents and discovery are read-only. The health prober only contacts loopback and Tailscale addresses and never link-local ones.

## Layout

- `apps/api` FastAPI control plane (SQLite, Alembic migrations, background loops for health, node watch, retention and Traefik log ingestion)
- `apps/web` React + TypeScript + Tailwind UI (built output is served by the API when `GATEHOUSE_WEB_DIR` is set)
- `packages/` proxy engine (Traefik config), DNS provider adapters, service discovery, ingress, certificate probe, shared types
- `agents/` read-only node agents (Linux, Windows)
- `deploy/` Docker Compose, Traefik static config, systemd agent unit, Windows service installer, optional monitoring stack
- `docs/` API contract, architecture, security, operations, design

## Configuration

Set in `.env` or the environment (see `.env.example`):

| Variable | Default | Purpose |
|---|---|---|
| `GATEHOUSE_API_TOKEN` | required | Bearer token for the API |
| `GATEHOUSE_PUBLIC_URL` | `http://127.0.0.1:8787` | Address Gatehouse is opened at; OAuth callbacks go there |
| `GATEHOUSE_SESSION_HOURS` | `12` | How long a password or OAuth sign-in lasts |
| `GATEHOUSE_AGENT_TOKEN` | empty | Token node agents use to report in |
| `GATEHOUSE_SECRET_KEY` | generated in the data dir | Fernet key that encrypts DNS credentials |
| `GATEHOUSE_DATA_DIR` | `./data` | Database, key and generated Traefik files |
| `GATEHOUSE_DATABASE_URL` | SQLite in the data dir | Database URL |
| `GATEHOUSE_TRAEFIK_DYNAMIC_DIR` | `<data>/traefik/dynamic` | Where `gh-` Traefik files are written |
| `GATEHOUSE_LIVE_DNS` | `0` | Allow real DNS changes (after approval) |
| `GATEHOUSE_PROXY_ADDRESS` | empty | Address DNS records point at (the proxy host's Tailscale IP) |
| `GATEHOUSE_PUBLISHER` | `auto` | `cluster`, `file`, or `auto` (cluster when running in Kubernetes) |
| `GATEHOUSE_PRIVATE_ENTRYPOINT`, `GATEHOUSE_TUNNEL_ENTRYPOINT` | empty (`websecure`) | Proxy entry points for private and tunnel routes |
| `GATEHOUSE_PUBLIC_ENTRYPOINT` | empty | Internet-facing entry point; required for public routes in a cluster (file mode defaults to `websecure`) |
| `GATEHOUSE_TCP_ENTRYPOINT` | empty | Internet-facing entry point for public raw TCP; empty refuses it |
| `GATEHOUSE_PUBLIC_CERT_RESOLVER`, `GATEHOUSE_PRIVATE_CERT_RESOLVER` | empty (automatic) | Certificate resolvers |
| `GATEHOUSE_PRIVATE_ALLOW` | `100.64.0.0/10` | Sources allowed on private routes |
| `GATEHOUSE_PRIVATE_TLS_OPTION` | empty | `own` gives private and tunnel routes their own TLS option, for a proxy whose default one demands a client certificate |
| `GATEHOUSE_TRAEFIK_USERS_FILE` | empty | File mode: the sign-in users file as the proxy sees it |
| `GATEHOUSE_PUBLIC_ADDRESS` | empty | Address public direct records point at; empty detects it |
| `GATEHOUSE_TUNNEL_TARGET`, `GATEHOUSE_TUNNEL_ORIGIN` | empty | Tunnel CNAME target when none is picked; this proxy as the tunnel host reaches it |
| `GATEHOUSE_MANAGE_CLOUDFLARE` | `0` | Allows confirmed changes to Cloudflare zone settings and tunnels (needs live DNS too) |
| `GATEHOUSE_CERT_TOKEN_SECRET`, `GATEHOUSE_CERT_TOKEN_KEY` | empty, `token` | Cluster only: existing Secret and key for the proxy's DNS token |
| `GATEHOUSE_WEB_DIR` | unset | Built UI directory to serve |
| `GATEHOUSE_HEALTH_INTERVAL` | `30` | Seconds between probes; `0` turns the loops off |
| `GATEHOUSE_RETENTION_HOURS` | `24` | How long probe samples, spans and traffic are kept |
| `GATEHOUSE_TRAEFIK_ACCESS_LOG` | empty | Traefik JSON access log to ingest (empty turns it off) |
| `GATEHOUSE_METRICS_TOKEN` | empty | Separate bearer token for `/metrics` (otherwise the API token) |
| `GATEHOUSE_GRAFANA_URL` | empty | Shows a Grafana link on the Monitor page |

## Monitoring

Built in and always on when `GATEHOUSE_HEALTH_INTERVAL > 0`:

- Each HTTP(S) service is probed with connect, TLS and first-byte timings. Every probe is stored and written as a trace.
- With a Traefik JSON access log configured, real requests and 5xx errors per service are counted per minute.
- The **Monitor** page shows health, uptime, p95 latency, traffic, latency and traffic charts and a trace waterfall. The Overview page shows a summary.
- `GET /metrics` serves Prometheus text format. Optional Prometheus and Grafana: `deploy/monitoring/README.md`.

Access-log ingestion starts at the end of the log when the API starts, so traffic while the API was down is not counted.

## Deployment options

| Target | Files | Status |
|---|---|---|
| Kubernetes pod (Rancher Desktop / k3s), used for the production host | `deploy/k8s/` | Running on the production host: UI, API, Kubernetes service discovery, health monitoring and approve/apply/disable verified live on 2026-12-02 (`deploy/k8s/README.md`). Rolling back a first-revision route, the 409 guards and the token fixes were re-checked live on the image built from `69586e1`. |
| Native Linux, no containers (systemd user service) | `deploy/native/` | Installed, started and removed on the dev machine. Traefik and Prometheus parts not run. |
| Docker Compose (API, web, Traefik) | `deploy/docker-compose.yml` | Never started: Docker is not usable on the development host. Validated statically only. |
| Optional Prometheus + Grafana | `deploy/monitoring/` | Never started, same reason. JSON and YAML parse. |
| Linux node agent (systemd) | `deploy/systemd/` | Not run as a unit. |
| Windows service (production host) | `deploy/windows/` | Never run on Windows. Not installed yet. |

## Limitations

- DNS adapters: Cloudflare and Porkbun are exercised against mocks only. Namecheap, DigitalOcean and Route 53 have no saved tests; Route 53 request signing matched one published AWS example and has never signed a real request. Zone listing and record create, verify and delete through the API have run against mock transports only: nothing has been run against a real provider. Details per provider: `docs/providers/`.
- DNS ownership marker: the Cloudflare, Porkbun, DigitalOcean and Route 53 adapters refuse to change records they did not create (Route 53 uses a companion `_gatehouse.` TXT record; checked once against a mock transport, no saved test, never against AWS). Namecheap writes are disabled in code (its setHosts call replaces the whole host list and there is no ownership marker); it can still list zones and validate credentials.
- No request has been routed through a generated file, no certificate has been issued, and no public route exists. A Traefik 3.8 run locally with networking off loaded the shipped static config and generated files. The cluster publisher created, read and deleted its objects in a real cluster on an entry point that does not exist. Private hostnames get certificates through a DNS challenge that needs its own Cloudflare token for Traefik (`docs/DECISIONS.md` item 8); no certificate has been requested with a real token. The certificate probe and the tunnel hostname check are libraries that nothing calls yet.
- The existing `existing-tunnel` could not be inspected: it runs as a token-based Windows service with no local `config.yml` for Gatehouse to read. Gatehouse has no code path that writes to it, and the tunnel's resources were unchanged across this work.
- Agents detect HTTP and HTTPS on their own host, but a node first created by a heartbeat has no address, so its services cannot be published until the node is registered with one.
- The suite is deliberately small (14 tests: 13 Python, 1 web). Most checks reported in `docs/security/THREAT_MODEL.md` were run inline and are not in the suite.
