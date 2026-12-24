@echo off
setlocal
chcp 65001 >nul
powershell.exe -NoLogo -NoProfile -File "%~dp0services.ps1" -Action Terminal -Service main %*
if errorlevel 1 (
    pause
    exit /b 1
)
