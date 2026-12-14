param([switch]$Changes)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Push-Location $root
try {
    if (Get-Process FlowPilot -ErrorAction SilentlyContinue) { throw 'Close FlowPilot before opening the preview.' }
    if (-not (Test-Path .venv/Scripts/python.exe)) { throw 'Run scripts/setup.ps1 first.' }
    if (-not (Test-Path node_modules/esbuild)) { throw 'Run npm ci first.' }
    if (-not (Test-Path FlowPilot.exe)) {
        & ./scripts/build.ps1
    } else {
        node scripts/build-workbench.mjs
        if ($LASTEXITCODE) { throw 'Preview build failed.' }
    }
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = Join-Path $root 'FlowPilot.exe'
    $info.WorkingDirectory = $root
    $info.UseShellExecute = $false
    $info.EnvironmentVariables['FLOWPILOT_PREVIEW'] = '1'
    if ($Changes) {
        $info.EnvironmentVariables['FLOWPILOT_CHANGES'] = '1'
        Write-Host 'Edits enabled. Accepted branches are real. Confirmed Agent requests may incur charges.'
    }
    $info.EnvironmentVariables['FLOWPILOT_DB'] = Join-Path $root 'data/preview/flowpilot.sqlite3'
    $info.EnvironmentVariables['WEBVIEW2_USER_DATA_FOLDER'] = Join-Path $root 'data/preview/webview'
    [void][Diagnostics.Process]::Start($info)
} finally {
    Pop-Location
}
