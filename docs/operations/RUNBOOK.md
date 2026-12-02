# Runbook

## Start and stop

- Development: `scripts/dev.sh` (API 127.0.0.1:8787, UI 127.0.0.1:5173). Stop with Ctrl+C.
- Docker Compose (never run on the dev host): from `deploy/`, `docker compose up -d --build`. Set `GATEHOUSE_TRAEFIK_BIND` in `.env` to the host's Tailscale IP for private routes.
- Windows service (never run on Windows): `deploy/windows/install-gatehouse.ps1` from an elevated PowerShell, `-DryRun` first. Remove with `uninstall-gatehouse.ps1` (`-RemoveData` also deletes files).

## Health

- `GET /health` is open and returns `{"status":"ok"}`.
- The Monitor page shows per-service uptime, latency and traces. `GET /metrics` (bearer token) feeds Prometheus.
- A service that shows Down: open it in Monitor, pick the newest probe trace and read the `error` attribute (`connection refused`, `timeout`, `tls error`).

## Sign-in

- First time there is no password account: sign in with the API token once, then create a username and password in Settings.
- Sign-in is kept for this browser tab only. Sessions start with ghs_, last GATEHOUSE_SESSION_HOURS (default 12), are stored only as a SHA-256 digest, at most 50 at a time.
- Username is 1-64 chars, letters digits . _ - ; password is 12-72 bytes, stored only as a hash. Saving a password ends every other session; the current password is required unless signed in with the API token.
- Password guesses are limited to 10 per 15 minutes for the whole server, then 429; the API token always works.
- OAuth (GitHub or OpenID Connect, PKCE S256): add a provider in Settings, at most 10, using the callback address shown there. Link your provider account while signed in; only a linked identity can sign in. The callback ticket is single-use, valid 120 s, and only the tab that started the flow can finish it.
- Removing a provider or identity ends the sessions it opened. Sign out ends the current session; the API token cannot be signed out.
- Every /api/v1/* request needs Authorization Bearer, except the sign-in routes; /health and /version are open. Agent routes use GATEHOUSE_AGENT_TOKEN instead.

1. Lost password: sign in with the API token, open Settings, set a new password. No current password is asked when signed in with the token.
2. OAuth callback: set GATEHOUSE_PUBLIC_URL to the address people open Gatehouse at, otherwise the callback points at http://127.0.0.1:8787.
3. GitHub OAuth app: GitHub Settings > Developer settings > OAuth Apps > New OAuth App, set Authorization callback URL to the callback shown in Gatehouse Settings, then paste the client ID and secret in Gatehouse Settings and choose Link my account.
4. After a 429: wait 15 minutes or sign in with the API token.

## Emergency: close every public route

`POST /api/v1/emergency/disable-public` (the Deployments page has a button). It disables all public deployments and writes an audit event. Check Audit for `emergency.disable_public`.

## Roll back or disable one deployment

Deployments page: Roll back or Disable, available from ACTIVE, APPLY_FAILED and VERIFICATION_FAILED (`ALLOWED_TRANSITIONS` in `apps/api/app/deploy.py`). Roll back restores the previous revision of that deployment, or, when it has only one revision, removes its route file. Disable removes the file. Either way only that deployment's file is touched, and the state ends as ROLLED_BACK or DISABLED; from any other state both return 409. Generated Traefik files are `gh-<id>.yml` in the dynamic directory and carry the `managed-by=gatehouse` header; revisions are kept under `<data>/revisions/<id>`.

A deployment waiting in READY_FOR_APPROVAL cannot be cancelled: it can be approved or validated again, and nothing else. If one was created by mistake, never approve it and tell whoever owns the database.

## Backup and restore (Compose)

`deploy/scripts/backup.sh [dir]` stops the stack, tars the data volume, restarts. `deploy/scripts/restore.sh <file>` wipes the volume and restores after you type YES. Both are unrun.

## Rotating secrets

- API or agent token: change it in `.env` (or the Windows `.env`), restart, update agents.
- Metrics token: set `GATEHOUSE_METRICS_TOKEN`, update the file Prometheus reads.
- Fernet key: changing it makes stored DNS credentials unreadable. Re-enter the credentials afterwards.

## Reading the audit trail

Audit page or `GET /api/v1/audit?limit=100`. Every create, approve, apply, disable and health change is recorded; credentials are never included.
