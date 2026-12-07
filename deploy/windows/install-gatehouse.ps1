# Install Gatehouse as a native Windows service.
# Changes ONLY: the install directory (default C:\Gatehouse), one Windows service named Gatehouse, and a .env file inside the install directory.
# It NEVER touches firewall rules, cloudflared, tailscale, other services, the registry outside the service entry, scheduled tasks, or Docker.
# It never downloads or executes anything from the internet by itself. It requires uv to already be installed.
# It never overwrites an existing .env or data directory, and never prints tokens or keys.
# It binds the API to 127.0.0.1 by default; -BindAddress can add the host Tailscale IP. Never 0.0.0.0.
# The service runs as LocalSystem (pywin32 default); no interactive password is required.
# Idempotent: running twice is safe. Supports -DryRun and -WhatIf.
[CmdletBinding(SupportsShouldProcess=$true)]
param(
    [string]$SourceDir = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path,
    [string]$InstallDir = 'C:\Gatehouse',
    [string]$BindAddress = '127.0.0.1',
    [int]$Port = 8787,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
# Native tools write progress to stderr (uv prints "Using CPython ..."). Under 'Stop', Windows PowerShell 5.1 turns any
# stderr line into a terminating error, so run them with 'Continue', show their output as text and check the exit code here.
function Invoke-Native {
    param([Parameter(Mandatory = $true)][string]$FilePath, [string[]]$Arguments = @())
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $FilePath @Arguments 2>&1 | ForEach-Object { Write-Host ('' + $_) }
        return $LASTEXITCODE
    } finally { $ErrorActionPreference = $previous }
}
Set-StrictMode -Version Latest
function New-RandomHexToken {
    $bytes = New-Object byte[] 24
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ([BitConverter]::ToString($bytes).Replace('-', '').ToLower())
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Error 'Install requires an elevated shell (Run as administrator).'
    exit 1
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error 'uv is required but was not found. Install uv first, then re-run this script.'
    exit 1
}
if ($BindAddress -eq '0.0.0.0') {
    Write-Error 'BindAddress 0.0.0.0 is not allowed. Use 127.0.0.1 or a specific Tailscale IP.'
    exit 1
}
$parsedAddress = $null
if (-not [System.Net.IPAddress]::TryParse($BindAddress, [ref]$parsedAddress)) {
    Write-Error ('BindAddress is not a valid IP address: ' + $BindAddress)
    exit 1
}
if ($Port -lt 1 -or $Port -gt 65535) {
    Write-Error ('Port out of range: ' + $Port)
    exit 1
}
$installDir = $InstallDir.TrimEnd('\')
$venvPython = Join-Path $installDir '.venv\Scripts\python.exe'
$serviceDir = Join-Path $installDir 'deploy-service'
$serviceScriptSrc = Join-Path $PSScriptRoot 'gatehouse_service.py'
$serviceScript = Join-Path $serviceDir 'gatehouse_service.py'
$envPath = Join-Path $installDir '.env'
$logDir = Join-Path $installDir 'logs'
$isDry = $DryRun.IsPresent -or [bool]$WhatIfPreference
if ($isDry) {
    Write-Host '[DryRun] Would copy apps/api, apps/web/dist, packages, agents, pyproject.toml, uv.lock from source to install dir.'
    Write-Host ('[DryRun] Source: ' + $SourceDir)
    Write-Host ('[DryRun] InstallDir: ' + $installDir)
    Write-Host '[DryRun] Would run uv sync --python 3.13 --no-dev, then uv pip install pywin32.'
    Write-Host '[DryRun] Would create .env only if missing, with random tokens, and restrict its ACL to Administrators and SYSTEM.'
    Write-Host '[DryRun] Would register, configure recovery for, and start the Gatehouse service.'
    Write-Host ('[DryRun] Would poll http://' + $BindAddress + ':' + $Port + '/health for up to 30 seconds.')
    return
}
# Stop the running service BEFORE replacing files: on Windows the running
# python.exe / venv files are locked, so copying over them or running uv sync
# while the service is up fails or silently leaves stale files behind.
$runningSvc = Get-Service Gatehouse -ErrorAction SilentlyContinue
if ($runningSvc -and $runningSvc.Status -eq 'Running') {
    Stop-Service Gatehouse -ErrorAction Stop
    $runningSvc.WaitForStatus('Stopped', (New-TimeSpan -Seconds 30))
}
New-Item -ItemType Directory -Force -Path $installDir, $serviceDir, $logDir | Out-Null
$copyDirs = @('apps\api', 'apps\web\dist', 'packages', 'agents')
foreach ($rel in $copyDirs) {
    $src = Join-Path $SourceDir $rel
    $dst = Join-Path $installDir $rel
    if (-not (Test-Path -LiteralPath $src)) {
        Write-Warning ('Source not found, skipping: ' + $src)
        continue
    }
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
    $rc = Invoke-Native 'robocopy' @($src, $dst, '/E', '/PURGE', '/NFL', '/NDL', '/NJH', '/NJS', '/NP', '/XD', '.venv', 'node_modules', 'data', '/XF', '.env')
    if ($rc -ge 8) { throw ('robocopy failed for ' + $src + ' (exit ' + $rc + ')') }
}
Copy-Item -LiteralPath (Join-Path $SourceDir 'pyproject.toml') -Destination (Join-Path $installDir 'pyproject.toml') -Force -ErrorAction Stop
Copy-Item -LiteralPath (Join-Path $SourceDir 'uv.lock') -Destination (Join-Path $installDir 'uv.lock') -Force -ErrorAction Stop
Copy-Item -LiteralPath $serviceScriptSrc -Destination $serviceScript -Force -ErrorAction Stop
# A previous run that stopped half way can leave a .venv without python.exe, which uv refuses to reuse: it is ours, so rebuild it.
$venvDir = Join-Path $installDir '.venv'
if ((Test-Path -LiteralPath $venvDir) -and -not (Test-Path -LiteralPath $venvPython)) {
    Write-Host 'Removing an incomplete .venv from an earlier run.'
    Remove-Item -LiteralPath $venvDir -Recurse -Force
}
# Keep the uv-managed Python inside the install dir (not in the installing user's profile), so the service
# (LocalSystem) can always read it and uninstall -RemoveData removes everything the install created.
$env:UV_PYTHON_INSTALL_DIR = Join-Path $installDir 'python'
Push-Location $installDir
try {
    $rc = Invoke-Native 'uv' @('sync', '--python', '3.13', '--no-dev')
    if ($rc -ne 0) { throw ('uv sync failed (exit ' + $rc + ')') }
    $rc = Invoke-Native 'uv' @('pip', 'install', '--python', $venvPython, 'pywin32')
    if ($rc -ne 0) { throw ('uv pip install pywin32 failed (exit ' + $rc + ')') }
} finally { Pop-Location }
if (-not (Test-Path -LiteralPath $envPath)) {
    $apiToken = New-RandomHexToken
    $agentToken = New-RandomHexToken
    $lines = @(
        ('GATEHOUSE_API_TOKEN=' + $apiToken),
        ('GATEHOUSE_AGENT_TOKEN=' + $agentToken),
        ('GATEHOUSE_DATA_DIR=' + (Join-Path $installDir 'data')),
        ('GATEHOUSE_WEB_DIR=' + (Join-Path $installDir 'apps\web\dist')),
        ('GATEHOUSE_BIND_ADDRESS=' + $BindAddress),
        ('GATEHOUSE_PORT=' + $Port),
        'GATEHOUSE_LIVE_DNS=0'
    )
    # UTF-8 without a BOM: Windows PowerShell 5.1's -Encoding utf8 adds one, which would corrupt the first key.
    [System.IO.File]::WriteAllLines($envPath, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
    $rc = Invoke-Native 'icacls.exe' @($envPath, '/inheritance:r', '/grant:r', 'Administrators:(F)', 'SYSTEM:(F)')
    if ($rc -ne 0) { throw ('icacls failed on .env (exit ' + $rc + ')') }
    Write-Host '.env created.'
} else {
    Write-Host '.env already exists; tokens and other lines are left untouched.'
    # A re-run with a different -BindAddress/-Port must actually take effect:
    # the service binds from .env, while the health check polls the new values,
    # so leaving stale lines here made the health check fail every re-run.
    $envLines = [System.IO.File]::ReadAllLines($envPath)
    $seenBind = $false
    $seenPort = $false
    $envLines = @(foreach ($line in $envLines) {
        if ($line -match '^GATEHOUSE_BIND_ADDRESS=') { $seenBind = $true; ('GATEHOUSE_BIND_ADDRESS=' + $BindAddress) }
        elseif ($line -match '^GATEHOUSE_PORT=') { $seenPort = $true; ('GATEHOUSE_PORT=' + $Port) }
        else { $line }
    })
    if (-not $seenBind) { $envLines += ('GATEHOUSE_BIND_ADDRESS=' + $BindAddress) }
    if (-not $seenPort) { $envLines += ('GATEHOUSE_PORT=' + $Port) }
    [System.IO.File]::WriteAllLines($envPath, [string[]]$envLines, (New-Object System.Text.UTF8Encoding($false)))
}
$existing = Get-Service Gatehouse -ErrorAction SilentlyContinue
if (-not $existing) {
    $rc = Invoke-Native $venvPython @($serviceScript, '--startup', 'auto', 'install')
    if ($rc -ne 0) { throw ('Service install failed (exit ' + $rc + ')') }
} else {
    # Refresh the registration: a rebuilt venv needs pythonservice.exe placed again, and this is a no-op otherwise.
    Write-Host 'Gatehouse service already exists; refreshing its registration.'
    $rc = Invoke-Native $venvPython @($serviceScript, '--startup', 'auto', 'update')
    if ($rc -ne 0) { throw ('Service update failed (exit ' + $rc + ')') }
}
$rc = Invoke-Native 'sc.exe' @('failure', 'Gatehouse', 'reset=', '86400', 'actions=', 'restart/5000/restart/5000/restart/30000')
if ($rc -ne 0) { throw ('sc.exe failure failed (exit ' + $rc + ')') }
# pythonservice.exe sits in the venv root and must find the Python runtime DLLs: copy them next to it (inside the install dir).
$cfgLine = Select-String -LiteralPath (Join-Path $installDir '.venv\pyvenv.cfg') -Pattern '^\s*home\s*=\s*(.+)$' | Select-Object -First 1
if ($cfgLine) {
    $pyHome = $cfgLine.Matches[0].Groups[1].Value.Trim()
    foreach ($pattern in 'python3*.dll', 'vcruntime*.dll') {
        Get-ChildItem -LiteralPath $pyHome -Filter $pattern -File -ErrorAction SilentlyContinue | Copy-Item -Destination (Join-Path $installDir '.venv') -Force
    }
}
$svc = Get-Service Gatehouse -ErrorAction Stop
if ($svc.Status -ne 'Running') { Start-Service Gatehouse -ErrorAction Stop }
elseif ($existing) { Restart-Service Gatehouse -ErrorAction Stop }  # pick up the files just copied
$healthUrl = 'http://' + $BindAddress + ':' + $Port + '/health'
$deadline = (Get-Date).AddSeconds(30)
$ok = $false
while ((Get-Date) -lt $deadline) {
    try {
        $resp = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2 -ErrorAction Stop
        if ($resp.status -eq 'ok') { $ok = $true; break }
    } catch { }
    Start-Sleep -Seconds 2
}
if ($ok) { Write-Host ('Health check PASS: ' + $healthUrl) } else { Write-Error ('Health check FAIL: ' + $healthUrl); exit 1 }
