$ErrorActionPreference = 'Stop'
$version = '1.0.2903.40'
$cache = Join-Path $PSScriptRoot 'packages'
$lib = Join-Path $PSScriptRoot 'lib'
$project = Split-Path $PSScriptRoot -Parent
$source = Join-Path $PSScriptRoot 'FlowPilot.cs'
$output = Join-Path $project 'FlowPilot.exe'
$requiredDlls = @(
    (Join-Path $lib 'Microsoft.Web.WebView2.Core.dll'),
    (Join-Path $lib 'Microsoft.Web.WebView2.WinForms.dll'),
    (Join-Path $lib 'WebView2Loader.dll')
)
$missingDll = $requiredDlls | Where-Object { -not (Test-Path -LiteralPath $_) }
if ($missingDll) {
    New-Item -ItemType Directory -Force -Path $cache,$lib | Out-Null
    $package = Join-Path $cache "webview2-$version.nupkg"
    if (-not (Test-Path -LiteralPath $package)) {
        $url = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$version/microsoft.web.webview2.$version.nupkg"
        Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile "$package.download"
        Move-Item -LiteralPath "$package.download" -Destination $package
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($package)
    try {
        foreach ($name in 'lib/net462/Microsoft.Web.WebView2.Core.dll','lib/net462/Microsoft.Web.WebView2.WinForms.dll','runtimes/win-x64/native/WebView2Loader.dll','LICENSE.txt') {
            $entry = $zip.GetEntry($name)
            if (-not $entry) { throw "Missing in SDK package: $name" }
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry,(Join-Path $lib $entry.Name),$true)
        }
    } finally { $zip.Dispose() }
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$missing = @($requiredDlls | Where-Object { -not (Test-Path -LiteralPath $_) })
if ($missing.Count) { throw "WebView2 build dependencies are missing: $($missing -join ', ')" }
if (-not (Test-Path -LiteralPath $compiler)) { throw "C# compiler not found: $compiler" }
if (-not (Test-Path -LiteralPath $source)) { throw "Desktop source not found: $source" }
$icon = Join-Path $PSScriptRoot 'FlowPilot.ico'
$stagedOutput = Join-Path $project ('.FlowPilot-' + [Guid]::NewGuid().ToString('N') + '.exe')
$backupDirectory = Join-Path $project 'data\.desktop-build'
$productVersion = (Get-Content -LiteralPath (Join-Path $project 'VERSION') -Raw).Trim()
if ($productVersion -notmatch '^\d+\.\d+\.\d+$') { throw 'Expected a numeric product version in VERSION.' }
$versionSource = [IO.Path]::ChangeExtension($stagedOutput, '.cs')
$cscArgs = @('/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/codepage:65001', "/out:$stagedOutput")
if (Test-Path -LiteralPath $icon) {
    $cscArgs += "/win32icon:$icon"
}
$cscArgs += @('/r:System.Windows.Forms.dll', '/r:System.Drawing.dll', "/r:$lib\Microsoft.Web.WebView2.Core.dll", "/r:$lib\Microsoft.Web.WebView2.WinForms.dll", $source)
try {
    $attributes = @"
[assembly: System.Reflection.AssemblyVersion("$productVersion.0")]
[assembly: System.Reflection.AssemblyInformationalVersion("$productVersion")]
"@
    [IO.File]::WriteAllText($versionSource, $attributes)
    & $compiler @cscArgs $versionSource
    if ($LASTEXITCODE -ne 0) { throw "Compiler exit: $LASTEXITCODE" }
    $backupOutput = $null
    if (Test-Path -LiteralPath $output) {
        New-Item -ItemType Directory -Path $backupDirectory -Force | Out-Null
        Get-ChildItem -LiteralPath $backupDirectory -Filter 'FlowPilot-*.exe' -File | ForEach-Object {
            try { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction Stop } catch { }
        }
        $backupOutput = Join-Path $backupDirectory ('FlowPilot-' + [Guid]::NewGuid().ToString('N') + '.exe')
        try {
            Move-Item -LiteralPath $output -Destination $backupOutput -ErrorAction Stop
        } catch {
            throw "Unable to replace FlowPilot.exe. Close any process using it in an unsupported way and try again: $($_.Exception.Message)"
        }
        try {
            Move-Item -LiteralPath $stagedOutput -Destination $output -ErrorAction Stop
        } catch {
            if (-not (Test-Path -LiteralPath $output) -and (Test-Path -LiteralPath $backupOutput)) {
                Move-Item -LiteralPath $backupOutput -Destination $output -ErrorAction SilentlyContinue
            }
            throw
        }
        try { Remove-Item -LiteralPath $backupOutput -Force -ErrorAction Stop } catch { }
    } else {
        Move-Item -LiteralPath $stagedOutput -Destination $output -ErrorAction Stop
    }
    Write-Host "Built: $output"
} finally {
    if (Test-Path -LiteralPath $versionSource) { Remove-Item -LiteralPath $versionSource -Force }
    $fullProject = [IO.Path]::GetFullPath($project).TrimEnd('\') + '\'
    $fullStaged = [IO.Path]::GetFullPath($stagedOutput)
    if ($fullStaged.StartsWith($fullProject,[StringComparison]::OrdinalIgnoreCase) -and (Split-Path $fullStaged -Parent) -eq $project -and (Split-Path $fullStaged -Leaf) -match '^\.FlowPilot-[0-9a-f]{32}\.exe$' -and (Test-Path -LiteralPath $fullStaged)) {
        Remove-Item -LiteralPath $fullStaged -Force
    }
}
