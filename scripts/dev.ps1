param(
    [int]$Port = 0,
    [switch]$PlanSample,
    [string]$Database = "",
    [switch]$CliSamples,
    [switch]$UiMotionSamples,
    [switch]$CollabSamples,
    [string]$GithubSyncDemo = "",
    [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $repoRoot

$demoMode = $GithubSyncDemo.Trim().ToLowerInvariant()
if ($demoMode -and $demoMode -notin @("restore", "error")) {
    throw "GithubSyncDemo 仅支持 restore 或 error。"
}
$demoRoot = Join-Path $repoRoot ".trash\github-sync-demo-$demoMode"
if ($demoMode -and [string]::IsNullOrWhiteSpace($Database)) {
    $Database = Join-Path $demoRoot "flowpilot.sqlite3"
}

function Get-FreeTcpPort {
    $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 0)
    try {
        $listener.Start()
        return ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
    } finally {
        $listener.Stop()
    }
}

if ($Port -lt 0 -or $Port -gt 65535) {
    throw "Port must be between 1 and 65535."
}

if (-not $DryRun -and -not (Test-Path ".venv\Scripts\uvicorn.exe")) {
    Write-Host "Virtual environment not initialized. Running scripts/setup.ps1..." -ForegroundColor Yellow
    & "$PSScriptRoot\setup.ps1"
}

$python = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    $python = "python"
}
$resolverArgs = @((Join-Path $repoRoot "backend\runtime_isolation.py"), "--json")
if ($PlanSample) {
    if ($Database) { throw "Sample mode requires its own empty database." }
    $Database = Join-Path $repoRoot ("data\worktrees\sample-" + [guid]::NewGuid().ToString("N") + ".sqlite3")
}
if ($CliSamples) {
    if ($Database) { throw 'CLI samples require a new isolated database.' }
    $Database = Join-Path $repoRoot ("data\worktrees\cli-samples-" + [guid]::NewGuid().ToString('N') + ".sqlite3")
}
if ($UiMotionSamples) {
    if ($Database) { throw 'UI motion samples require a new isolated database.' }
    $Database = Join-Path $repoRoot ("data\worktrees\ui-motion-samples-" + [guid]::NewGuid().ToString('N') + ".sqlite3")
}
if ($CollabSamples) {
    if ($Database) { throw '协作工作台样例需要新的隔离数据库。' }
    $Database = Join-Path $repoRoot ("data\worktrees\collab-samples-" + [guid]::NewGuid().ToString('N') + ".sqlite3")
}
if (-not [string]::IsNullOrWhiteSpace($Database)) {
    $resolverArgs += @("--database", $Database)
}
$previousErrorAction = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    $resolverOutput = & $python @resolverArgs 2>&1
    $resolverExit = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $previousErrorAction
}
if ($resolverExit -ne 0) {
    $message = ($resolverOutput | ForEach-Object { $_.ToString() } | Out-String).Trim()
    throw "Refusing to start FlowPilot: $message"
}
$resolved = ($resolverOutput | Out-String) | ConvertFrom-Json
$dbPath = [string]$resolved.database
$isLinked = [bool]$resolved.linked

if ($Port -eq 0) {
    if ($isLinked) {
        $Port = Get-FreeTcpPort
    } else {
        $Port = 8000
    }
}

$mode = if ($isLinked) { "linked worktree" } else { "main checkout" }
Write-Host "=== Starting FlowPilot Local Studio ($mode) ===" -ForegroundColor Cyan
Write-Host "Database: $dbPath" -ForegroundColor Green
if ($demoMode) {
    Write-Host "GitHub 同步验收样例: $demoMode（独立数据库，自动同步已关闭）" -ForegroundColor Magenta
}
Write-Host "Local Host URL: http://127.0.0.1:$Port/" -ForegroundColor Green

if ($DryRun) {
    Write-Output "LINKED=$isLinked"
    Write-Output "PORT=$Port"
    Write-Output "DATABASE=$dbPath"
    exit 0
}

$dbParent = Split-Path -Parent $dbPath
if ($dbParent -and -not (Test-Path $dbParent)) {
    New-Item -ItemType Directory -Force -Path $dbParent | Out-Null
}
if ($PlanSample) {
    $env:FLOWPILOT_GITHUB_AUTO_SYNC = "0"
    & $python -B scripts\sample_plan.py $dbPath
    if ($LASTEXITCODE -ne 0) { throw "Could not prepare the isolated sample plan." }
}
$env:FLOWPILOT_DB = $dbPath
if ($CliSamples) {
    $env:FLOWPILOT_GITHUB_AUTO_SYNC = "0"
    & $python -I -B -X utf8 (Join-Path $PSScriptRoot 'cli_samples.py') --seed $dbPath
    if ($LASTEXITCODE) { throw 'Could not initialize isolated CLI samples.' }
}
if ($UiMotionSamples) {
    $env:FLOWPILOT_GITHUB_AUTO_SYNC = "0"
    & $python -B -X utf8 (Join-Path $PSScriptRoot 'ui_motion_samples.py') --seed $dbPath
    if ($LASTEXITCODE) { throw 'Could not initialize isolated UI motion samples.' }
    Write-Host "UI 动效验收样例：已写入合成需求、主 Agent、子任务与冲突会话（隔离数据库）。" -ForegroundColor Magenta
}
if ($CollabSamples) {
    $env:FLOWPILOT_GITHUB_AUTO_SYNC = "0"
    Write-Host "协作工作台验收样例：待办 / 待合并 / 失败 / 冲突 / 已完成 / 空闲（独立数据库）" -ForegroundColor Magenta
    & $python -I -B -X utf8 (Join-Path $PSScriptRoot 'collab_samples.py') --seed $dbPath
    if ($LASTEXITCODE) { throw 'Could not initialize isolated collaboration workbench samples.' }
}
if ($demoMode) {
    $env:FLOWPILOT_GITHUB_SYNC_DEMO = $demoMode
    $env:FLOWPILOT_GITHUB_AUTO_SYNC = "0"
    $env:FLOWPILOT_REQUIREMENT_ATTACHMENT_DIR = Join-Path $demoRoot "attachments"
}

Write-Host "Task preview: npm run build, then open http://127.0.0.1:$Port/workbench/" -ForegroundColor Yellow
Write-Host "Press Ctrl+C to stop." -ForegroundColor Yellow

& .venv\Scripts\uvicorn.exe main:app_factory --factory --app-dir backend --reload --reload-dir backend --host 127.0.0.1 --port $Port
