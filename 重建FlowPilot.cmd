@echo off
setlocal
title FlowPilot Rebuild
cd /d "%~dp0"
if errorlevel 1 exit /b 1

where powershell.exe >nul 2>nul
if errorlevel 1 (
    echo Windows PowerShell was not found.
    pause
    exit /b 1
)

if defined FLOWPILOT_REBUILD_CHECK_ONLY (
    powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\rebuild-desktop.ps1" -CheckOnly
) else (
    powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\rebuild-desktop.ps1"
)
set "EXIT_CODE=%ERRORLEVEL%"
if defined FLOWPILOT_REBUILD_CHECK_ONLY exit /b %EXIT_CODE%
echo.
if not "%EXIT_CODE%"=="0" (
    echo FlowPilot rebuild failed. Review the error above.
) else (
    echo FlowPilot rebuild completed.
)
pause
exit /b %EXIT_CODE%
