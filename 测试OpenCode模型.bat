@echo off
setlocal
chcp 65001 >nul
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\test-opencode.ps1" %*
set "result=%errorlevel%"
pause
exit /b %result%
