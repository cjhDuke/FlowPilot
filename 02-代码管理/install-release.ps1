param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
& $Python -c "import sys,struct; assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8, 'Requires Windows Python 3.12 x64'"
if ($LASTEXITCODE -ne 0) { throw 'Requires Windows Python 3.12 x64.' }
if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
    & $Python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
}
if (-not (Test-Path -LiteralPath 'wheels')) { throw 'Offline wheels not found. Use the submission ZIP, or follow the developer README.' }
& '.\.venv\Scripts\python.exe' -m pip install --no-index --find-links wheels -r requirements-release.txt
if ($LASTEXITCODE -ne 0) { throw 'Offline installation failed.' }
Write-Output 'Ready. Double-click FlowPilot.exe in the parent directory.'
