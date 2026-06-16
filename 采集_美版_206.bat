@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === US/FCC reader 192.168.1.206 ^| live MATLAB-style phase-hop processing ===
set /p secs="Experiment seconds (press Enter for 60): "
if "%secs%"=="" set secs=60
set /p ants="Antennas (press Enter for 1): "
if "%ants%"=="" set ants=1
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run_reader_live_phasehop.ps1" -Profile US -Reader 192.168.1.206 -Antennas "%ants%" -Seconds %secs%
echo.
pause
