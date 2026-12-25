$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot/.."

$host.UI.RawUI.WindowTitle = "FlowPilot 快速重建"
$watch = [Diagnostics.Stopwatch]::StartNew()
Write-Host "=== 正在快速重建 FlowPilot.exe ===" -ForegroundColor Cyan
if (Get-Process -Name "FlowPilot" -ErrorAction SilentlyContinue) {
    Write-Host "FlowPilot 正在运行：当前窗口保持打开，新程序将在下次启动时生效。" -ForegroundColor Yellow
}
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
