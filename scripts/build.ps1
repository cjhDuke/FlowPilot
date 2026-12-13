$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot/.."

if (-not (Test-Path ".venv")) {
    & "$PSScriptRoot/setup.ps1"
}

Write-Host "=== 正在构建前端静态资源 ===" -ForegroundColor Cyan
Set-Location "frontend"
& pnpm build
Set-Location ".."

Write-Host "=== 前端构建完成 (输出至 frontend/dist) ===" -ForegroundColor Green
Write-Host "提示: 您可以运行后端或桌面端直接加载该静态页面。" -ForegroundColor Cyan
