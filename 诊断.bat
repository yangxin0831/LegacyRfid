@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Reader diagnostic ===
echo Which reader?
echo   1 = HK  192.168.1.27
echo   2 = US  192.168.1.206
echo   or just type a full IP
set /p sel="Choice [1/2/IP] (Enter=1): "
if "%sel%"=="" set ip=192.168.1.27
if "%sel%"=="1" set ip=192.168.1.27
if "%sel%"=="2" set ip=192.168.1.206
if not defined ip set ip=%sel%
echo.
echo Diagnosing %ip% ...
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0diag.ps1" -Reader %ip%
echo.
pause
