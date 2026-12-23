$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot/.."

$running = Get-Process -Name "FlowPilot" -ErrorAction SilentlyContinue
if ($running) {
    throw "请先关闭正在运行的 FlowPilot，再重新执行重建。"
}

$host.UI.RawUI.WindowTitle = "FlowPilot 快速重建"
$watch = [Diagnostics.Stopwatch]::StartNew()
Write-Host "=== 正在快速重建 FlowPilot.exe ===" -ForegroundColor Cyan
try {
    & "$PSScriptRoot\build.ps1"
    $watch.Stop()
    Write-Host ("重建成功，用时 {0:N1} 秒。" -f $watch.Elapsed.TotalSeconds) -ForegroundColor Green
} catch {
    $watch.Stop()
    Write-Host "=== 重建失败 ===" -ForegroundColor Red
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
