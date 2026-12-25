@echo off
setlocal
cd /d "%~dp0"
if errorlevel 1 exit /b 1

where powershell.exe >nul 2>nul
if errorlevel 1 (
    echo Windows PowerShell was not found.
    pause
    exit /b 1
)

if defined FLOWPILOT_LAUNCHER_CHECK_ONLY (
    powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-desktop.ps1" -CheckOnly
) else (
    powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-desktop.ps1"
)
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo FlowPilot could not be started. Review the error above.
    pause
)
exit /b %EXIT_CODE%
