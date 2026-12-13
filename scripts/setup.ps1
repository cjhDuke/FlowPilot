param(
    [string]$Python = "python",
    [switch]$Baseline
)
$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot/.."

Write-Host "=== Initializing FlowPilot Local Environment ===" -ForegroundColor Cyan

if (-not (Get-Command $Python -ErrorAction SilentlyContinue)) {
    throw "Python 3.12+ not found. Please install Python 3.12 or later."
}

if (-not (Test-Path ".venv")) {
    Write-Host "Creating Python virtual environment (.venv)..." -ForegroundColor Yellow
    & $Python -m venv .venv
    if ($LASTEXITCODE) { throw "Unable to create .venv" }
}

Write-Host "Installing backend dependencies from backend/requirements.txt..." -ForegroundColor Yellow
$options = @('-r', 'backend/requirements.txt')
if ($Baseline) { $options += @('-c', 'backend/requirements-s0.lock') }
& .venv\Scripts\python.exe -m pip install @options
if ($LASTEXITCODE) { throw "Dependency installation failed." }
& .venv\Scripts\python.exe -m pip check
if ($LASTEXITCODE) { throw "Dependency check failed." }

Write-Host "=== Setup Complete! ===" -ForegroundColor Green
Write-Host "Run .\scripts\dev.ps1 to start the local web studio (http://127.0.0.1:8000)." -ForegroundColor Cyan
Write-Host "Run .\scripts\build.ps1 to build the local Windows desktop app (FlowPilot.exe)." -ForegroundColor Cyan
