@echo off
setlocal
chcp 65001 >nul
powershell.exe -NoLogo -NoProfile -File "%~dp0services.ps1" -Action Terminal -Service community %*
if errorlevel 1 (
    pause
    exit /b 1
)
