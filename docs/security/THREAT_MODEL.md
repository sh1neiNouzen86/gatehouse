# Threat model

Written from the code and from checks run during the build. "Verified" means it was run against the dev stack or a mock; anything else is called out.

## What is protected

- Control of which services are reachable, and from where (private = Tailscale only, public = internet).
- DNS provider credentials.
- The API, agent and metrics tokens, and the Fernet key that encrypts DNS credentials.
- The existing Cloudflare tunnel (`existing-tunnel`), which Gatehouse never modifies.

## Trust boundaries and controls

| Boundary | Threat | Control (file) | Status |
|---|---|---|---|
| Browser or script to API | Unauthenticated control | Bearer token on every `/api/v1` route except the agent endpoints (`app/main.py`, `app/security.py`, constant-time compare) | Verified: 401 without a token |
| Agents to API | Forged heartbeats or inventory | Separate agent token on the agent endpoints | Not re-verified this session |
| Request to Traefik rule | Router-rule injection through a hostname such as `` a`) || Host(`victim `` | Hostname checked in the API schema (`app/schemas.py`), the deploy checks (`app/deploy.py`) and the generator, which refuses to build a rule from an invalid name (`gatehouse_proxy/traefik.py`) | Verified: 422 at the API, approval and apply blocked for a poisoned database row, generator raises |
| Publishing by accident | A service becomes public without intent | New services are private; deployments follow `ALLOWED_TRANSITIONS`; apply only after the approve endpoint; sensitive ports and names cannot deploy; the UI needs the hostname typed for public approvals (`apps/web/src/pages/Publish.tsx`) | State machine and 409/422 paths verified; UI gate builds but was not clicked through |
| API to DNS provider | Overwriting or deleting records Gatehouse did not create | Ownership marker in Cloudflare, Porkbun, DigitalOcean and Route 53 adapters | Cloudflare and Porkbun mock-tested; Route 53 checked once against a mock; DigitalOcean read only. **Namecheap writes are disabled** |
| DNS changes | Unintended real DNS writes | The API does not write DNS today: apply writes Traefik files only and DNS changes are previewed. Provider contact needs `GATEHOUSE_LIVE_DNS=1` | Verified by reading `deploy.py` and `integrations.py` |
| Credentials at rest | Theft from the database | Fernet encryption, key in the data dir or `GATEHOUSE_SECRET_KEY` | Responses never contain credentials (tested) |
| Logs and audit | Secrets in output | Redacting logging filter; audit details are objects | Tested for credentials in responses and logs |
| Health prober | SSRF to internal or metadata addresses | Resolves once, only loopback and Tailscale ranges, link-local always refused, connects to the validated IP | Verified: link-local and public targets are refused without a request |
| Compose host ports | Traefik reachable from the network | Ports bind to `GATEHOUSE_TRAEFIK_BIND`, default `127.0.0.1` | Config only; Docker was never run |
| Web container | Anyone reaching it gets the API | nginx adds the API token to `/api`; it listens on `127.0.0.1:8080` and must never be a public route | Config only |
| `/metrics` | Information leak | Separate optional token, otherwise the API token | Verified: 401 without a token |

## Known gaps

- Namecheap adapter: listing and credential validation only. Writes are disabled in code because setHosts replaces the whole host list and there is no ownership marker (`packages/dns-providers/gatehouse_dns/namecheap.py`).
- Route 53 signing and all non-Cloudflare/Porkbun adapters have never talked to a real provider.
- The Windows service runs as LocalSystem and was never run on Windows.
- Docker Compose, the Prometheus/Grafana profile and the systemd unit were never started.
- The `existing-tunnel` configuration could not be inspected from the development machine.
- Auth: all 38 operations in the OpenAPI schema return 401 without a token or with a wrong one, except `/health` and `/version` (open by design). Checked once, not part of the test suite.
- Several audit passes (API, DNS adapters, proxy engine, agents) were started and stopped before producing findings: they have not been done.
