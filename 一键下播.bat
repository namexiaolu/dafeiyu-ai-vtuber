@echo off
chcp 65001 >nul
setlocal
title 大肥鱼 - 一键下播
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\stop-broadcaster.ps1" %*
set "result=%errorlevel%"
if /i not "%~1"=="-DryRun" pause
exit /b %result%
