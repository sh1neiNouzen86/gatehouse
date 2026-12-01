# Assumptions

Working assumptions, changed only on evidence or an explicit owner decision.

- Deployment is portable (Linux first, Docker Compose); private (Tailscale) and public publishing are both supported from the start.
- Windows host (`prodhost`) is a discovery target only. Nothing on it is changed.
- Traefik is the routing engine; the existing `existing-tunnel` is an optional, read-only public ingress.
- DNS providers are adapters; Cloudflare and Porkbun first. No real DNS change without explicit approval (`GATEHOUSE_LIVE_DNS=1`).
- SQLite now, PostgreSQL later through SQLAlchemy.
- Gatehouse is a working name and may be renamed.
