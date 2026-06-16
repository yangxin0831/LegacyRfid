@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Live view: phase + RSSI (follows newest capture) ===
echo Close the plot window to be asked whether to save a snapshot.
echo.
python phase_scope.py --panels phase,rssi
echo.
pause
