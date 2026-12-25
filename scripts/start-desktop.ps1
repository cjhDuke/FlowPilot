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
    exit 0
}

if ($needsPythonEnvironment -and -not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python 3.12 or later was not found. Install Python and add it to PATH, then run this launcher again."
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    throw "Node.js 22 or later was not found. Install Node.js and add it to PATH, then run this launcher again."
}
if (-not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) {
    throw "npm was not found. Install Node.js and add it to PATH, then run this launcher again."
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

Write-Host "Building FlowPilot..." -ForegroundColor Cyan
& (Join-Path $PSScriptRoot "build.ps1")

$executable = Join-Path $repoRoot "FlowPilot.exe"
if (-not (Test-Path -LiteralPath $executable)) {
    throw "FlowPilot.exe was not created."
}

Start-Process -FilePath $executable -WorkingDirectory $repoRoot
