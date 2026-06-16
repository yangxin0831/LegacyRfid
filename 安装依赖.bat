@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Install Python dependencies for phase_scope.py ===
echo (needs Python 3 already installed; check with: python --version)
echo.
python -m pip install -r requirements.txt
echo.
echo Done. If "python" was not found, install Python 3 from python.org first
echo (tick "Add python.exe to PATH" during setup), then run this again.
echo.
pause
