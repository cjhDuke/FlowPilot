$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $root

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    throw 'Run scripts/setup.ps1 to prepare the Python environment.'
}

$dbDir = Join-Path $root 'data\worktrees'
New-Item -ItemType Directory -Force -Path $dbDir | Out-Null
$dbPath = Join-Path $dbDir 'log-export-demo.sqlite3'
$previousDb = $env:FLOWPILOT_DB
$previousSamples = $env:FLOWPILOT_LOG_SAMPLES

try {
    $env:FLOWPILOT_DB = $dbPath
    $env:FLOWPILOT_LOG_SAMPLES = '1'
    Write-Host 'Masked log export demo uses an isolated database:' -ForegroundColor Cyan
    Write-Host "  $dbPath" -ForegroundColor Green
    Write-Host 'Open the URL printed below, then click the log-export entry in the bottom-left sidebar.' -ForegroundColor Yellow
    & $python (Join-Path $root 'desktop\host.py')
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
} finally {
    if ($null -eq $previousDb) {
        [Environment]::SetEnvironmentVariable('FLOWPILOT_DB', $null, 'Process')
    } else {
        $env:FLOWPILOT_DB = $previousDb
    }
    if ($null -eq $previousSamples) {
        [Environment]::SetEnvironmentVariable('FLOWPILOT_LOG_SAMPLES', $null, 'Process')
    } else {
        $env:FLOWPILOT_LOG_SAMPLES = $previousSamples
    }
}
