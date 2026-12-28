$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$exe = Join-Path $project 'FlowPilot.exe'
if (-not (Test-Path -LiteralPath $exe)) { throw "Desktop executable not found: $exe. Run desktop/build.ps1 first." }
if (Get-Process FlowPilot -ErrorAction SilentlyContinue) { throw 'An existing FlowPilot process is running; close it yourself before the isolated desktop check.' }
$taskRoot = Join-Path $project '.s0-native'
$testDir = Join-Path $taskRoot ('smoke-' + [Guid]::NewGuid().ToString('N'))
$dbPath = Join-Path $testDir 'isolated.sqlite3'
New-Item -ItemType Directory -Path $testDir | Out-Null
$app = $null
try {
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $exe
    $info.WorkingDirectory = $project
    $info.UseShellExecute = $false
    $info.EnvironmentVariables['FLOWPILOT_DB'] = $dbPath
    $info.EnvironmentVariables['WEBVIEW2_USER_DATA_FOLDER'] = Join-Path $testDir 'webview'
    $info.EnvironmentVariables.Remove('FLOWPILOT_PREVIEW')
    $info.EnvironmentVariables['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = '--remote-debugging-port=0 --remote-debugging-address=127.0.0.1'
    $app = [Diagnostics.Process]::Start($info)
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $portFile = Join-Path $testDir 'webview/EBWebView/DevToolsActivePort'
    while (-not (Test-Path -LiteralPath $portFile)) {
        if ($app.HasExited -or $timer.Elapsed.TotalSeconds -gt 40) { throw 'Isolated WebView2 did not start.' }
        Start-Sleep -Milliseconds 250
    }
    $debugPort = [int](Get-Content -LiteralPath $portFile -First 1)
    $apiPort = & node (Join-Path $PSScriptRoot 'check-window.cjs') $debugPort
    if ($LASTEXITCODE -or $apiPort -notmatch '^\d+$') { throw 'Window and API check failed.' }
    $secondInfo = New-Object Diagnostics.ProcessStartInfo
    $secondInfo.FileName = $exe
    $secondInfo.WorkingDirectory = $project
    $secondInfo.UseShellExecute = $false
    $secondInfo.CreateNoWindow = $true
    $second = [Diagnostics.Process]::Start($secondInfo)
    if (-not $second.WaitForExit(5000) -or $app.HasExited) { throw 'Single-instance launch did not return while the original window remained active.' }
    if (-not $app.CloseMainWindow() -or -not $app.WaitForExit(15000)) { throw 'Test desktop window did not close cleanly.' }
    $timer.Restart()
    do {
        $client = New-Object Net.Sockets.TcpClient
        try { $client.Connect('127.0.0.1', [int]$apiPort) }
        catch [Net.Sockets.SocketException] { break }
        finally { $client.Dispose() }
        if ($timer.Elapsed.TotalSeconds -gt 10) { throw 'Isolated server is still listening.' }
        Start-Sleep -Milliseconds 250
    } while ($true)
    if (Test-Path -LiteralPath ($dbPath + '.instance.json')) { throw 'Isolated server left a stale instance record.' }
    Write-Host 'PASS: native WebView2 UI, project creation, local API, single instance and server shutdown.'
} finally {
    if ($app) {
        $app.Refresh()
        if (-not $app.HasExited) { [void]$app.CloseMainWindow(); [void]$app.WaitForExit(10000) }
    }
    $fullRoot = [IO.Path]::GetFullPath($taskRoot).TrimEnd('\') + '\'
    $fullTarget = [IO.Path]::GetFullPath($testDir)
    if ($fullTarget.StartsWith($fullRoot,[StringComparison]::OrdinalIgnoreCase) -and (Split-Path $fullTarget -Leaf) -match '^smoke-[0-9a-f]{32}$' -and (Test-Path -LiteralPath $fullTarget)) {
        # WebView2 releases its Crashpad files after the host has exited.
        for ($retry = 0; $retry -lt 30; $retry++) {
            try {
                Remove-Item -LiteralPath $fullTarget -Recurse -Force -ErrorAction Stop
                break
            } catch {
                if ($retry -eq 29) { throw }
                Start-Sleep -Milliseconds 500
            }
        }
    }
}
