$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$exe = Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'FlowPilot.exe'
if (Get-Process FlowPilot -ErrorAction SilentlyContinue) { throw 'Close the existing FlowPilot window before this check.' }
$testDir = Join-Path $env:TEMP ("flowpilot-desktop-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testDir | Out-Null
$oldDb = $env:FLOWPILOT_DB
$oldProfile = $env:WEBVIEW2_USER_DATA_FOLDER
try {
    $env:FLOWPILOT_DB = Join-Path $testDir 'isolated.db'
    $env:WEBVIEW2_USER_DATA_FOLDER = Join-Path $testDir 'webview'
    $app = Start-Process -FilePath $exe -PassThru -WindowStyle Normal
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $heading = $null
    $condition = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty,'FlowPilot')
    while (-not $heading -and $timer.Elapsed.TotalSeconds -lt 35) {
        Start-Sleep -Milliseconds 400
        $app.Refresh()
        if ($app.HasExited) { throw "Early exit: $($app.ExitCode)" }
        if ($app.MainWindowHandle -ne 0) {
            $root = [System.Windows.Automation.AutomationElement]::FromHandle($app.MainWindowHandle)
            $heading = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants,$condition)
        }
    }
    if (-not $heading) {
        $names = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition) | ForEach-Object { $_.Current.Name }
        throw ("Web UI not ready: " + ($names -join ' | '))
    }
    $second = Start-Process -FilePath $exe -PassThru -WindowStyle Hidden
    if (-not $second.WaitForExit(4000) -or $app.HasExited) { throw 'Single instance check failed.' }
    $processes = Get-CimInstance Win32_Process -Filter "Name='python.exe'"
    $direct = @($processes | Where-Object ParentProcessId -eq $app.Id)
    $owners = @($direct.ProcessId) + @($processes | Where-Object { $_.ParentProcessId -in $direct.ProcessId } | Select-Object -ExpandProperty ProcessId)
    $endpoint = Get-NetTCPConnection -State Listen | Where-Object { $_.OwningProcess -in $owners -and $_.LocalAddress -eq '127.0.0.1' } | Select-Object -First 1
    if (-not $endpoint) { throw 'Local listener not found.' }
    $tools = Invoke-RestMethod "http://127.0.0.1:$($endpoint.LocalPort)/api/tools"
    if (-not $tools.read -or -not $tools.report) { throw 'Wrong backend.' }
    function Find-Control($property,$value) {
        $filter = New-Object System.Windows.Automation.PropertyCondition($property,$value)
        $watch = [Diagnostics.Stopwatch]::StartNew()
        do {
            $control = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants,$filter)
            if ($control) { return $control }
            Start-Sleep -Milliseconds 200
        } while ($watch.Elapsed.TotalSeconds -lt 10)
        throw "Control not found: $value"
    }
    $name = [System.Windows.Automation.AutomationElement]::NameProperty
    $setValue = [System.Windows.Automation.ValuePattern]::Pattern
    $invoke = [System.Windows.Automation.InvokePattern]::Pattern
    (Find-Control $name '项目名称').GetCurrentPattern($setValue).SetValue('Desktop smoke test')
    (Find-Control $name '新建项目').GetCurrentPattern($invoke).Invoke()
    [void](Find-Control $name '导出 JSON')
    if (-not $app.CloseMainWindow() -or -not $app.WaitForExit(10000)) { throw 'Window did not close.' }
    $timer.Restart()
    while ((Get-Process -Id $endpoint.OwningProcess -ErrorAction SilentlyContinue) -and $timer.Elapsed.TotalSeconds -lt 10) { Start-Sleep -Milliseconds 200 }
    if (Get-Process -Id $endpoint.OwningProcess -ErrorAction SilentlyContinue) { throw 'Backend still running.' }
    Write-Host "PASS: native window rendered FlowPilot, repeated launch reused instance, API on loopback port $($endpoint.LocalPort), project creation verified, backend exited on close."
} finally {
    if ($app -and -not $app.HasExited) { [void]$app.CloseMainWindow() }
    $env:FLOWPILOT_DB = $oldDb
    $env:WEBVIEW2_USER_DATA_FOLDER = $oldProfile
}
