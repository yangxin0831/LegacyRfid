@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Process an existing raw LegacyRfid TSV with MATLAB-style phase-hop correction ===
set /p file="Raw TSV path (press Enter for newest): "
set /p win="Plot window seconds (press Enter for all): "
if "%win%"=="" set win=0
if "%file%"=="" (
  python rfid_live_process.py --window %win% --save-plot output\phasehop_offline_preview.png
) else (
  python rfid_live_process.py --file "%file%" --window %win% --save-plot output\phasehop_offline_preview.png
)
echo.
pause
