# Build the Gatehouse image on this machine and deploy it to Kubernetes (Rancher Desktop / k3s with the Docker engine).
# Usage (PowerShell): deploy\k8s\deploy.ps1 [-Context rancher-desktop] [-DataDir D:\services\gatehouse\data] [-Pull] [-SkipBuild] [-DryRun]
# Changes only: a local image "gatehouse:local", and in the "gatehouse" namespace the objects in gatehouse.yaml plus the
# cluster-wide read-only ClusterRole/Binding that lists Services, the namespaced publish Role, and the data folder (default D:\services\gatehouse\data,
# mounted into the pod as /mnt/d/services/gatehouse/data like the other services on this host). It creates the Secret
# "gatehouse-env" once (random tokens, never printed) and never touches any other namespace.
[CmdletBinding()]
param(
    [string]$Context = 'rancher-desktop',
    [string]$Image = 'gatehouse:local',
    [string]$DataDir = 'D:\services\gatehouse\data',
    [switch]$Pull,       # git pull --ff-only in the source checkout first
    [switch]$SkipBuild,
    [switch]$DryRun,
    [string]$SourceDir = ''
)
$ErrorActionPreference = 'Stop'
# $PSScriptRoot is empty inside a param() default on Windows PowerShell 5.1 with [CmdletBinding()], so resolve it here.
if (-not $SourceDir) { $SourceDir = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path }
function Invoke-Native {
    param([Parameter(Mandatory = $true)][string]$FilePath, [string[]]$Arguments = @())
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $FilePath @Arguments 2>&1 | ForEach-Object { Write-Host ('' + $_) }
        return $LASTEXITCODE
    } finally { $ErrorActionPreference = $previous }
}
$manifestFile = Join-Path $PSScriptRoot 'gatehouse.yaml'
# Windows folder -> path inside the Rancher Desktop distro: D:\services\x -> /mnt/d/services/x
if ($DataDir -notmatch '^[A-Za-z]:\\') { throw 'DataDir must be a Windows path such as D:\services\gatehouse\data' }
$hostPath = '/mnt/' + $DataDir.Substring(0, 1).ToLower() + '/' + ($DataDir.Substring(3) -replace '\\', '/').Trim('/')
$manifestText = (Get-Content -Raw -LiteralPath $manifestFile).Replace('/mnt/d/services/gatehouse/data', $hostPath)
$dockerfile = Join-Path $PSScriptRoot 'Dockerfile'
if ($Pull) {
    $rc = Invoke-Native 'git' @('-C', $SourceDir, 'pull', '--ff-only')
    if ($rc -ne 0) { throw 'git pull --ff-only failed' }
}
if ($DryRun) {
    Write-Host ('[DryRun] Would use kube context ' + $Context + ' and build ' + $Image + ' from ' + $SourceDir)
    Write-Host '[DryRun] Would apply the namespace, then create Secret gatehouse-env (random tokens) if missing, then apply gatehouse.yaml and wait for the rollout.'
    Write-Host ('[DryRun] Data folder would be ' + $DataDir + ' (pod path ' + $hostPath + ')')
    $manifestText | & kubectl --context $Context apply --dry-run=client -f - 2>&1 | ForEach-Object { Write-Host ('' + $_) }
    if ($LASTEXITCODE -ne 0) { throw 'manifest did not validate' }
    return
}
# Create the data folder from the Windows side (like the other services): it then shows up 0777 in the distro and the
# non-root pod can write to it.
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
if (-not $SkipBuild) {
    $rc = Invoke-Native 'docker' @('build', '-f', $dockerfile, '-t', $Image, $SourceDir)
    if ($rc -ne 0) { throw ('docker build failed (exit ' + $rc + ')') }
}
# Existence probes: kubectl writes NotFound to stderr, which 'Stop' turns into a terminating error on Windows PowerShell 5.1.
$ErrorActionPreference = 'Continue'
$null = & kubectl --context $Context get namespace gatehouse 2>$null
$nsMissing = ($LASTEXITCODE -ne 0)
$ErrorActionPreference = 'Stop'
if ($nsMissing) {
    $rc = Invoke-Native 'kubectl' @('--context', $Context, 'create', 'namespace', 'gatehouse')
    if ($rc -ne 0) { throw 'could not create namespace gatehouse' }
}
$ErrorActionPreference = 'Continue'
$null = & kubectl --context $Context -n gatehouse get secret gatehouse-env 2>$null
$secretMissing = ($LASTEXITCODE -ne 0)
$ErrorActionPreference = 'Stop'
if ($secretMissing) {
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    function New-Token { $b = New-Object byte[] 24; $rng.GetBytes($b); return (($b | ForEach-Object { $_.ToString('x2') }) -join '') }
    $envFile = Join-Path ([System.IO.Path]::GetTempPath()) ('gatehouse-' + [guid]::NewGuid().ToString('N') + '.env')
    try {
        [System.IO.File]::WriteAllLines($envFile, [string[]]@(('GATEHOUSE_API_TOKEN=' + (New-Token)), ('GATEHOUSE_AGENT_TOKEN=' + (New-Token))), (New-Object System.Text.UTF8Encoding($false)))
        $rc = Invoke-Native 'kubectl' @('--context', $Context, '-n', 'gatehouse', 'create', 'secret', 'generic', 'gatehouse-env', ('--from-env-file=' + $envFile))
        if ($rc -ne 0) { throw 'could not create the token secret' }
    } finally { Remove-Item -LiteralPath $envFile -Force -ErrorAction SilentlyContinue }
    Write-Host 'Secret gatehouse-env created.'
} else { Write-Host 'Secret gatehouse-env already exists and is left untouched.' }
# Holds the sign-in hash for public routes. Created empty once; Gatehouse patches it when the owner sets a password.
$ErrorActionPreference = 'Continue'
$null = & kubectl --context $Context -n gatehouse get secret gatehouse-public-auth -o name 2>$null
$authMissing = ($LASTEXITCODE -ne 0)
$ErrorActionPreference = 'Stop'
if ($authMissing) {
    $rc = Invoke-Native 'kubectl' @('--context', $Context, '-n', 'gatehouse', 'create', 'secret', 'generic', 'gatehouse-public-auth', '--from-literal=users=')
    if ($rc -ne 0) { throw 'could not create the public sign-in secret' }
}
$ErrorActionPreference = 'Continue'   # kubectl warnings on stderr must not abort under 'Stop' (Windows PowerShell 5.1)
$manifestText | & kubectl --context $Context apply -f - 2>&1 | ForEach-Object { Write-Host ('' + $_) }
$applyRc = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
if ($applyRc -ne 0) { throw 'kubectl apply failed' }
$rc = Invoke-Native 'kubectl' @('--context', $Context, '-n', 'gatehouse', 'rollout', 'restart', 'deployment/gatehouse')
$rc = Invoke-Native 'kubectl' @('--context', $Context, '-n', 'gatehouse', 'rollout', 'status', 'deployment/gatehouse', '--timeout=240s')
if ($rc -ne 0) { throw 'the pod did not become ready: kubectl -n gatehouse describe pod -l app=gatehouse' }
Write-Host 'Gatehouse is running in namespace gatehouse (ClusterIP only).'
Write-Host 'Open it:   kubectl -n gatehouse port-forward svc/gatehouse 8787:8787   then browse http://127.0.0.1:8787'
Write-Host 'API token: kubectl -n gatehouse get secret gatehouse-env -o jsonpath="{.data.GATEHOUSE_API_TOKEN}"  (base64 encoded)'
