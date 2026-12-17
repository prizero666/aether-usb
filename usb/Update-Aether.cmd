@echo off
setlocal
rem Double-click on the Aether USB (any Windows PC with internet) to get the latest Aether.
cd /d "%~dp0"
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0update_aether.ps1" %*
echo.
pause
