@echo off
rem Double-click in Windows: installs the drivers this laptop is missing.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Drivers\install_drivers.ps1"
