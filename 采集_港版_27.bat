@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === HK reader 192.168.1.27 ^| live MATLAB-style phase-hop processing ===
set /p secs="Experiment seconds (press Enter for 60): "
if "%secs%"=="" set secs=60
set /p ants="Antennas (press Enter for 1): "
if "%ants%"=="" set ants=1
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run_reader_live_phasehop.ps1" -Profile HK -Reader 192.168.1.27 -Antennas "%ants%" -Seconds %secs%
echo.
pause
