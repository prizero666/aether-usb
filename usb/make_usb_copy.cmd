@echo off
setlocal
cd /d "%~dp0"
rem Ventoy is already on the USB: copy Aether, Windows and the config only (no erase).
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0make_usb.ps1" -CopyOnly %*
echo.
pause
