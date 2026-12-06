@echo off
chcp 65001 >nul
setlocal
title AI虚拟主播 - 一键启动
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\start-broadcaster.ps1"
set "result=%errorlevel%"
pause
exit /b %result%
