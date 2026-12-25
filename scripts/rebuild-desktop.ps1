param(
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location -LiteralPath $repoRoot

$python = Join-Path $repoRoot ".venv\Scripts\python.exe"
$needsPythonEnvironment = -not (Test-Path -LiteralPath $python)
$needsNodeDependencies = -not (Test-Path -LiteralPath (Join-Path $repoRoot "node_modules\esbuild"))

if ($CheckOnly) {
    Write-Output "ROOT=$repoRoot"
    Write-Output "WILL_SETUP_PYTHON=$needsPythonEnvironment"
    Write-Output "WILL_INSTALL_NODE=$needsNodeDependencies"
    Write-Output "WILL_BUILD=True"
    Write-Output "WILL_LAUNCH=False"
    exit 0
}

if ($needsPythonEnvironment -and -not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python 3.12 or later was not found. Install Python and add it to PATH, then rebuild again."
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    throw "Node.js 22 or later was not found. Install Node.js and add it to PATH, then rebuild again."
}
if ($needsNodeDependencies -and -not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) {
    throw "npm was not found. Install Node.js and add it to PATH, then rebuild again."
}

$running = @(Get-Process -Name FlowPilot -ErrorAction SilentlyContinue)
if ($running.Count -gt 0) {
    Write-Host "FlowPilot is running. The current window stays open; the rebuilt executable takes effect next time it starts." -ForegroundColor Yellow
}

if ($needsPythonEnvironment) {
    Write-Host "Initializing the Python environment..." -ForegroundColor Yellow
    & (Join-Path $PSScriptRoot "setup.ps1")
}
if ($needsNodeDependencies) {
    Write-Host "Installing Node.js dependencies..." -ForegroundColor Yellow
    & npm.cmd ci
    if ($LASTEXITCODE -ne 0) { throw "Node.js dependency installation failed." }
}

$executable = Join-Path $repoRoot "FlowPilot.exe"
$previousWriteTime = if (Test-Path -LiteralPath $executable) {
    (Get-Item -LiteralPath $executable).LastWriteTimeUtc
} else {
    $null
}

if ($null -ne $previousWriteTime) {
    Write-Host "Rebuilding existing FlowPilot.exe..." -ForegroundColor Cyan
} else {
    Write-Host "Building FlowPilot.exe..." -ForegroundColor Cyan
}
& (Join-Path $PSScriptRoot "build.ps1")

if (-not (Test-Path -LiteralPath $executable)) {
    throw "FlowPilot.exe was not created."
}
if ($null -ne $previousWriteTime -and (Get-Item -LiteralPath $executable).LastWriteTimeUtc -le $previousWriteTime) {
    throw "FlowPilot.exe was not rebuilt. Close any running FlowPilot process and try again."
}

Write-Host "Build complete: $executable" -ForegroundColor Green
