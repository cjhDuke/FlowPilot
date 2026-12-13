$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot/.."

if (-not (Test-Path node_modules/esbuild)) { throw 'Run npm ci before building FlowPilot.' }
node scripts/build-workbench.mjs
if ($LASTEXITCODE) { throw 'Workbench build failed.' }
Write-Host "=== Building FlowPilot Windows Desktop Launcher ===" -ForegroundColor Cyan
& "$PSScriptRoot\..\desktop\build.ps1"
Write-Host "=== Build Complete: .\FlowPilot.exe ===" -ForegroundColor Green
Write-Host "Double-click FlowPilot.exe to launch the local High-DPI desktop studio." -ForegroundColor Cyan
