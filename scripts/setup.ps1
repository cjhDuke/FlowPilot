param(
    [string]$Python = "python"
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
}

Write-Host "Installing backend dependencies from backend/requirements.txt..." -ForegroundColor Yellow
& .venv\Scripts\python.exe -m pip install --upgrade pip
& .venv\Scripts\pip.exe install -r backend\requirements.txt

Write-Host "=== Setup Complete! ===" -ForegroundColor Green
Write-Host "Run .\scripts\dev.ps1 to start the local web studio (http://127.0.0.1:8000)." -ForegroundColor Cyan
Write-Host "Run .\scripts\build.ps1 to build the local Windows desktop app (FlowPilot.exe)." -ForegroundColor Cyan
