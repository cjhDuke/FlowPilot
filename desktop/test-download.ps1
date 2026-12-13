$ErrorActionPreference = 'Stop'
$code = Split-Path $PSScriptRoot -Parent
$project = $code
$lib = Join-Path $PSScriptRoot 'lib'
if (-not (Test-Path -LiteralPath (Join-Path $project '.venv\Scripts\python.exe'))) { throw 'Isolated project venv is missing; create it before running this check.' }
$taskRoot = Join-Path $project '.s0-native'
$root = Join-Path $taskRoot ('download-' + [Guid]::NewGuid().ToString('N'))
try {
$folder = Join-Path $root 'Downloads'
New-Item -ItemType Directory -Path $folder | Out-Null
$utf8 = [Text.UTF8Encoding]::new($false)
foreach ($dll in 'Microsoft.Web.WebView2.Core','Microsoft.Web.WebView2.WinForms') {
    Copy-Item -LiteralPath (Join-Path $lib ($dll + '.dll')) -Destination $root
}
$runner = Join-Path $root 'DownloadCheck.exe'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { throw "C# compiler not found: $compiler" }
& $compiler /nologo /platform:x64 /target:exe "/out:$runner" /r:System.Windows.Forms.dll /r:System.Web.Extensions.dll "/r:$lib\Microsoft.Web.WebView2.WinForms.dll" "/r:$lib\Microsoft.Web.WebView2.Core.dll" "$PSScriptRoot\DownloadCheck.cs"
if ($LASTEXITCODE -ne 0) { throw 'Unable to compile hidden download check.' }

$info = New-Object Diagnostics.ProcessStartInfo
$info.FileName = Join-Path $project '.venv\Scripts\python.exe'
$info.Arguments = '-B -X utf8 desktop/host.py'
$info.WorkingDirectory = $project
$info.UseShellExecute = $false
$info.CreateNoWindow = $true
$info.RedirectStandardInput = $true
$info.RedirectStandardOutput = $true
$info.RedirectStandardError = $true
$info.EnvironmentVariables['FLOWPILOT_DB'] = Join-Path $root 'isolated.sqlite3'
$info.EnvironmentVariables.Remove('FLOWPILOT_PREVIEW')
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
    foreach ($kind in 'report','workflow') {
        & $runner $url $project $lib $root $folder $kind
        if ($LASTEXITCODE -ne 0) { throw "Hidden $kind download check failed." }
    }
    $next = Join-Path $folder 'workflow (1).json'
    $saved = [IO.File]::ReadAllText($next,$utf8) | ConvertFrom-Json
    if ($saved.nodes[0].params.file_id -ne $asset.id -or [IO.File]::ReadAllText($original) -ne 'keep previous file') { throw 'JSON mismatch or overwrite.' }
    $reportFiles = @(Get-ChildItem -LiteralPath $folder -Filter '*.md' -File)
    if ($reportFiles.Count -ne 1 -or [IO.File]::ReadAllText($reportFiles[0].FullName,$utf8) -ne $run.steps[-1].output) { throw 'Markdown mismatch.' }
    Write-Output 'PASS: hidden WebView2, production download handler, real JSON and Markdown files, original preserved on collision, both download events handled.'
} finally {
    try { $process.StandardInput.Close() } catch {}
    if (-not $process.WaitForExit(10000)) {
        $process.Kill()
        [void]$process.WaitForExit(5000)
        throw 'Local test server did not exit after stdin was closed; the test-owned server was stopped.'
    }
    if ($process.ExitCode -ne 0) { throw "Local test server exited with code $($process.ExitCode)." }
}
} finally {
    $fullRoot = [IO.Path]::GetFullPath($taskRoot).TrimEnd('\') + '\'
    $fullTarget = [IO.Path]::GetFullPath($root)
    if ($fullTarget.StartsWith($fullRoot,[StringComparison]::OrdinalIgnoreCase) -and (Split-Path $fullTarget -Leaf) -match '^download-[0-9a-f]{32}$' -and (Test-Path -LiteralPath $fullTarget)) {
        $cleanupWatch = [Diagnostics.Stopwatch]::StartNew()
        do {
            try { Remove-Item -LiteralPath $fullTarget -Recurse -Force -ErrorAction Stop; break }
            catch {
                if ($cleanupWatch.Elapsed.TotalSeconds -ge 15) { Write-Warning "Could not remove this run's temporary folder (a WebView2 child may still hold it): $fullTarget"; break }
                Start-Sleep -Milliseconds 500
            }
        } while ($cleanupWatch.Elapsed.TotalSeconds -lt 15)
    }
}
