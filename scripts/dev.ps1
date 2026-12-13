$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot/.."

if (-not (Test-Path ".venv")) {
    Write-Host "检测到未初始化虚拟环境，正在自动执行 setup.ps1..." -ForegroundColor Yellow
    & "$PSScriptRoot/setup.ps1"
}

Write-Host "=== 启动 FlowPilot 本地单机开发服务 ===" -ForegroundColor Cyan
Write-Host "后端地址: http://127.0.0.1:8000" -ForegroundColor Green
Write-Host "前端工作台: http://127.0.0.1:5173" -ForegroundColor Green
Write-Host "提示: 按 Ctrl+C 可随时停止服务。" -ForegroundColor Yellow

$backendJob = Start-Job -ScriptBlock {
    param($root)
    Set-Location $root
    & .venv/Scripts/uvicorn main:app_factory --factory --app-dir backend --reload --host 127.0.0.1 --port 8000
} -ArgumentList (Get-Location).Path

try {
    Set-Location "frontend"
    & pnpm dev
}
finally {
    Write-Host "正在关闭后端服务..." -ForegroundColor Yellow
    Stop-Job $backendJob
    Remove-Job $backendJob
}
