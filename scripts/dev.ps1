param(
    [int]$Port = 8000
)
$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot/.."

if (-not (Test-Path ".venv\Scripts\uvicorn.exe")) {
    Write-Host "Virtual environment not initialized. Running scripts/setup.ps1..." -ForegroundColor Yellow
    & "$PSScriptRoot\setup.ps1"
}

Write-Host "=== Starting FlowPilot Local Studio ===" -ForegroundColor Cyan
Write-Host "Local Host URL: http://127.0.0.1:$Port/" -ForegroundColor Green
Write-Host "Task preview: npm run build, then open http://127.0.0.1:$Port/workbench/" -ForegroundColor Yellow
Write-Host "Press Ctrl+C to stop." -ForegroundColor Yellow

& .venv\Scripts\uvicorn.exe main:app_factory --factory --app-dir backend --reload --reload-dir backend --host 127.0.0.1 --port $Port
