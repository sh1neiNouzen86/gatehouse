# Gatehouse on Windows (native service)

Install Gatehouse on the production host (prodhost) as a native Windows service, without Docker.

## What the installer changes

`install-gatehouse.ps1` changes ONLY these things:

- The install directory (default `C:\Gatehouse`): copies `apps/api`, `apps/web/dist`, `packages`, `agents`, `pyproject.toml`, `uv.lock`, and `gatehouse_service.py` (to `deploy-service/`) from the repo, then runs `uv sync --python 3.13 --no-dev` and installs `pywin32` into that venv.
- One Windows service named `Gatehouse` (display name `Gatehouse Control Plane`), running as LocalSystem (pywin32 default, no interactive password), set to start automatically, with failure recovery (restart after 5s, 5s, then 30s; reset after 86400s). The installer stops the service before replacing files on a re-run, then starts it again.
- A `.env` file inside the install directory, created ONLY if missing, with random `GATEHOUSE_API_TOKEN` and `GATEHOUSE_AGENT_TOKEN`, `GATEHOUSE_DATA_DIR`, `GATEHOUSE_WEB_DIR`, and `GATEHOUSE_LIVE_DNS=0`. Its ACL is restricted to Administrators and SYSTEM. Existing `.env` and data are never overwritten.
- Logs under `C:\Gatehouse\logs\gatehouse.log` (rotated, 10 MB x 5).

The API binds to `127.0.0.1` by default. `-BindAddress` can add the host Tailscale IP. Never `0.0.0.0`.

## What it never changes

- Firewall rules, `cloudflared`, `tailscale`, other services, the registry outside the service entry, scheduled tasks, or Docker.
- It never downloads or executes anything from the internet by itself.
- It never prints tokens or keys.

Running the installer twice is safe (idempotent).

## Prerequisites

- An elevated PowerShell shell (Run as administrator) on the Windows host.
- `uv` already installed on the host.
- The repo copied to the host (for example `C:\Gatehouse-src` or any folder containing `apps/`, `packages/`, `pyproject.toml`, `uv.lock`, and `deploy/windows/`). `apps/web/dist` must already be built if the web UI is wanted.

## Install

From an elevated shell, in the copied repo:

```powershell
.\deploy\windows\install-gatehouse.ps1
```

Options: `-SourceDir <repo root>`, `-InstallDir C:\Gatehouse`, `-BindAddress 127.0.0.1`, `-Port 8787`, `-DryRun`. `-WhatIf` is also supported. Preview first with:

```powershell
.\deploy\windows\install-gatehouse.ps1 -DryRun
```

The installer polls `http://127.0.0.1:8787/health` for up to 30 seconds and reports PASS or FAIL.

## How to check

```powershell
Get-Service Gatehouse
Get-Content C:\Gatehouse\logs\gatehouse.log -Tail 50
Invoke-RestMethod http://127.0.0.1:8787/health
```

## Roll back

```powershell
.\deploy\windows\uninstall-gatehouse.ps1
```

That stops and removes ONLY the `Gatehouse` service and leaves the install directory and data untouched. To also remove the files and data:

```powershell
.\deploy\windows\uninstall-gatehouse.ps1 -RemoveData
```

(`-RemoveFiles` is kept as an alias for `-RemoveData`.)

## Notes

Not tested on a live host yet
