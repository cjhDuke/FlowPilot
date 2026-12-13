$ErrorActionPreference = 'Stop'
$version = '1.0.2903.40'
$cache = Join-Path $PSScriptRoot 'packages'
$lib = Join-Path $PSScriptRoot 'lib'
$project = Split-Path $PSScriptRoot -Parent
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
$icon = Join-Path $PSScriptRoot 'FlowPilot.ico'
$cscArgs = @('/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/codepage:65001', "/out:$project\FlowPilot.exe")
if (Test-Path -LiteralPath $icon) {
    $cscArgs += "/win32icon:$icon"
}
$cscArgs += @('/r:System.Windows.Forms.dll', '/r:System.Drawing.dll', "/r:$lib\Microsoft.Web.WebView2.Core.dll", "/r:$lib\Microsoft.Web.WebView2.WinForms.dll", "$PSScriptRoot\FlowPilot.cs")
& $compiler @cscArgs
if ($LASTEXITCODE -ne 0) { throw "Compiler exit: $LASTEXITCODE" }
