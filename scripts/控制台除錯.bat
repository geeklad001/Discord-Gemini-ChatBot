@echo off
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -STA -File "%~dp0service_panel.ps1"
if "%errorlevel%"=="0" exit /b 0
chcp 65001 >nul
echo 控制台無法開啟。請保留上方錯誤訊息，確認已完整解壓縮專案。
pause
exit /b 1
