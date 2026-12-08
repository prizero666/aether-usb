@echo off
setlocal
cd /d "%~dp0"
python app\aether_diag.py --demo --no-gui --out demo_reports
if errorlevel 1 goto :err
start "" "demo_reports"
goto :eof
:err
echo.
echo Demo failed. Make sure Python 3 is installed.
pause
