# Gatehouse (working name)

Self-hosted reverse proxy and domain orchestrator. Discover services on your machines, pick a domain, choose private (Tailscale) or public, review the generated config, approve it, apply it, and watch it.

Status: early build. The API contract is `docs/API.md`; what has and has not been verified is under **Limitations** and in `docs/`.

## Run locally

```bash
uv sync --python 3.13
(cd apps/web && npm install)
scripts/dev.sh        # API on 127.0.0.1:8787, web UI on 127.0.0.1:5173
```

`scripts/dev.sh` creates `.env` with random tokens on first run. Outside dev, the UI asks you to sign in: the first time with the API token, then set a username and password (and optionally GitHub or OpenID Connect) in Settings. Every setting is described in `.env.example`.

## Safety model

- Every service starts **private**. Nothing is published, and no DNS record, tunnel or firewall rule changes, without an explicit approval; a public route also needs its hostname typed.
- Nothing contacts a DNS provider unless `GATEHOUSE_LIVE_DNS=1`, and records Gatehouse did not create are never changed. Cloudflare tunnels and zone settings change only with `GATEHOUSE_MANAGE_CLOUDFLARE=1`.
- Sensitive services (databases, SSH, RDP, admin panels) can only be published privately. Credentials are encrypted at rest and never returned or logged.
- Discovery and node agents are read-only.

## Layout

- `apps/api` FastAPI control plane; `apps/web` React UI (served by the API when `GATEHOUSE_WEB_DIR` is set)
- `packages/` proxy engine, DNS adapters, discovery, ingress, certificate probe, shared types
- `agents/` read-only node agents (Linux, Windows)
- `deploy/` Kubernetes (`deploy/k8s/`, used in production), native Linux, Docker Compose, monitoring
- `docs/` architecture, publishing, security, operations, providers

## Limitations

- Runs in production as a Kubernetes pod; Docker Compose, the Windows service and the optional monitoring stack have never been started.
- DNS adapters have run against mocks only. No certificate has been issued and no public route exists yet.
- The certificate probe and the tunnel hostname check are libraries nothing calls yet.
- The suite is deliberately small (14 tests). Details: `docs/architecture/PUBLISHING.md`, `docs/providers/`, `docs/security/THREAT_MODEL.md`.
