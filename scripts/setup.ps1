param(
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
Write-Host "=== 正在初始化 FlowPilot 开发环境 ===" -ForegroundColor Cyan

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "未找到 Python，请先安装 Python 3.12+"
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    throw "未找到 Node.js，请先安装 Node.js LTS"
}
if (-not (Get-Command pnpm -ErrorAction SilentlyContinue)) {
    Write-Host "正在全局安装 pnpm..." -ForegroundColor Yellow
    npm install -g pnpm
}

# 1. 后端虚拟环境
Set-Location "$PSScriptRoot/.."
if (-not (Test-Path ".venv")) {
    Write-Host "正在创建 Python 虚拟环境 (.venv)..." -ForegroundColor Yellow
    & python -m venv .venv
}
Write-Host "正在安装后端依赖..." -ForegroundColor Yellow
& .venv/Scripts/python -m pip install --upgrade pip
& .venv/Scripts/pip install -r backend/requirements.txt

# 2. 前端依赖
Write-Host "正在安装前端依赖..." -ForegroundColor Yellow
Set-Location "frontend"
& pnpm install
Set-Location ".."

Write-Host "=== 环境初始化完成！===" -ForegroundColor Green
Write-Host "可运行 .\scripts\dev.ps1 启动前后端服务。" -ForegroundColor Cyan
