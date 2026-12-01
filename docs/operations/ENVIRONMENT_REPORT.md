# Environment report (2026-12-01)

Read-only checks run from the development machine (devbox). Status words: VERIFIED, FAILED, MISSING, UNVERIFIED.

| Item | Status | Evidence |
|---|---|---|
| OS | VERIFIED | Arch Linux ARM, kernel 7.3.0 (aarch64) |
| Python | VERIFIED | system 3.15.2; project pinned to 3.13 through uv (.python-version) |
| Node / npm | VERIFIED | v26.13.1 / 11.20.0 |
| uv | VERIFIED | 0.13.10 |
| Git | VERIFIED | 2.56.1 |
| Docker CLI + Compose | VERIFIED | Docker 29.10.1, Compose 5.8.0 |
| Docker daemon | FAILED | `docker.service` inactive; `docker.sock` returns permission denied for the user. Containers cannot be run here without changing system settings, so Compose files are validated statically only |
| Tailscale | VERIFIED | 1.104.7; this machine is on the tailnet (devbox 100.64.0.10); `tailscale status` also lists a Windows node named `prodhost` |
| cloudflared | MISSING | not installed on this machine |
| traefik binary | MISSING | not installed; Traefik is only configured through generated files and (later) a container |
| pnpm | MISSING | not needed, npm is used |
| `existing-tunnel` | UNVERIFIED | cloudflared is not installed here, so the tunnel cannot be inspected from this machine. Treat as BLOCKED for acceptance item 14 |
| Domains and DNS credentials | UNVERIFIED | none configured; no real DNS call is made during development |
