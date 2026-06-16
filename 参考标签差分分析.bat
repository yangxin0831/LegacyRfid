@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Reference tag differential analysis ===
set /p file="Input TSV path (press Enter for newest *_phasehop.tsv): "
set /p ref="Reference tag EPC tail/substr (for example 2915): "
if "%ref%"=="" (
  echo Reference tag is required.
  pause
  exit /b 2
)
set /p targets="Target tag EPC tails/substrs, comma separated (press Enter for all others): "
set /p maxdt="Max time gap seconds (press Enter for 0.05): "
if "%maxdt%"=="" set maxdt=0.05
if "%file%"=="" (
  python rfid_reference_diff.py --reference "%ref%" --targets "%targets%" --max-dt %maxdt% --save-plot output\reference_diff_preview.png
) else (
  python rfid_reference_diff.py --file "%file%" --reference "%ref%" --targets "%targets%" --max-dt %maxdt% --save-plot output\reference_diff_preview.png
)
echo.
pause
