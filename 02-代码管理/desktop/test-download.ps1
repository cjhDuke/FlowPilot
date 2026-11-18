$ErrorActionPreference = 'Stop'
$code = Split-Path $PSScriptRoot -Parent
$project = Split-Path $code -Parent
$lib = Join-Path $PSScriptRoot 'lib'
$root = Join-Path $env:TEMP ('flowpilot-download-' + [Guid]::NewGuid().ToString('N'))
$folder = Join-Path $root 'Downloads'
New-Item -ItemType Directory -Path $folder | Out-Null
$utf8 = [Text.UTF8Encoding]::new($false)
foreach ($dll in 'Microsoft.Web.WebView2.Core','Microsoft.Web.WebView2.WinForms') {
    Copy-Item -LiteralPath (Join-Path $lib ($dll + '.dll')) -Destination $root
}
$runner = Join-Path $root 'DownloadCheck.exe'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $compiler /nologo /platform:x64 /target:exe "/out:$runner" /r:System.Windows.Forms.dll /r:System.Web.Extensions.dll "/r:$lib\Microsoft.Web.WebView2.WinForms.dll" "/r:$lib\Microsoft.Web.WebView2.Core.dll" "$PSScriptRoot\DownloadCheck.cs"
if ($LASTEXITCODE -ne 0) { throw 'Unable to compile hidden download check.' }

$info = New-Object Diagnostics.ProcessStartInfo
$info.FileName = Join-Path $code '.venv\Scripts\python.exe'
$info.Arguments = '-B -X utf8 desktop/host.py'
$info.WorkingDirectory = $code
$info.UseShellExecute = $false
$info.CreateNoWindow = $true
$info.RedirectStandardInput = $true
$info.RedirectStandardOutput = $true
$info.RedirectStandardError = $true
$info.EnvironmentVariables['FLOWPILOT_DB'] = Join-Path $root 'isolated.sqlite3'
$process = [Diagnostics.Process]::Start($info)
try {
    $line = $process.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(15000) -or -not $line.Result) { throw 'No local service address.' }
    $url = $line.Result.TrimEnd('/')
    $item = Invoke-RestMethod "$url/api/projects" -Method Post -ContentType 'application/json' -Body '{"name":"download check"}'
    $api = "$url/api/projects/$($item.id)"
    $asset = Invoke-RestMethod "$api/files?name=sample.txt" -Method Post -Body ($utf8.GetBytes('original content')) -ContentType application/octet-stream
    $graph = @{version=1;nodes=@(@{id='read1';tool='read';params=@{file_id=$asset.id}},@{id='report1';tool='report';params=@{title='Download check'}});edges=@(@{source='read1';target='report1'})}
    $null = Invoke-RestMethod "$api/workflow" -Method Put -ContentType 'application/json' -Body ($graph | ConvertTo-Json -Depth 10)
    $run = Invoke-RestMethod "$api/runs" -Method Post -ContentType 'application/json' -Body (@{confirmed=$true;workflow=$graph} | ConvertTo-Json -Depth 10)
    if ($run.status -ne 'SUCCESS') { throw 'Fixture run failed.' }
    $original = Join-Path $folder 'workflow.json'
    [IO.File]::WriteAllText($original,'keep previous file',$utf8)
    foreach ($kind in 'workflow','report') {
        & $runner $url $project $lib $root $folder $kind
        if ($LASTEXITCODE -ne 0) { throw "Hidden $kind download check failed." }
    }
    $next = Join-Path $folder 'workflow (1).json'
    $saved = [IO.File]::ReadAllText($next,$utf8) | ConvertFrom-Json
    if ($saved.nodes[0].params.file_id -ne $asset.id -or [IO.File]::ReadAllText($original) -ne 'keep previous file') { throw 'JSON mismatch or overwrite.' }
    $report = Join-Path $folder 'report.md'
    if ([IO.File]::ReadAllText($report,$utf8) -ne $run.steps[-1].output) { throw 'Markdown mismatch.' }
    Write-Output 'PASS: hidden WebView2, production download handler, real JSON and Markdown files, original preserved on collision, both download events handled.'
} finally {
    $process.StandardInput.Close()
    if (-not $process.WaitForExit(10000)) { throw 'Local test server did not exit.' }
}
