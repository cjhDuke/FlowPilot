param(
    [int]$Port = 0,
    [string]$Database = "",
    [switch]$CliSamples,
    [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $repoRoot

function Get-FreeTcpPort {
    $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 0)
    try {
        $listener.Start()
        return ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
    } finally {
        $listener.Stop()
    }
}

if ($Port -lt 0 -or $Port -gt 65535) {
    throw "Port must be between 1 and 65535."
}

if (-not $DryRun -and -not (Test-Path ".venv\Scripts\uvicorn.exe")) {
    Write-Host "Virtual environment not initialized. Running scripts/setup.ps1..." -ForegroundColor Yellow
    & "$PSScriptRoot\setup.ps1"
}

$python = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}
$resolverArgs = @((Join-Path $repoRoot "backend\runtime_isolation.py"), "--json")
if ($CliSamples) {
    if ($Database) { throw 'CLI samples require a new isolated database.' }
    $Database = Join-Path $repoRoot ("data\worktrees\cli-samples-" + [guid]::NewGuid().ToString('N') + ".sqlite3")
}
if (-not [string]::IsNullOrWhiteSpace($Database)) {
    $resolverArgs += @("--database", $Database)
}
$previousErrorAction = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    $resolverOutput = & $python @resolverArgs 2>&1
    $resolverExit = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $previousErrorAction
}
if ($resolverExit -ne 0) {
    $message = ($resolverOutput | ForEach-Object { $_.ToString() } | Out-String).Trim()
    throw "Refusing to start FlowPilot: $message"
}
$resolved = ($resolverOutput | Out-String) | ConvertFrom-Json
$dbPath = [string]$resolved.database
$isLinked = [bool]$resolved.linked

if ($Port -eq 0) {
    if ($isLinked) {
        $Port = Get-FreeTcpPort
    } else {
        $Port = 8000
    }
}

$mode = if ($isLinked) { "linked worktree" } else { "main checkout" }
Write-Host "=== Starting FlowPilot Local Studio ($mode) ===" -ForegroundColor Cyan
Write-Host "Database: $dbPath" -ForegroundColor Green
Write-Host "Local Host URL: http://127.0.0.1:$Port/" -ForegroundColor Green

if ($DryRun) {
    Write-Output "LINKED=$isLinked"
    Write-Output "PORT=$Port"
    Write-Output "DATABASE=$dbPath"
    exit 0
}

$dbParent = Split-Path -Parent $dbPath
if ($dbParent -and -not (Test-Path $dbParent)) {
    New-Item -ItemType Directory -Force -Path $dbParent | Out-Null
}
$env:FLOWPILOT_DB = $dbPath
if ($CliSamples) {
    $env:FLOWPILOT_GITHUB_AUTO_SYNC = "0"
    & $python -I -B -X utf8 (Join-Path $PSScriptRoot 'cli_samples.py') --seed $dbPath
    if ($LASTEXITCODE) { throw 'Could not initialize isolated CLI samples.' }
}

Write-Host "Task preview: npm run build, then open http://127.0.0.1:$Port/workbench/" -ForegroundColor Yellow
Write-Host "Press Ctrl+C to stop." -ForegroundColor Yellow

& .venv\Scripts\uvicorn.exe main:app_factory --factory --app-dir backend --reload --reload-dir backend --host 127.0.0.1 --port $Port
