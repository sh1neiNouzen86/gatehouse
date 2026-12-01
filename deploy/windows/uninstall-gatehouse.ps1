# Uninstall the Gatehouse Windows service.
# Removes ONLY the Gatehouse service. Leaves the install directory and data untouched unless -RemoveData is passed.
# Asks nothing interactively. Idempotent: safe to run twice. Supports -DryRun and -WhatIf. Requires an elevated shell.
[CmdletBinding(SupportsShouldProcess=$true)]
param(
    [string]$InstallDir = 'C:\Gatehouse',
    [Alias('RemoveFiles')]
    [switch]$RemoveData,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Error 'Uninstall requires an elevated shell (Run as administrator).'
    exit 1
}
$isDry = $DryRun.IsPresent -or [bool]$WhatIfPreference
if ($isDry) {
    Write-Host '[DryRun] Would stop (if running) and delete ONLY the Gatehouse service.'
    if ($RemoveData) { Write-Host ('[DryRun] Would also remove the install directory: ' + $InstallDir) } else { Write-Host '[DryRun] Would leave the install directory and data untouched.' }
    return
}
$svc = Get-Service Gatehouse -ErrorAction SilentlyContinue
if ($svc) {
    if ($svc.Status -eq 'Running') {
        Stop-Service Gatehouse -Force -ErrorAction Stop
        $svc.WaitForStatus('Stopped', (New-TimeSpan -Seconds 30))
    }
    & sc.exe delete Gatehouse
    if ($LASTEXITCODE -ne 0) { throw ('sc.exe delete failed (exit ' + $LASTEXITCODE + ')') }
    Write-Host 'Gatehouse service removed.'
} else {
    Write-Host 'Gatehouse service not found; nothing to remove.'
}
if ($RemoveData) {
    if (Test-Path -LiteralPath $InstallDir) {
        Remove-Item -LiteralPath $InstallDir -Recurse -Force -ErrorAction Stop
        Write-Host ('Install directory removed: ' + $InstallDir)
    } else {
        Write-Host 'Install directory not found; nothing to remove.'
    }
} else {
    Write-Host 'Install directory and data left untouched.'
}
