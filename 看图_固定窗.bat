@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Fixed time-axis view (oscilloscope sweep, axis does NOT scroll) ===
set /p secs="Window seconds (press Enter for 15): "
if "%secs%"=="" set secs=15
echo.
echo Fixed %secs%s per screen; pages to the next screen when full.
echo Tip: to record a fixed-length take, run a collector bat with --seconds %secs%, then view.
echo Close the plot window to be asked whether to save a snapshot.
echo.
python phase_scope.py --fixed %secs%
echo.
pause
