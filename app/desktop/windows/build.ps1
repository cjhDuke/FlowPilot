param(
    [string]$OutputPath
)

$ErrorActionPreference = 'Stop'
$version = '1.0.2903.40'
$appRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$packageDir = Join-Path $PSScriptRoot 'packages'
$lib = Join-Path $appRoot 'desktop\lib'
$output = if ($OutputPath) { $OutputPath } else { Join-Path $projectRoot 'FlowPilot.exe' }

New-Item -ItemType Directory -Force -Path $packageDir,$lib,(Split-Path -Parent $output) | Out-Null
$package = Join-Path $packageDir "webview2-$version.nupkg"
if (-not (Test-Path -LiteralPath $package)) {
    $url = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$version/microsoft.web.webview2.$version.nupkg"
    $download = "$package.download"
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $download
    Move-Item -LiteralPath $download -Destination $package
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [IO.Compression.ZipFile]::OpenRead($package)
try {
    foreach ($name in 'lib/net462/Microsoft.Web.WebView2.Core.dll','lib/net462/Microsoft.Web.WebView2.WinForms.dll','runtimes/win-x64/native/WebView2Loader.dll','LICENSE.txt') {
        $entry = $archive.GetEntry($name)
        if (-not $entry) { throw "NuGet package is missing $name" }
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry,(Join-Path $lib $entry.Name),$true)
    }
} finally {
    $archive.Dispose()
}

$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { throw "C# compiler not found at $compiler" }
& $compiler /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 "/out:$output" `
    /r:System.Windows.Forms.dll /r:System.Drawing.dll `
    "/r:$(Join-Path $lib 'Microsoft.Web.WebView2.Core.dll')" `
    "/r:$(Join-Path $lib 'Microsoft.Web.WebView2.WinForms.dll')" `
    (Join-Path $PSScriptRoot 'FlowPilot.cs')
if ($LASTEXITCODE -ne 0) { throw "C# compiler exited with code $LASTEXITCODE" }
Write-Output "Built $output"

