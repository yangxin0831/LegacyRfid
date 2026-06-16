@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Live view: raw phase vs MATLAB-style processed phase ===
echo Follows newest raw TSV and writes *_phasehop.tsv + *_phasehop_summary.tsv.
echo.
python rfid_live_process.py
echo.
pause
